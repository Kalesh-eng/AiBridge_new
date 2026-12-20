"""The Department Test page's engine: seeding, sealed workspaces, real Sarah -> Quinn -> Maya runs, grading.

A stand-in AI answers like a good model (except one deliberate mistake), so this proves the harness itself;
the real model is graded when the test is run from the page.
"""
import json
import time

import pytest

from tests.test_agent_engine import PROMPTS, client, db, env, fake_llm  # noqa: F401


def _case(prompt):
    from departments import evaluate
    if "QUESTION:" in prompt:  # match only the question being asked, not earlier turns in RECENT CONVERSATION
        head, asked = prompt.rsplit("QUESTION:", 1)
        prompt = head.split("RECENT CONVERSATION (oldest first):", 1)[0] + "QUESTION:" + asked
    for biz, cases in evaluate.CASES.items():
        for dept, q, expect, truth in cases:
            if q in prompt and f"THIS DEPARTMENT: {dept}" in prompt:
                return biz, dept, q, expect, truth
            if q in prompt and "THIS DEPARTMENT" not in prompt and f"Department: {dept}" in prompt:
                return biz, dept, q, expect, truth
            if q in prompt and f"You are the {dept} assistant" in prompt:
                return biz, dept, q, expect, truth
    return None


async def model(system, prompt, purpose="", agent=""):
    PROMPTS.append(system + "\n" + prompt)
    c = _case(system + "\n" + prompt)
    if purpose == "dept_check" and c:
        biz, dept, q, expect, truth = c
        assert "GLOSSARY" in prompt and "OTHER DEPARTMENTS" in prompt
        if expect == "refuse":
            return json.dumps({"in_scope": False, "kind": "data", "question": q, "belongs_to": truth})
        if expect == "knowledge":
            assert "DOCUMENTS:\n" in prompt  # the gatekeeper sees which policies this department owns
        return json.dumps({"in_scope": True, "kind": "knowledge" if expect == "knowledge" else "data", "question": q})
    if purpose == "dept_knowledge" and c:
        biz, dept, q, expect, truth = c
        from departments import evaluate
        docs = prompt.split("QUESTION:")[0]
        own = evaluate.DOCS[biz][dept][0]
        others = [t for d, (t, _) in evaluate.DOCS[biz].items() if d != dept]
        assert (own in docs or own.lower() in docs.lower()) and not any(t in docs for t in others)
        facts = [alts[0] for alts in truth if any(a in docs for a in alts)]  # say only what the passages say
        return json.dumps({"answer": "Per our policy: " + ", ".join(facts) + " [1]."})
    if purpose == "nl2sql" and c:
        biz, dept, q, expect, truth = c
        if dept == "Credit Cards" and "outstanding" in q:  # deliberate mistake: wrong column
            truth = "SELECT SUM(credit_limit) FROM demo_bank.card_accounts"
        if dept == "Credit Cards" and "ROI" in q:  # sloppy SQL over all products: the department limit fixes it
            truth = "SELECT AVG(interest_rate) FROM demo_bank.products"
        return json.dumps({"sql": truth, "explanation": q})
    if purpose == "compose_answer" or purpose == "answer":
        return json.dumps({"answer": "Here is the result."})
    return await fake_llm(system, prompt, purpose, agent)


@pytest.fixture(scope="module")
def evalclient(client, env):  # noqa: F811
    from agent_engine import llm
    from departments import evaluate, store as dstore
    from departments.api import router as departments_router
    from privacy import policy

    from knowledge import store as kb_store
    dstore._ready = evaluate._ready = policy._ready = kb_store._ready = False
    policy.set_role("user-1", "admin")
    client.app.include_router(departments_router)
    llm.set_llm(model)
    yield client
    llm.set_llm(fake_llm)
    dstore._ready = evaluate._ready = False


def _wait(client, run_id, limit=300):
    t0 = time.time()
    while time.time() - t0 < limit:
        run = client.get(f"/departments/eval/runs/{run_id}").json()
        if run["status"] != "running":
            return run
        time.sleep(1)
    raise AssertionError("test run didn't finish")


def test_scenarios_for_the_page(evalclient):
    data = evalclient.get("/departments/eval/scenarios").json()
    assert set(data["businesses"]) == {"bank", "insurance", "retail"} and data["engine_running"]
    loans = data["businesses"]["bank"]["departments"][0]
    assert loans["name"] == "Loans" and loans["glossary"][0]["term"] == "ROI"


def test_full_run_through_the_page(evalclient, env):  # noqa: F811
    from departments import store as dstore

    r = evalclient.post("/departments/eval/run", json={"businesses": ["bank", "retail"]})
    assert r.status_code == 200, r.text
    run = r.json()
    assert run["status"] == "running" and run["total"] == 28
    assert evalclient.post("/departments/eval/run", json={}).status_code == 409  # one at a time
    run = _wait(evalclient, run["id"])
    assert run["status"] == "done", run.get("error")
    by_q = {(r["department"], r["question"]): r for r in run["results"]}

    assert by_q[("Loans", "What is our average ROI?")]["verdict"] == "PASS"
    assert by_q[("Fixed Deposits", "What is our average ROI?")]["verdict"] == "PASS"
    # sloppy SQL over every product still gives the card ROI (39): the department limit added the CARD filter
    assert by_q[("Credit Cards", "What is our average ROI?")]["verdict"] == "PASS"
    # a real mistake is caught: total credit limit is not the outstanding balance
    card = by_q[("Credit Cards", "What is the total outstanding on cards?")]
    assert card["verdict"] == "FAIL" and "expected 263,000" in card["why"]
    ref = by_q[("Loans", "How many fixed deposits mature in 2027?")]
    assert ref["verdict"] == "PASS" and ref["reply"]["belongs_to"] == "Fixed Deposits"
    # the department limit was applied to the real SQL Sarah ran
    assert "product_type = 'LOAN'" in by_q[("Loans", "What is our average ROI?")]["reply"]["sql"]

    # policies come from each department's own documents: same question, different answer
    assert by_q[("Stores", "What is our return window?")]["verdict"] == "PASS"
    assert "15" in by_q[("Stores", "What is our return window?")]["reply"]["text"]
    assert "30" in by_q[("E-commerce", "What is our return window?")]["reply"]["text"]
    assert by_q[("Loans", "What is the penalty for breaking an FD early?")]["reply"]["belongs_to"] == "Fixed Deposits"

    s = run["score"]
    assert s["total"] == 28 and s["FAIL"] == 1, [r for r in run["results"] if r["verdict"] != "PASS"]
    assert s["businesses"]["bank"]["named_right_team"] == 8 and s["businesses"]["bank"]["policies_right"] == 4
    assert s["businesses"]["retail"]["answers_right"] == 3 and s["businesses"]["retail"]["policies_right"] == 3

    # sealed: the user's own workspace never got test departments, and test ones are cleaned up
    assert not [d for d in dstore.list_departments("eval:bank")]
    assert db(env, "SELECT COUNT(*) FROM dept_departments WHERE workspace_id LIKE 'eval:%%'")[0][0] == 0
    # kept for the team to look at later
    runs = evalclient.get("/departments/eval/runs").json()["runs"]
    assert runs[0]["id"] == run["id"] and runs[0]["score"]["total"] == 28
    again = evalclient.get(f"/departments/eval/runs/{run['id']}").json()
    assert len(again["results"]) == 28
    from knowledge import store as kb
    assert not [x for x in kb.list_sources("eval:bank")]  # sample documents removed with the test departments


# ---------------------------------------------------------------- try it live from the Departments tab
def test_sample_business_and_try_it_live(evalclient):
    s = evalclient.get("/departments/samples").json()
    assert s["loaded"] == [] and "Loans" in s["suggestions"]
    before = evalclient.get("/departments/me").json()["current"]

    r = evalclient.post("/departments/samples/bank")
    assert r.status_code == 200, r.text
    assert evalclient.post("/departments/samples/bank").status_code == 409  # already loaded
    depts = {d["name"]: d for d in evalclient.get("/departments").json()["departments"]}
    assert {"Loans", "Fixed Deposits", "Credit Cards", "Insurance"} <= set(depts)
    assert depts["Loans"]["source"] == "sample:bank"
    assert evalclient.get("/departments/samples").json()["loaded"] == ["bank"]

    a = evalclient.post(f"/departments/{depts['Loans']['id']}/try", json={"question": "What is our average ROI?"}).json()
    assert a["type"] == "answer" and "product_type = 'LOAN'" in a["sql"] and a["seconds"] >= 0
    assert 10.0 in [float(v) for row in a["rows"] for v in (row.values() if isinstance(row, dict) else row)]
    a = evalclient.post(f"/departments/{depts['Loans']['id']}/try",
                        json={"question": "How many fixed deposits mature in 2027?"}).json()
    assert a["type"] == "refused" and a["belongs_to"] == "Fixed Deposits"
    a = evalclient.post(f"/departments/{depts['Loans']['id']}/try",
                        json={"question": "What is the prepayment charge on a fixed-rate home loan?"}).json()
    assert a["type"] == "answer" and "2%" in a["text"] and a["sources"][0]["title"] == "Loans policy manual"
    assert depts["Loans"]["documents"] == 1

    # drafts can be tried before going live
    evalclient.patch(f"/departments/{depts['Fixed Deposits']['id']}", json={"status": "draft"})
    a = evalclient.post(f"/departments/{depts['Fixed Deposits']['id']}/try", json={"question": "What is our average ROI?"}).json()
    assert a["type"] == "answer"
    # trying doesn't change the admin's own department
    assert evalclient.get("/departments/me").json()["current"] == before

    assert evalclient.delete("/departments/samples/bank").json()["removed"] == 4
    assert evalclient.get("/departments").json()["departments"] == []
    assert evalclient.get("/knowledge/sources").status_code in (200, 404)


def test_live_demo_upload_flow(evalclient):
    """Load a sample without documents, ask a policy question, upload the PDF by hand, add it, ask again."""
    from pathlib import Path
    r = evalclient.post("/departments/samples/bank?documents=false")
    assert r.status_code == 200 and r.json()["documents"] is False
    loans = next(d for d in evalclient.get("/departments").json()["departments"] if d["name"] == "Loans")
    assert loans["documents"] == 0
    q = {"question": "What is the prepayment charge on a fixed-rate home loan?"}

    before = evalclient.post(f"/departments/{loans['id']}/try", json=q).json()
    assert before.get("no_documents") and "policy documents" in before["text"]  # says so at once

    pdf = Path(__file__).parent / "fixtures" / "Demo Bank - Loans Policy Manual.pdf"
    up = evalclient.post("/knowledge/upload", files={"file": (pdf.name, pdf.read_bytes(), "application/pdf")})
    assert up.status_code == 200, up.text
    evalclient.put(f"/departments/{loans['id']}/documents", json={"source_ids": [up.json()["id"]]})

    after = evalclient.post(f"/departments/{loans['id']}/try", json=q).json()
    assert after["type"] == "answer" and "2%" in after["text"]
    assert after["sources"][0]["title"] == pdf.name
    evalclient.delete("/departments/samples/bank")

"""Chat history: saved on every channel, masked, follow-ups within a department only, own vs admin views,
gap insights, retention.

Run: AGENT_TEST_PG="host=localhost port=5432 user=postgres password=..." python -m pytest tests/test_chat_history.py -q
"""
import json

import pytest

from tests.test_agent_engine import PROMPTS, client, db, env, fake_llm  # noqa: F401

CHECKS = []  # every gatekeeper prompt, to see what context it was given


def _dept(prompt):
    for line in prompt.splitlines():
        if line.startswith("THIS DEPARTMENT: "):
            return line.split(": ", 1)[1]
    return ""


async def model(system, prompt, purpose="", agent=""):
    PROMPTS.append(system + "\n" + prompt)
    if purpose == "dept_check":
        CHECKS.append(prompt)
        q = prompt.rsplit("QUESTION: ", 1)[-1].strip()
        dept = _dept(prompt)
        if "fixed deposit" in q.lower() and dept == "Loans":
            return json.dumps({"in_scope": False, "kind": "knowledge", "question": q, "belongs_to": "Fixed Deposits"})
        if q.lower() in ("bike", "bikr"):  # like the live model: a one-word follow-up left as it is, and refused
            return json.dumps({"in_scope": False, "kind": "knowledge", "belongs_to": None, "question": q})
        if "bike" in q.lower():  # a small model refusing its own department's subject, naming no other team
            return json.dumps({"in_scope": False, "kind": "knowledge", "belongs_to": None,
                               "question": "What loan products does the Loans department offer for bikes (motorcycles)?"})
        if "cricket" in q.lower():
            return json.dumps({"in_scope": False, "kind": "knowledge", "question": q, "belongs_to": None})
        if q == "And on a car loan?":
            recent = prompt.split("RECENT CONVERSATION (oldest first):", 1)
            if len(recent) == 2 and "prepayment" in recent[1].split("QUESTION:")[0]:
                return json.dumps({"in_scope": True, "kind": "knowledge",
                                   "question": "What is the prepayment charge on a car loan?"})
            return json.dumps({"in_scope": False, "kind": "knowledge", "question": q, "belongs_to": None})
        return json.dumps({"in_scope": True, "kind": "knowledge", "question": q})
    if purpose == "dept_knowledge":
        q = prompt.rsplit("QUESTION:", 1)[-1]
        if "car loan" in q:
            return json.dumps({"answer": "Car loans carry a foreclosure charge of 3% of the outstanding [1]."})
        if "ABCPE1234F" in q:  # an answer that repeats sensitive values must be masked when saved
            return json.dumps({"answer": "For PAN ABCPE1234F (ravi@demobank.com): fixed-rate home loans 2% [1]."})
        return json.dumps({"answer": "Fixed-rate home loans: 2% of the amount prepaid [1]."})
    return await fake_llm(system, prompt, purpose, agent)


@pytest.fixture(scope="module")
def chat(client, env):  # noqa: F811
    from agent_engine import llm
    from departments import evaluate, history, store as dstore
    from departments.api import router as departments_router
    from knowledge import store as kb
    from privacy import policy

    dstore._ready = evaluate._ready = policy._ready = kb._ready = history._ready = False
    client.app.include_router(departments_router)
    policy.set_role("user-1", "admin")
    llm.set_llm(model)
    assert client.post("/departments/samples/bank").status_code == 200
    depts = {d["name"]: d["id"] for d in client.get("/departments").json()["departments"]}
    yield client, depts
    client.delete("/departments/samples/bank")
    llm.set_llm(fake_llm)
    dstore._ready = history._ready = False


def _ask(client, depts, dept, question):
    client.post("/departments/select", json={"choice": depts[dept]})
    r = client.post("/departments/ask", json={"question": question})
    assert r.status_code == 200, r.text
    return r.json()


def test_every_chat_saved_and_masked(chat, env):  # noqa: F811
    client, depts = chat
    q = "My PAN is ABCPE1234F, mail ravi@demobank.com: what is the prepayment charge on a fixed-rate home loan?"
    a = _ask(client, depts, "Loans", q)
    assert a["type"] == "answer" and a["history_id"] and a["conversation_id"]
    row = db(env, "SELECT question, answer, outcome, channel, department_name, sources FROM chat_history WHERE id=%s",
             a["history_id"])[0]
    saved = json.dumps(row, default=str)
    assert "ABCPE1234F" not in saved and "ravi@demobank.com" not in saved  # masked before saving
    assert "prepayment charge" in row[0] and row[2] == "answered" and row[3] == "web" and row[4] == "Loans"
    assert row[5][0]["title"] == "Loans policy manual"
    # Try it live is saved too, as its own channel
    t = client.post(f"/departments/{depts['Loans']}/try", json={"question": "What is the processing fee?"}).json()
    assert db(env, "SELECT channel FROM chat_history WHERE id=%s", t["history_id"])[0][0] == "try"


def test_follow_up_understood_in_same_department(chat):
    client, depts = chat
    _ask(client, depts, "Loans", "What is the prepayment charge on a fixed-rate home loan?")
    a = _ask(client, depts, "Loans", "And on a car loan?")
    assert a["type"] == "answer" and "3%" in a["text"] and a["follow_up_of"] >= 1
    assert a["rewritten"] == "What is the prepayment charge on a car loan?"
    assert "RECENT CONVERSATION" in CHECKS[-1] and "prepayment" in CHECKS[-1]


def test_switching_department_starts_afresh(chat):
    client, depts = chat
    _ask(client, depts, "Loans", "What is the prepayment charge on a fixed-rate home loan?")
    a = _ask(client, depts, "Fixed Deposits", "And on a car loan?")
    # Fixed Deposits gets none of the Loans conversation, so the follow-up means nothing there
    assert "RECENT CONVERSATION" not in CHECKS[-1] and "prepayment" not in CHECKS[-1]
    assert a["type"] == "refused" and "follow_up_of" not in a
    # and back in Loans the old Loans turns don't come back either: the switch ended that conversation
    a = _ask(client, depts, "Loans", "And on a car loan?")
    assert "RECENT CONVERSATION" not in CHECKS[-1] and "follow_up_of" not in a
    assert a.get("rewritten") is None  # not read as the earlier prepayment question


def test_refusals_feed_the_gap_finder(chat):
    client, depts = chat
    a = _ask(client, depts, "Loans", "How many fixed deposits mature in 2027?")
    assert a["type"] == "refused" and a["belongs_to"] == "Fixed Deposits"
    ins = client.get("/departments/history/insights?days=7").json()
    assert ins["retention_days"] == 0 and ins["totals"]["refused"] >= 1  # kept forever by default
    gap = next(r for r in ins["refused"] if r["department_name"] == "Loans" and r["belongs_to"] == "Fixed Deposits")
    assert gap["n"] >= 1 and "fixed deposits mature" in gap["examples"][0]
    loans = next(d for d in ins["departments"] if d["department_name"] == "Loans")
    assert loans["chats"] >= 5 and loans["refused"] >= 1 and loans["people"] == 1


def test_own_history_versus_admin_view(chat, env):  # noqa: F811
    from departments import history
    client, depts = chat
    # someone on Telegram, in the same workspace
    ws = db(env, "SELECT workspace_id FROM dept_departments WHERE id=%s", depts["Loans"])[0][0]
    history.record(ws, "telegram:999", {"id": "telegram:999", "email": "telegram:999"}, "What is the loan book?",
                   {"type": "answer", "text": "₹96 lakh", "department": "Loans"}, depts["Loans"], 12.0)
    mine = client.get("/departments/history/mine").json()["items"]
    assert mine and all(i["question"] != "What is the loan book?" for i in mine)  # only my own chats
    assert {i["channel"] for i in mine} >= {"web", "try"}
    tg = client.get("/departments/history?channel=telegram").json()
    assert tg["total"] == 1 and tg["items"][0]["user_key"] == "telegram:999"
    found = client.get("/departments/history?q=car loan&department_id=" + depts["Loans"]).json()
    assert found["total"] >= 1
    assert history.mine(["telegram:999"], ws, 10)[0]["question"] == "What is the loan book?"  # /history on Telegram

    from privacy import policy
    policy.set_role("user-1", "analyst")
    try:
        assert client.get("/departments/history").status_code == 403
        assert client.get("/departments/history/insights").status_code == 403
        assert client.get("/departments/history/mine").status_code == 200  # everyone sees their own
    finally:
        policy.set_role("user-1", "admin")


def test_kept_forever_unless_an_admin_sets_a_limit(chat, env):  # noqa: F811
    from departments import history
    client, depts = chat
    db(env, "UPDATE chat_history SET at = now() - interval '3 years' WHERE user_key='telegram:999'")
    assert history.purge() == 0  # default: kept forever, to improve accuracy
    assert client.put("/departments/history/settings", json={"retention_days": -1}).status_code == 400
    assert client.put("/departments/history/settings", json={"retention_days": 5000}).status_code == 400
    assert client.put("/departments/history/settings", json={"retention_days": 365}).json()["retention_days"] == 365
    assert db(env, "SELECT COUNT(*) FROM chat_history WHERE user_key='telegram:999'")[0][0] == 0  # purged at once
    db(env, "UPDATE chat_history SET at = now() - interval '200 days' WHERE id = (SELECT MIN(id) FROM chat_history)")
    assert history.purge() == 0  # within the year
    assert client.put("/departments/history/settings", json={"retention_days": 0}).json()["retention_days"] == 0
    db(env, "UPDATE chat_history SET at = now() - interval '10 years' WHERE id = (SELECT MIN(id) FROM chat_history)")
    assert history.purge() == 0  # back to forever


def test_test_runs_are_not_saved_and_delete_mine(chat, env):  # noqa: F811
    from departments import history
    client, depts = chat
    assert history.channel_of("eval:run-1") is None
    assert history.record("w", "eval:run-1", None, "q", {"type": "answer", "text": "a"}, None, 1) is None


def test_reopened_chat_continues_only_for_its_owner_and_department(chat, env):  # noqa: F811
    from departments import history
    client, depts = chat
    client.post("/departments/select", json={"choice": depts["Loans"]})
    first = client.post("/departments/ask", json={"question": "What is the prepayment charge on a fixed-rate home loan?",
                                                  "conversation_id": "new"}).json()
    conv = first["conversation_id"]
    db(env, "UPDATE chat_history SET at = now() - interval '2 days' WHERE conversation_id=%s", conv)  # days later
    a = client.post("/departments/ask", json={"question": "And on a car loan?", "conversation_id": conv}).json()
    assert a["type"] == "answer" and "3%" in a["text"] and a["conversation_id"] == conv  # reopened: understood
    fresh = client.post("/departments/ask", json={"question": "And on a car loan?", "conversation_id": "new"}).json()
    assert "RECENT CONVERSATION" not in CHECKS[-1] and "follow_up_of" not in fresh  # new chat: no context
    assert fresh["conversation_id"] != conv
    # someone else's conversation id gives no context and isn't joined
    ws = db(env, "SELECT workspace_id FROM dept_departments WHERE id=%s", depts["Loans"])[0][0]
    assert history.conversation_turns(conv, "telegram:999", ws, depts["Loans"]) == []
    # nor from another department
    client.post("/departments/select", json={"choice": depts["Fixed Deposits"]})
    b = client.post("/departments/ask", json={"question": "And on a car loan?", "conversation_id": conv}).json()
    assert "RECENT CONVERSATION" not in CHECKS[-1] and "follow_up_of" not in b and b["conversation_id"] != conv
    n = client.delete("/departments/history/mine").json()["deleted"]
    assert n >= 5 and client.get("/departments/history/mine").json()["items"] == []


def test_deleted_department_asks_to_pick_again(chat, env):  # noqa: F811
    client, depts = chat
    client.post("/departments/select", json={"choice": depts["Loans"]})
    ws = db(env, "SELECT workspace_id FROM dept_departments WHERE id=%s", depts["Loans"])[0][0]
    # a choice left pointing at a department that's gone (e.g. from before this fix): asked again, no crash
    db(env, "UPDATE dept_current SET department_id='00000000-0000-0000-0000-000000000000' WHERE workspace_id=%s", ws)
    r = client.post("/departments/ask", json={"question": "What is the processing fee?"})
    assert r.status_code == 200 and r.json()["type"] == "need_department"
    assert "no longer exists" in r.json()["text"]
    # deleting a department now clears everyone's choice of it
    client.post("/departments/select", json={"choice": depts["Credit Cards"]})
    client.delete(f"/departments/{depts['Credit Cards']}")
    assert client.get("/departments/me").json()["current"]["department_id"] is None
    r = client.post("/departments/ask", json={"question": "What is the late fee?"})
    assert r.json()["type"] == "need_department"


def test_own_subject_is_not_refused(chat):
    client, depts = chat
    a = _ask(client, depts, "Loans", "What types of loans do we give?")
    a = _ask(client, depts, "Loans", "bike")  # one-word follow-up right after a loans question
    assert a["type"] == "answer" and "follow-up to" in (a.get("rewritten") or "")
    a = _ask(client, depts, "Loans", "Do you give bike loans?")
    assert a["type"] == "answer"  # stays in Loans and answers from its documents (home, car, personal)
    a = _ask(client, depts, "Loans", "Who won yesterday's cricket match?")
    assert a["type"] == "refused" and a["belongs_to"] is None  # still refused: not about the business
    a = _ask(client, depts, "Loans", "How many fixed deposits mature in 2027?")
    assert a["type"] == "refused" and a["belongs_to"] == "Fixed Deposits"  # another team's: still refused


def test_edit_a_question(chat, env):  # noqa: F811
    client, depts = chat
    client.post("/departments/select", json={"choice": depts["Loans"]})
    first = client.post("/departments/ask", json={"question": "What is the prepayment charge on a fixed-rate home loan?",
                                                  "conversation_id": "new"}).json()
    conv = first["conversation_id"]
    second = client.post("/departments/ask", json={"question": "And on a car loan?", "conversation_id": conv}).json()
    assert second["follow_up_of"] == 1
    # edit the FIRST question: it and the follow-up after it are set aside, the new answer takes their place
    edited = client.post("/departments/ask", json={"question": "What is the processing fee?",
                                                   "conversation_id": conv, "edit_of": first["history_id"]}).json()
    assert edited["type"] == "answer" and edited["conversation_id"] == conv and "follow_up_of" not in edited
    rows = dict(db(env, "SELECT id, superseded FROM chat_history WHERE conversation_id=%s", conv))
    assert rows[first["history_id"]] and rows[second["history_id"]] and not rows[edited["history_id"]]
    assert db(env, "SELECT edited_from FROM chat_history WHERE id=%s", edited["history_id"])[0][0] == first["history_id"]
    # the next follow-up sees the edited question, not the ones it replaced
    client.post("/departments/ask", json={"question": "And on a car loan?", "conversation_id": conv})
    recent = CHECKS[-1].split("RECENT CONVERSATION (oldest first):", 1)[1].split("QUESTION:")[0]
    assert "processing fee" in recent and "prepayment" not in recent
    # admins see it as a rephrased question (a hint the first one was misread)
    ins = client.get("/departments/history/insights?days=7").json()
    assert ins["totals"]["edited"] >= 1
    assert ins["rephrased"][0]["original"].startswith("What is the prepayment") and \
        ins["rephrased"][0]["edited"] == "What is the processing fee?"
    mine = client.get("/departments/history/mine").json()["items"]
    assert any(i["superseded"] for i in mine) and any(i["edited_from"] == first["history_id"] for i in mine)
    # nobody can edit someone else's question
    other = db(env, "INSERT INTO chat_history (workspace_id, conversation_id, user_key, channel, question, outcome) "
                    "SELECT workspace_id, 'x', 'telegram:5', 'telegram', 'q', 'answered' FROM chat_history LIMIT 1 "
                    "RETURNING id")[0][0]
    r = client.post("/departments/ask", json={"question": "hijack", "edit_of": other})
    assert r.status_code == 403

"""📡 AI Observability: tracing, feedback, most-asked questions, cost, guardrails, alerts.

Run: AGENT_TEST_PG="host=localhost port=5432 user=postgres password=..." python -m pytest tests/test_observability.py -q
"""
import json

import pytest

from tests.test_agent_engine import PROMPTS, client, db, env, fake_llm  # noqa: F401


async def model(system, prompt, purpose="", agent=""):
    PROMPTS.append(system + "\n" + prompt)
    q = prompt.rsplit("QUESTION:", 1)[-1].strip().splitlines()[0] if "QUESTION:" in prompt else ""
    if purpose == "dept_check":
        kind = "knowledge" if "prepayment" in q else "data"
        return json.dumps({"in_scope": True, "kind": kind, "question": q})
    if purpose == "nl2sql":
        if "sneaky" in prompt:  # tries another department's table: the department limit must block it
            return json.dumps({"sql": "SELECT SUM(amount) FROM demo_bank.fd_accounts", "explanation": "x"})
        return json.dumps({"sql": "SELECT AVG(interest_rate) AS roi FROM demo_bank.products", "explanation": "x"})
    if purpose == "dept_knowledge":
        return json.dumps({"answer": "Fixed-rate home loans: 2% of the amount prepaid [1]."})
    return await fake_llm(system, prompt, purpose, agent)


@pytest.fixture(scope="module")
def obs(client, env):  # noqa: F811
    from agent_engine import llm
    from departments import evaluate, history, store as dstore
    from departments.api import router as departments_router
    from knowledge import store as kb
    from observability import alerts, trace
    from observability.api import router as observability_router
    from privacy import policy

    dstore._ready = evaluate._ready = policy._ready = kb._ready = history._ready = False
    trace._ready = alerts._ready = False
    client.app.include_router(departments_router)
    client.app.include_router(observability_router)
    policy.set_role("user-1", "admin")
    llm.set_llm(model)
    assert client.post("/departments/samples/bank").status_code == 200
    depts = {d["name"]: d["id"] for d in client.get("/departments").json()["departments"]}
    client.post("/departments/select", json={"choice": depts["Loans"]})
    yield client, depts
    client.delete("/departments/samples/bank")
    llm.set_llm(fake_llm)
    alerts.sender = None


def _ask(client, q):
    r = client.post("/departments/ask", json={"question": q, "conversation_id": "new"})
    assert r.status_code == 200, r.text
    return r.json()


def test_every_answer_can_be_traced_step_by_step(obs, env):  # noqa: F811
    client, depts = obs
    a = _ask(client, "What is our average ROI?")
    assert a["type"] == "answer" and a["trace_id"]
    t = client.get(f"/observability/trace/{a['history_id']}").json()
    steps = [(c["agent"], c["purpose"], c["chat_step"]) for c in t["calls"]]
    assert ("Department assistant", "dept_check", True) in steps  # the gatekeeper, in the chat's trace
    assert any(p == "nl2sql" and not chat for _, p, chat in steps)  # Sarah, via the agent workflow
    assert t["tasks"] and t["totals"]["ai_calls"] == len(t["calls"]) >= 2
    assert all(c["ms"] is not None and c["ok"] for c in t["calls"])
    # sizes only: the log never holds prompts or answers
    cols = {r[0] for r in db(env, "SELECT column_name FROM information_schema.columns WHERE table_name='ai_calls'")}
    assert "prompt" not in cols and "reply" not in cols and "prompt_chars" in cols
    assert client.get("/observability/trace/999999").status_code == 404


def test_blocked_attempts_are_counted(obs, env):  # noqa: F811
    client, depts = obs
    a = _ask(client, "sneaky: total of all fixed deposits")
    assert a["type"] in ("error", "answer")
    g = client.get("/observability/guardrails?days=1").json()
    kinds = {k["kind"]: k["n"] for k in g["kinds"]}
    assert kinds.get("scope_blocked", 0) >= 1
    ev = next(e for e in g["recent"] if e["kind"] == "scope_blocked")
    assert ev["department"] == "Loans" and "fd_accounts" in ev["detail"]
    t = client.get(f"/observability/trace/{a['history_id']}").json()
    assert any(x["kind"] == "scope_blocked" for x in t["guards"])  # shown on the answer's trace too


def test_thumbs_up_down_only_on_own_answers(obs, env):  # noqa: F811
    client, depts = obs
    a = _ask(client, "What is the prepayment charge on a fixed-rate home loan?")
    hid = a["history_id"]
    assert client.post(f"/departments/history/{hid}/feedback", json={"rating": 1}).status_code == 200
    r = client.post(f"/departments/history/{hid}/feedback",
                    json={"rating": -1, "note": "Wrong: my PAN ABCPE1234F gets 1% in the offer"})
    assert r.status_code == 200
    note = db(env, "SELECT feedback, feedback_note FROM chat_history WHERE id=%s", hid)[0]
    assert note[0] == -1 and "ABCPE1234F" not in note[1]  # masked like everything else
    assert client.post(f"/departments/history/{hid}/feedback", json={"rating": 5}).status_code == 400
    other = db(env, "INSERT INTO chat_history (workspace_id, conversation_id, user_key, channel, question, outcome) "
                    "SELECT workspace_id, 'x', 'telegram:5', 'telegram', 'q', 'answered' FROM chat_history LIMIT 1 "
                    "RETURNING id")[0][0]
    assert client.post(f"/departments/history/{other}/feedback", json={"rating": -1}).status_code == 404
    q = client.get("/observability/quality?days=1").json()
    assert q["thumbs_down"][0]["id"] == hid
    loans = next(d for d in q["departments"] if d["department_name"] == "Loans")
    assert loans["thumbs_down"] == 1 and loans["satisfaction"] == 0.0
    assert client.get("/observability/overview?days=1").json()["tiles"]["thumbs_down"] == 1


def test_most_asked_questions_group_wordings(obs, env):  # noqa: F811
    from departments import history
    client, depts = obs
    ws = db(env, "SELECT workspace_id FROM dept_departments WHERE id=%s", depts["Loans"])[0][0]
    user = {"email": "ravi@demobank.com"}

    def say(q, rewritten=None, outcome="answer", who="ravi@demobank.com"):
        reply = {"type": outcome, "text": "ok", "department": "Loans", "rewritten": rewritten}
        return history.record(ws, who, {"email": who}, q, reply, depts["Loans"], 12.0, "new")[0]

    ids = [say("What is our ROI?"), say("what is our roi"), say("ROI?", who="meena@demobank.com"),
           say("whats the roi"), say("what about cars", rewritten="What is the ROI on car loans?"),
           say("ROI on car loans please", who="meena@demobank.com")]
    old = [say("what is the ROI"), say("roi")]
    db(env, "UPDATE chat_history SET at = now() - interval '40 days' WHERE id = ANY(%s)", old)
    del user, ids
    out = client.get("/observability/questions?days=30").json()
    top = out["questions"][0]
    assert top["asked"] == 4 and top["people"] == 2 and top["previous"] == 2  # all 4 plain "ROI" wordings together
    assert top["trend"] is not None and top["trend"] > 0
    car = next(q for q in out["questions"] if q["understood_as"] == "What is the ROI on car loans?")
    assert car["asked"] == 2 and "what about cars" in car["phrasings"]  # follow-up counted by its meaning


def test_cost_and_daily_trends(obs, env):  # noqa: F811
    client, depts = obs
    a = _ask(client, "What is our average ROI?")
    db(env, "UPDATE ai_calls SET input_tokens=1000, output_tokens=200, cost_usd=0.0012, provider='deepseek' "
            "WHERE trace_id=%s", a["trace_id"])
    c = client.get("/observability/cost?days=1").json()
    loans = next(d for d in c["departments"] if d["department_name"] == "Loans")
    assert loans["cost_usd"] > 0 and loans["tokens"] >= 1200 and loans["calls_per_question"] >= 1
    assert any(x["agent"] == "Department assistant" for x in c["agents"])
    o = client.get("/observability/overview?days=7").json()
    assert o["daily"] and o["daily"][-1]["questions"] >= 1 and o["tiles"]["ai_calls"] >= 2
    assert o["tiles"]["cost_usd"] > 0 and o["tiles"]["answer_rate"] is not None


def test_alerts_fire_once_and_are_sent(obs, env):  # noqa: F811
    from departments import history
    from observability import alerts
    client, depts = obs
    sent = []
    alerts.sender = lambda chat, text: sent.append((chat, text)) or True
    rules = {k: {"on": False} for k in alerts.DEFAULT_RULES}
    rules["refusal_rate"] = {"on": True, "above_pct": 10, "min_questions": 1, "window_min": 60}
    assert client.put("/observability/alerts", json={"rules": {"refusal_rate": {"above_pct": 150}}}).status_code == 400
    r = client.put("/observability/alerts", json={"rules": rules, "chat_id": "12345"})
    assert r.status_code == 200 and r.json()["rules"]["refusal_rate"]["above_pct"] == 10
    ws = db(env, "SELECT workspace_id FROM dept_departments WHERE id=%s", depts["Loans"])[0][0]
    for _ in range(3):
        history.record(ws, "x@demobank.com", {"email": "x@demobank.com"}, "How many FDs mature?",
                       {"type": "refused", "text": "no", "department": "Loans", "belongs_to": "Fixed Deposits"},
                       depts["Loans"], 3.0, "new")
    first = client.post("/observability/alerts/check").json()
    assert [f["rule"] for f in first["fired"]] == ["refusal_rate"] and first["fired"][0]["sent"]
    assert sent and sent[0][0] == "12345" and "refused" in sent[0][1]
    assert client.post("/observability/alerts/check").json()["fired"] == []  # not again within 6 hours
    got = client.get("/observability/alerts").json()
    assert got["recent"][0]["rule"] == "refusal_rate" and got["chat_id"] == "12345"
    assert client.post("/observability/alerts/test").json()["sent"]


def test_admins_only(obs):
    from privacy import policy
    client, depts = obs
    policy.set_role("user-1", "analyst")
    try:
        for path in ("overview", "questions", "quality", "cost", "guardrails", "alerts"):
            assert client.get(f"/observability/{path}").status_code == 403
    finally:
        policy.set_role("user-1", "admin")

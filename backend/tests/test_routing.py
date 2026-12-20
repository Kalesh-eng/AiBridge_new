"""Routing to the right department: offer a button, answer there automatically, or just say who.
Never to a department the person may not use.

Run: AGENT_TEST_PG="host=localhost port=5432 user=postgres password=..." python -m pytest tests/test_routing.py -q
"""
import json

import pytest

from tests.test_agent_engine import PROMPTS, client, db, env, fake_llm  # noqa: F401


def _dept(prompt):
    for line in prompt.splitlines():
        if line.startswith("THIS DEPARTMENT: "):
            return line.split(": ", 1)[1]
    return ""


async def model(system, prompt, purpose="", agent=""):
    PROMPTS.append(system + "\n" + prompt)
    if purpose == "dept_check":
        q = prompt.rsplit("QUESTION: ", 1)[-1].strip()
        if "fixed deposit" in q.lower() and _dept(prompt) != "Fixed Deposits":
            return json.dumps({"in_scope": False, "kind": "knowledge", "question": q, "belongs_to": "Fixed Deposits"})
        return json.dumps({"in_scope": True, "kind": "knowledge", "question": q})
    if purpose == "dept_knowledge":
        if "You are the Fixed Deposits assistant" in system:
            return json.dumps({"answer": "Breaking a fixed deposit early costs 1% below the applicable rate [1]."})
        return json.dumps({"answer": "Fixed-rate home loans: 2% of the amount prepaid [1]."})
    return await fake_llm(system, prompt, purpose, agent)


@pytest.fixture(scope="module")
def bank(client, env):  # noqa: F811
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
    client.post("/departments/select", json={"choice": depts["Loans"]})
    yield client, depts
    client.put("/departments/settings", json={"routing_mode": "suggest"})
    client.delete("/departments/samples/bank")
    llm.set_llm(fake_llm)


Q = "What is the penalty for breaking a fixed deposit early?"


def _ask(client, question, **extra):
    r = client.post("/departments/ask", json={"question": question, **extra})
    assert r.status_code == 200, r.text
    return r.json()


def test_default_offers_the_right_department(bank):
    client, depts = bank
    assert client.get("/departments").json()["routing_mode"] == "suggest"
    a = _ask(client, Q)
    assert a["type"] == "refused" and a["belongs_to"] == "Fixed Deposits"
    assert a["route"] == {"department_id": depts["Fixed Deposits"], "department": "Fixed Deposits", "allowed": True}


def test_one_click_answers_there_and_keeps_your_department(bank, env):  # noqa: F811
    client, depts = bank
    first = _ask(client, "What is the prepayment charge on a fixed-rate home loan?", conversation_id="new")
    conv = first["conversation_id"]
    a = _ask(client, Q, conversation_id=conv, route_to=depts["Fixed Deposits"])
    assert a["type"] == "answer" and "1% below" in a["text"]
    assert a["department"] == "Fixed Deposits" and a["routed_from"] == "Loans"
    assert a["conversation_id"] == conv  # stays in the chat it was asked from
    assert client.get("/departments/me").json()["current"]["name"] == "Loans"  # you're still with Loans
    row = db(env, "SELECT department_name, routed_from FROM chat_history WHERE id=%s", a["history_id"])[0]
    assert row == ("Fixed Deposits", "Loans")
    # the Loans conversation carries on: the routed answer doesn't end it or leak into it
    from departments import history
    ws = db(env, "SELECT workspace_id FROM dept_departments WHERE id=%s", depts["Loans"])[0][0]
    turns = history.recent_turns("kalesh@example.com", ws, depts["Loans"])
    assert turns and all("1% below" not in (t["answer"] or "") for t in turns)  # FD's answer isn't Loans context


def test_automatic_routing(bank):
    client, depts = bank
    assert client.put("/departments/settings", json={"routing_mode": "auto"}).json()["routing_mode"] == "auto"
    a = _ask(client, Q)
    assert a["type"] == "answer" and a["routed"] == "auto" and a["routed_from"] == "Loans"
    assert a["department"] == "Fixed Deposits" and "1% below" in a["text"]
    client.put("/departments/settings", json={"routing_mode": "suggest"})


def test_routing_switched_off(bank):
    client, depts = bank
    client.put("/departments/settings", json={"routing_mode": "off"})
    a = _ask(client, Q)
    assert a["type"] == "refused" and a["route"] is None and a["belongs_to"] == "Fixed Deposits"
    client.put("/departments/settings", json={"routing_mode": "suggest"})


def test_never_routes_to_a_department_you_cant_use(bank, env):  # noqa: F811
    client, depts = bank
    email = "kalesh@example.com"
    client.post("/departments/members", json={"email": email, "department_id": depts["Loans"]})
    try:
        opts = client.get("/departments/me").json()["options"]["departments"]
        assert {d["name"] for d in opts} == {"Loans"}  # Ravi-style: only Loans
        client.put("/departments/settings", json={"routing_mode": "auto"})
        a = _ask(client, Q)
        assert a["type"] == "refused" and a["route"]["allowed"] is False  # auto doesn't route either
        assert "don't have access to the Fixed Deposits assistant" in a["text"]
        r = client.post("/departments/ask", json={"question": Q, "route_to": depts["Fixed Deposits"]})
        assert r.status_code == 403  # and it can't be forced from outside
    finally:
        client.post("/departments/members", json={"email": email, "department_id": depts["Loans"], "member": False})
        client.put("/departments/settings", json={"routing_mode": "suggest"})


def test_settings_are_checked(bank):
    client, depts = bank
    r = client.put("/departments/settings", json={"whole_business_roles": ["Agent"]})
    assert r.status_code == 400 and "Unknown role" in r.json()["detail"]  # a typo can't lock admins out
    assert client.get("/departments").json()["whole_business_roles"] == ["admin", "management"]
    assert client.put("/departments/settings", json={"routing_mode": "sometimes"}).status_code == 400
    ok = client.put("/departments/settings", json={"whole_business_roles": ["admin", "management", "compliance"]})
    assert ok.status_code == 200 and "compliance" in ok.json()["whole_business_roles"]
    client.put("/departments/settings", json={"whole_business_roles": ["admin", "management"]})

"""Department assistants, proven generic on two different businesses (a bank and a retailer).

Run: AGENT_TEST_PG="host=localhost port=5433 user=postgres password=..." python -m pytest tests/test_departments.py -q
"""
import asyncio
import json
import re

import pytest

from tests.test_agent_engine import PROMPTS, client, db, env, fake_llm, pending, wait_wf  # noqa: F401

BANK_SQL = """
CREATE SCHEMA bank;
CREATE TABLE bank.products (product_id int PRIMARY KEY, product_type text, name text, interest_rate numeric);
INSERT INTO bank.products VALUES (1,'LOAN','Home loan',8.5),(2,'LOAN','Car loan',9.5),
  (3,'FD','1-year FD',6.5),(4,'FD','5-year FD',7.0),(5,'CARD','Platinum card',36.0);
CREATE TABLE bank.loan_accounts (account_id int, product_id int, amount numeric, status text);
INSERT INTO bank.loan_accounts VALUES (1,1,5000000,'active'),(2,2,800000,'active'),(3,1,3000000,'closed');
CREATE TABLE bank.fd_accounts (fd_id int, product_id int, amount numeric, maturity_date date);
INSERT INTO bank.fd_accounts VALUES (1,3,100000,'2026-12-01'),(2,4,250000,'2030-01-01');
CREATE SCHEMA retail;
CREATE TABLE retail.store_daily (day date, store text, footfall int, sales int);
INSERT INTO retail.store_daily VALUES ('2026-12-01','Pune',1000,120),('2026-12-01','Delhi',800,80);
CREATE TABLE retail.web_daily (day date, visits int, orders int);
INSERT INTO retail.web_daily VALUES ('2026-12-01',20000,400);
"""


def _glossary(prompt):
    return dict(re.findall(r"^- (\w[\w ]*?) = (.+)$", prompt.split("DATA:")[0], re.M))


async def dept_fake(system, prompt, purpose="", agent=""):
    PROMPTS.append(system + "\n" + prompt)
    if purpose == "dept_check" and "THIS DEPARTMENT:" in prompt:
        dept = re.search(r"THIS DEPARTMENT: (.+)", prompt).group(1).split(" > ")[-1]
        q = prompt.split("QUESTION:")[-1].strip()
        if re.search(r"matur|fixed deposit", q, re.I) and dept != "Fixed Deposits":
            return json.dumps({"in_scope": False, "kind": "data", "question": q, "belongs_to": "Fixed Deposits"})
        if re.search(r"prepayment|policy", q, re.I):
            return json.dumps({"in_scope": True, "kind": "knowledge", "question": q})
        g = _glossary(prompt)
        for term, meaning in g.items():
            if term.lower() in q.lower():
                return json.dumps({"in_scope": True, "kind": "data", "question": f"{q} ({term} means {meaning})",
                                   "terms_used": [term]})
        return json.dumps({"in_scope": True, "kind": "data", "question": q})
    if purpose == "dept_check":  # whole business
        return json.dumps({"kind": "data", "question": prompt.split("QUESTION:")[-1].strip()})
    if purpose == "dept_knowledge":
        return json.dumps({"answer": "Prepayment is free after 12 months [1]."})
    if purpose == "nl2sql" and "Department:" in prompt:
        if "SNEAKY" in prompt:
            return json.dumps({"sql": "SELECT SUM(amount) FROM bank.fd_accounts"})
        if "bank.products" in prompt:
            return json.dumps({"sql": "SELECT AVG(interest_rate) AS roi FROM bank.products"})
        if "retail.web_daily" in prompt:
            return json.dumps({"sql": "SELECT SUM(orders)::numeric / SUM(visits) AS conversion FROM retail.web_daily"})
        if "retail.store_daily" in prompt:
            return json.dumps({"sql": "SELECT SUM(sales)::numeric / SUM(footfall) AS conversion FROM retail.store_daily"})
    if purpose == "propose_departments":
        return json.dumps({"departments": [
            {"name": "Treasury", "parent": None, "description": "Liquidity and deposits pricing",
             "terms": [{"term": "ROI", "meaning": "yield on investments"}],
             "tables": [{"schema": "bank", "table": "products", "row_filter": "product_type = 'FD'"}]}]})
    return await fake_llm(system, prompt, purpose, agent)


@pytest.fixture(scope="module")
def setup(client, env):  # noqa: F811
    from agent_engine import llm
    from dictionary import store as dd_store
    from knowledge import store as kb_store
    from privacy import policy
    from departments import store as dstore
    from departments.api import router as departments_router

    for mod in (dstore, dd_store, kb_store, policy):
        mod._ready = False
    db(env, BANK_SQL)
    parts = dict(p.split("=", 1) for p in env["base"].split())
    for cid, name, schema in (("c-bank", "Core banking", "bank"), ("c-retail", "Retail DW", "retail")):
        db(env, "INSERT INTO connectors VALUES (%s,'w1',%s,'postgres','source',%s,%s,%s,%s,%s,%s,true)",
           cid, name, parts.get("host", "localhost"), int(parts.get("port", 5432)), "aibridge_agent_test",
           parts.get("user", "postgres"), parts.get("password", ""), schema)
    policy.set_role("user-1", "admin")
    client.app.include_router(departments_router)
    llm.set_llm(dept_fake)
    yield client
    llm.set_llm(fake_llm)
    for mod in (dstore, dd_store, kb_store, policy):
        mod._ready = False


def _bank(client):
    def mk(name, desc, parent=None):
        r = client.post("/departments", json={"name": name, "description": desc, "parent_id": parent})
        assert r.status_code == 200, r.text
        return r.json()["id"]
    retail = mk("Retail Banking", "Branches and retail products")
    ids = {"Retail Banking": retail,
           "Loans": mk("Loans", "Home, car and personal loans", retail),
           "Fixed Deposits": mk("Fixed Deposits", "Term deposits", retail),
           "Credit Cards": mk("Credit Cards", "Card products", retail),
           "Insurance": mk("Insurance", "Policies sold to customers")}
    client.put(f"/departments/{retail}/terms", json={"items": [{"term": "Customer", "meaning": "account holder"}]})
    client.put(f"/departments/{ids['Loans']}/terms", json={"items": [
        {"term": "ROI", "meaning": "interest rate charged on loans"}]})
    client.put(f"/departments/{ids['Fixed Deposits']}/terms", json={"items": [
        {"term": "ROI", "meaning": "interest rate paid on deposits"}]})
    for name, items in (("Loans", [{"connector_id": "c-bank", "schema_name": "bank", "table_name": "products",
                                     "row_filter": "product_type = 'LOAN'"},
                                    {"connector_id": "c-bank", "schema_name": "bank", "table_name": "loan_accounts"}]),
                        ("Fixed Deposits", [{"connector_id": "c-bank", "schema_name": "bank", "table_name": "products",
                                             "row_filter": "product_type = 'FD'"},
                                            {"connector_id": "c-bank", "schema_name": "bank",
                                             "table_name": "fd_accounts"}])):
        r = client.put(f"/departments/{ids[name]}/scope", json={"items": items})
        assert r.status_code == 200, r.text
    return ids


def test_same_question_means_different_things_per_department(setup):
    client = setup
    ids = _bank(client)
    first = client.post("/departments/ask", json={"question": "What is the ROI?"}).json()
    assert first["type"] == "need_department" and "Loans" in first["text"] and "Whole business" in first["text"]

    assert client.post("/departments/select", json={"choice": "Loans"}).status_code == 200
    PROMPTS.clear()
    loans = client.post("/departments/ask", json={"question": "What is the ROI?"}).json()
    assert loans["type"] == "answer", loans
    assert float(loans["rows"][0][0]) == pytest.approx(9.0)  # LOAN products only: (8.5 + 9.5) / 2
    sql_prompt = next(p for p in PROMPTS if "SCHEMA (" in p)
    assert "ROI = interest rate charged on loans" in sql_prompt and "Customer = account holder" in sql_prompt
    assert "bank.fd_accounts" not in sql_prompt and "product_type = 'LOAN'" in sql_prompt
    assert "WHERE product_type = 'LOAN'" in loans["sql"]

    client.post("/departments/select", json={"choice": "Fixed Deposits"})
    fd = client.post("/departments/ask", json={"question": "What is the ROI?"}).json()
    assert float(fd["rows"][0][0]) == pytest.approx(6.75)  # FD products only
    assert ids


def test_out_of_scope_names_the_right_department(setup):
    client = setup
    client.post("/departments/select", json={"choice": "Loans"})
    r = client.post("/departments/ask", json={"question": "How many FDs matured this month?"}).json()
    assert r["type"] == "refused"
    assert r["text"] == "Sorry, I'm not trained on that. The Fixed Deposits team's assistant can help with it."


def test_sql_outside_the_department_is_blocked_even_if_the_ai_writes_it(setup):
    client = setup
    client.post("/departments/select", json={"choice": "Loans"})
    r = client.post("/departments/ask", json={"question": "SNEAKY total of all deposits on loans"}).json()
    assert r["type"] == "error" and "Loans" in r["text"]
    blocked = [p for p in PROMPTS if "outside this department's data" in p]
    assert blocked, "Sarah should have been told the table is outside the department"


def test_documents_only_from_the_department(setup, env):
    client = setup
    from knowledge import store as kb
    ws = "user:user-1"
    loans_id = next(d["id"] for d in client.get("/departments").json()["departments"] if d["name"] == "Loans")
    src = kb.add_source(ws, "document", "Loan policy",
                        "Prepayment of home loans is free after 12 months. Policy applies to all loan products.")
    other = kb.add_source(ws, "document", "Card policy", "Card prepayment policy: not applicable to cards.")
    client.put(f"/departments/{loans_id}/documents", json={"source_ids": [src["id"]]})
    client.post("/departments/select", json={"choice": "Loans"})
    r = client.post("/departments/ask", json={"question": "What is the prepayment policy?"}).json()
    assert r["type"] == "answer" and r["sources"] and all(s["title"] == "Loan policy" for s in r["sources"])
    assert other


def test_whole_business_only_for_allowed_roles(setup):
    client = setup
    from departments import assistant, store as dstore
    ws = "user:user-1"
    analyst = {"id": "user-2", "email": "ana@example.com", "role": "analyst"}
    with pytest.raises(PermissionError):
        assistant.choose(ws, "ana@example.com", analyst, "analyst", "whole business")
    opts = assistant.options_for(ws, analyst, "analyst")
    assert not opts["whole_business"]
    # assign ana to Credit Cards only: she sees just that department
    cc = next(d["id"] for d in client.get("/departments").json()["departments"] if d["name"] == "Credit Cards")
    client.post("/departments/members", json={"email": "ana@example.com", "department_id": cc})
    assert [d["name"] for d in assistant.options_for(ws, analyst, "analyst")["departments"]] == ["Credit Cards"]
    # admin can use the whole business, and it sees every department's rows
    assert client.post("/departments/select", json={"choice": "whole business"}).status_code == 200
    whole = client.post("/departments/ask", json={"question": "What is the average ROI?"}).json()
    assert whole["department"] == "Whole business"
    assert float(whole["rows"][0][0]) == pytest.approx((8.5 + 9.5 + 6.5 + 7.0) / 4)
    assert dstore.whole_business_roles(ws) == ["admin", "management"]


def test_same_engine_works_for_a_retailer(setup):
    from departments import assistant, store as dstore
    ws = "w-retail"
    stores = dstore.save_department(ws, "Stores", "Physical shops")
    ecom = dstore.save_department(ws, "E-commerce", "Website and app")
    dstore.set_terms(stores["id"], [{"term": "Conversion", "meaning": "store sales divided by footfall"}])
    dstore.set_terms(ecom["id"], [{"term": "Conversion", "meaning": "orders divided by website visits"}])
    dstore.set_scope(stores["id"], [{"connector_id": "c-retail", "schema_name": "retail", "table_name": "store_daily"}])
    dstore.set_scope(ecom["id"], [{"connector_id": "c-retail", "schema_name": "retail", "table_name": "web_daily"}])
    user = {"id": "u-r", "email": "raj@shop.example", "role": "analyst"}

    async def run():
        assistant.choose(ws, "raj@shop.example", user, "analyst", "E-commerce")
        web = await assistant.ask(ws, user, "What is our conversion?")
        assistant.choose(ws, "raj@shop.example", user, "analyst", "Stores")
        shop = await assistant.ask(ws, user, "What is our conversion?")
        return web, shop

    web, shop = asyncio.run(run())
    assert float(web["rows"][0][0]) == pytest.approx(0.02)          # 400 / 20000
    assert float(shop["rows"][0][0]) == pytest.approx(200 / 1800)   # (120 + 80) / (1000 + 800)
    assert any("Conversion = orders divided by website visits" in p for p in PROMPTS)


def test_marcus_drafts_departments_for_approval(setup):
    client = setup
    r = client.post("/departments/propose", json={"connector_id": "c-bank"})
    item = pending(client, r.json()["workflow_id"])
    assert item["details"]["departments"][0]["name"] == "Treasury"
    drafts = {d["name"]: d for d in client.get("/departments").json()["departments"]}
    assert drafts["Treasury"]["status"] == "draft"
    client.post(f"/agents/engine/approvals/{item['id']}/approve", json={})
    wait_wf(client, r.json()["workflow_id"], lambda w: w["state"] in ("done", "failed"))
    live = {d["name"]: d for d in client.get("/departments").json()["departments"]}
    assert live["Treasury"]["status"] == "active" and live["Treasury"]["tables"] == 1


def test_row_filters_are_validated(setup):
    client = setup
    loans = next(d["id"] for d in client.get("/departments").json()["departments"] if d["name"] == "Loans")
    r = client.put(f"/departments/{loans}/scope", json={"items": [
        {"connector_id": "c-bank", "schema_name": "bank", "table_name": "products",
         "row_filter": "product_type = 'LOAN'; DROP TABLE bank.products"}]})
    assert r.status_code == 400


def test_telegram_asks_department_then_answers_within_it(setup, monkeypatch):
    from tests.test_messaging import FakeChannel
    from agents.messaging.message_router import MessageRouter

    monkeypatch.setenv("MESSAGING_WORKSPACE_ID", "user:user-1")
    monkeypatch.setenv("MESSAGING_ROLE", "analyst")
    bot = MessageRouter()
    ch = FakeChannel()
    bot.agents["telegram"] = ch

    def say(text):
        ch.sent.clear()
        asyncio.run(bot.handle("telegram", {"chat": "555", "text": text}))
        return [o[1] for o in ch.sent if o[0] in ("msg", "error")]

    asked = say("What is the ROI?")
    assert any("Which department do you belong to?" in m for m in asked)
    assert not any("Whole business" in m for m in asked)  # analyst role
    assert any("You're with *Loans*" in m for m in say("Loans"))
    answer = say("What is the ROI?")
    assert answer[0] == "🔎 …" and len(answer) >= 2
    refused = say("How many FDs matured this month?")
    assert "The Fixed Deposits team's assistant can help with it." in refused[-1]
    assert any("You're with *Loans*" in m for m in say("/department"))

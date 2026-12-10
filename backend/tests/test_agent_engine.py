"""End-to-end tests for the agent engine on a real PostgreSQL with AIBridge's
actual agent tables (ai_agents, agent_tasks, hil_queue, agent_comms).

    cd backend
    AGENT_TEST_PG="host=localhost port=5433 user=postgres password=postgres123" \
        python -m pytest tests/test_agent_engine.py -q

It creates and drops its own database (aibridge_agent_test), so your real
data is never touched. No AI provider is called: a scripted fake LLM answers.
"""
from __future__ import annotations

import asyncio
import json
import os
import socket
import subprocess
import sys
import threading
import time
import types
import uuid
from pathlib import Path

import pytest
from fastapi import FastAPI, Request

psycopg2 = pytest.importorskip("psycopg2")

BACKEND = Path(__file__).resolve().parents[1]
TEST_DB = "aibridge_agent_test"
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "init.defaultBranch=main"]

SCHEMA_SQL = """
CREATE TABLE ai_agents (id uuid PRIMARY KEY, name varchar, role varchar, emoji varchar, personality text,
  capabilities text[], status varchar, current_task text, last_active timestamp, tasks_today integer,
  tasks_total integer, layer varchar, created_at timestamp DEFAULT NOW());
CREATE TABLE agent_tasks (id uuid PRIMARY KEY, agent_id uuid, task_type varchar, description text, status varchar,
  hil_required boolean, hil_approved boolean, hil_approved_by varchar, hil_approved_at timestamp,
  started_at timestamp, completed_at timestamp, result text, error text, metadata jsonb,
  created_at timestamp DEFAULT NOW(), agent_name varchar);
CREATE TABLE hil_queue (id uuid PRIMARY KEY, agent_id uuid, agent_name varchar, task_id uuid, title varchar,
  description text, risk_level varchar, action_type varchar, payload jsonb, status varchar,
  expires_at timestamp, responded_at timestamp, response varchar, created_at timestamp DEFAULT NOW());
CREATE TABLE agent_comms (id uuid PRIMARY KEY DEFAULT gen_random_uuid(), from_agent varchar, to_agent varchar,
  message text, message_type varchar, priority varchar, read boolean, created_at timestamp DEFAULT NOW());
CREATE TABLE connectors (id varchar PRIMARY KEY, workspace_id varchar, name varchar, connector_type varchar,
  role varchar, host varchar, port integer, database_name varchar, username varchar, password varchar,
  source_schema varchar, is_active boolean DEFAULT true);
CREATE TABLE pipelines (id varchar PRIMARY KEY, name varchar, connector_id varchar, target_connector_id varchar,
  warehouse_schema varchar);
CREATE SCHEMA warehouse;
CREATE TABLE warehouse.fact_listing (listing_id int, brand text, fuel_type text, price text);
CREATE SCHEMA crm;
CREATE TABLE crm.customers (customer_id int, full_name text, email text, mobile_no text, pan_number text,
  aadhaar text, card_no text, city text, plan text);
INSERT INTO crm.customers VALUES
  (1,'Kalesh Venna','kalesh@example.com','9876543210','ABCPE1234F','234567890124','4111111111111111','Bengaluru','Gold'),
  (2,'Ravi Kumar','ravi.k@example.in','9123456780','BQKPR5678M','234567890124','5500000000000004','Hyderabad','Silver'),
  (3,'Anita Rao','anita@example.org','8765432109','CXRPA4321K','234567890124','4012888888881881','Chennai','Gold');
CREATE SCHEMA staging;
CREATE TABLE staging.stg_customers AS SELECT * FROM crm.customers;
INSERT INTO warehouse.fact_listing VALUES
  (1,'Maruti','Petrol','$5,50,000'), (2,'Hyundai','Diesel','$8,20,000'),
  (3,'Maruti','Petrol','$4,90,000'), (4,'Tata','Electric','$12,40,000');
CREATE SCHEMA raw_cars;
CREATE TABLE raw_cars.brands (brand_id int PRIMARY KEY, brand_name text);
INSERT INTO raw_cars.brands VALUES (1,'Maruti'), (2,'Hyundai'), (3,'Tata');
CREATE TABLE raw_cars.listings (listing_id int, brand_id int, fuel_type text, price numeric, city text,
  listed_on date, seller_email text);
INSERT INTO raw_cars.listings
SELECT g, 1 + g % 3,
       CASE WHEN g <= 20 THEN 'Petrol' WHEN g <= 24 THEN 'petrol' WHEN g <= 27 THEN 'PETROL'
            WHEN g <= 42 THEN 'Diesel' WHEN g <= 45 THEN 'diesel' WHEN g <= 53 THEN 'Electric'
            WHEN g = 54 THEN 'electrik' WHEN g <= 58 THEN 'Hybrid' WHEN g = 59 THEN 'hybridd' ELSE 'Gas' END,
       300000 + g * 1000, (ARRAY['Pune','Delhi','Mumbai'])[1 + g % 3], DATE '2026-01-01' + g,
       'seller' || g || '@example.com'
  FROM generate_series(1, 60) g;
CREATE TABLE staging.stg_listings AS SELECT * FROM raw_cars.listings;
INSERT INTO staging.stg_listings VALUES (61, 1, 'DIESEL', 1, 'Pune', DATE '2026-03-01', 'x@example.com'),
                                       (62, 1, 'LPG', 1, 'Pune', DATE '2026-03-01', 'y@example.com');
"""

AGENT_ROWS = [("Sarah", "internal"), ("Quinn", "internal"), ("Marcus", "internal"), ("Maya", "internal"),
              ("Dev (ETL)", "internal"), ("Monitor Agent", "company"), ("Test Agent", "company"),
              ("Dev Agent", "company"), ("QA Agent", "company"), ("Sales Agent", "company")]


def _dsn(base: str, db: str) -> str:
    return f"{base} dbname={db}"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# --------------------------------------------------------------- fixtures
@pytest.fixture(scope="module")
def env(tmp_path_factory):
    base = os.getenv("AGENT_TEST_PG", "host=localhost port=5433 user=postgres")
    try:
        admin = psycopg2.connect(_dsn(base, "postgres"))
    except psycopg2.OperationalError as exc:
        pytest.skip(f"no PostgreSQL for tests ({exc}); set AGENT_TEST_PG")
    admin.autocommit = True
    with admin.cursor() as cur:
        cur.execute(f"DROP DATABASE IF EXISTS {TEST_DB}")
        cur.execute(f"CREATE DATABASE {TEST_DB}")
    conn = psycopg2.connect(_dsn(base, TEST_DB))
    with conn, conn.cursor() as cur:
        cur.execute(SCHEMA_SQL)
        for name, layer in AGENT_ROWS:
            cur.execute("INSERT INTO ai_agents (id,name,role,emoji,status,layer,tasks_today,tasks_total) "
                        "VALUES (%s,%s,'x','🤖','online',%s,0,0)", (str(uuid.uuid4()), name, layer))
        parts = dict(p.split("=", 1) for p in base.split())
        cur.execute("INSERT INTO connectors VALUES ('c-wh','w1','Warehouse PG','postgres','both',%s,%s,%s,%s,%s,"
                    "'warehouse',true)", (parts.get("host", "localhost"), int(parts.get("port", 5432)), TEST_DB,
                                          parts.get("user", "postgres"), parts.get("password", "")))
        cur.execute("INSERT INTO pipelines VALUES ('p-cars','Used cars','c-wh','c-wh','warehouse')")
        cur.execute("INSERT INTO connectors VALUES ('c-crm','w1','CRM PG','postgres','both',%s,%s,%s,%s,%s,"
                    "'crm',true)", (parts.get("host", "localhost"), int(parts.get("port", 5432)), TEST_DB,
                                    parts.get("user", "postgres"), parts.get("password", "")))
        cur.execute("INSERT INTO connectors VALUES ('c-cars','w1','Cars PG','postgres','source',%s,%s,%s,%s,%s,"
                    "'raw_cars',true)", (parts.get("host", "localhost"), int(parts.get("port", 5432)), TEST_DB,
                                         parts.get("user", "postgres"), parts.get("password", "")))

    repo = tmp_path_factory.mktemp("repo")
    (repo / "tests").mkdir()
    (repo / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    (repo / "tests" / "test_calc.py").write_text("from calc import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n")
    (repo / "pytest.ini").write_text("[pytest]\npythonpath = .\n")
    subprocess.run([*GIT, "init", "-q"], cwd=repo, check=True)
    subprocess.run([*GIT, "add", "."], cwd=repo, check=True)
    subprocess.run([*GIT, "commit", "-qm", "init"], cwd=repo, check=True)

    port = _free_port()
    os.environ.update({
        "PG_HOST": parts.get("host", "localhost"), "PG_PORT": parts.get("port", "5432"), "PG_DB": TEST_DB,
        "PG_USER": parts.get("user", "postgres"), "PG_PASSWORD": parts.get("password", ""),
        "AGENT_REPO_DIR": str(repo), "AGENT_WORKTREE_DIR": str(repo.parent / "wt"),
        "AGENT_SELF_URL": f"http://127.0.0.1:{port}",
        # tiny pool: 10 agents + API must queue for connections, never fail
        "AGENT_PG_POOL_MAX": "3",
        "AIBRIDGE_MASTER_KEY_FILE": str(repo.parent / "keys" / "master.key"),  # never the real ~/.aibridge key
    })
    os.environ.pop("DATABASE_URL", None)
    yield {"base": base, "repo": repo, "port": port}
    conn.close()
    with admin.cursor() as cur:
        cur.execute(f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname='{TEST_DB}' "
                    "AND pid <> pg_backend_pid()")
        cur.execute(f"DROP DATABASE IF EXISTS {TEST_DB}")
    admin.close()


EVENTS: list = []
PROMPTS: list = []
ETL_CALLS: list = []


async def fake_llm(system, prompt, purpose="", agent=""):
    PROMPTS.append(system + "\n" + prompt)
    if purpose == "propose_agents":
        assert "Claims above" in prompt and "Loss ratio" in prompt and "Table customers" in prompt
        return json.dumps({"domain": "Motor insurance", "agents": [
            {"name": "Priya", "role": "Claims Analyst", "emoji": "🧾", "persona": "Precise and calm.",
             "responsibilities": ["Track claim approvals"], "kpis": ["Loss ratio"],
             "sample_questions": ["What is our loss ratio by plan?"], "tables": ["customers"]},
            {"name": "Arjun", "role": "Retention Lead", "emoji": "🤝", "persona": "Warm, practical.",
             "responsibilities": ["Renewals"], "kpis": [], "sample_questions": ["Who is at risk?"], "tables": []}]})
    if purpose == "specialist_route":
        if "approval" in prompt.split("QUESTION:")[-1].lower():
            return json.dumps({"mode": "knowledge", "answer": "Claims above ₹5,00,000 need a senior adjuster [1].",
                               "definitions_used": []})
        return json.dumps({"mode": "data", "data_question": "Count Gold plan customers per city (Loss ratio not needed)",
                           "definitions_used": ["Gold plan"]})
    if purpose == "describe_table":
        assert "seller1@example.com" not in prompt  # sensitive samples never reach the AI
        if "raw_cars.listings" in prompt:
            assert "values: Diesel, Electric, Gas, Hybrid, Petrol" in prompt
            return json.dumps({"business_name": "Car listings", "description": "Cars offered for sale.",
                               "entity": "listing", "grain": "one row per listing",
                               "columns": [{"name": "fuel_type", "business_name": "Fuel",
                                            "description": "Fuel the car runs on"},
                                           {"name": "not_a_column", "description": "ignored"}]})
        return json.dumps({"business_name": "Brands", "description": "Car makers.", "columns": []})
    if purpose == "category_synonyms":
        if "fuel_type" in prompt:
            return json.dumps({"groups": [{"canonical": "Petrol", "variants": ["Gas"]}]})
        return json.dumps({"groups": []})
    if purpose == "nl2sql" and "Gold plan customers per city" in prompt:
        assert "BUSINESS CONTEXT" in prompt and "Loss ratio = claims paid / premiums earned" in prompt
        return json.dumps({"sql": "SELECT city, COUNT(*) AS customers FROM crm.customers WHERE plan='Gold' "
                                  "GROUP BY city ORDER BY city"})
    if purpose == "nl2sql" and "crm.customers" in prompt:
        return json.dumps({"sql": "SELECT full_name, email, mobile_no, pan_number, city FROM crm.customers "
                                  "ORDER BY customer_id", "explanation": "Customer list"})
    if purpose == "nl2sql":
        return json.dumps({"sql": "SELECT fuel_type, COUNT(*) AS listings, "
                                  "AVG(CAST(REPLACE(REPLACE(price,'$',''),',','') AS NUMERIC)) AS avg_price "
                                  "FROM warehouse.fact_listing GROUP BY fuel_type ORDER BY avg_price DESC",
                           "explanation": "Average price by fuel type"})
    if purpose == "quality_review":
        return json.dumps({"verdict": "pass", "score": 93, "issues": []})
    if purpose == "insights":
        return json.dumps({"headline": "Electric cars list highest", "insights": [
            {"title": "Electric premium", "detail": "Highest average price", "action": "Stock more EVs"}], "caveats": []})
    if purpose == "compose_answer":
        return json.dumps({"answer": "**Electric** cars have the highest average price."})
    if purpose == "parse_request":
        return json.dumps({"company": "AIAC", "context": "insurance analytics"})
    if purpose == "outreach":
        return json.dumps({"subject": "Faster insurance analytics", "email": "Hi…", "linkedin_note": "Hi",
                           "follow_up_in_days": 5})
    if purpose == "plan_etl":
        return json.dumps({"action": "build_pipeline", "source_connector": "Used car CSV",
                           "target_connector": "Warehouse PG", "tables": [], "pipeline_name": "Used cars v2",
                           "source_description": "Used car listings across Indian cities",
                           "analytics_goals": "price by fuel type", "scd_type": "1",
                           "warehouse_schema": "warehouse_cars"})
    if purpose == "fix":
        return json.dumps({"root_cause": "add() subtracts", "explanation": "use +", "confidence": 95,
                           "edits": [{"file": "calc.py", "search": "return a - b", "replace": "return a + b"}]})
    if purpose == "code_review":
        return json.dumps({"verdict": "approve", "score": 90, "summary": "Correct minimal fix.", "concerns": []})
    if purpose == "morning_brief":
        return "All good."
    raise AssertionError(f"unexpected LLM purpose {purpose}")


def _install_stubs():
    """Stand-ins for backend modules that need the full app (auth DB, agent_bus deps)."""
    auth = types.ModuleType("auth")

    class User:
        id = "user-1"
        email = "kalesh@example.com"

    async def get_current_user():
        return User()

    auth.get_current_user = get_current_user
    auth.create_token = lambda uid, email: f"token-{uid}"
    sys.modules["auth"] = auth

    bus = types.ModuleType("agent_bus")

    async def broadcast_to_all(event):
        EVENTS.append(json.loads(json.dumps(event, default=str)))

    bus.broadcast_to_all = broadcast_to_all
    sys.modules["agent_bus"] = bus


def _fake_etl_app():
    """Mimics the ETL Agent endpoints Dev ETL drives (same paths and response shapes as main.py)."""
    app = FastAPI()

    def log(name, body=None, auth=""):
        ETL_CALLS.append({"call": name, "body": body, "auth": auth})

    @app.get("/connector/list")
    def connectors(request: Request):
        log("connector/list", auth=request.headers.get("authorization", ""))
        return {"success": True, "connectors": [
            {"id": "c-csv", "name": "Used car CSV", "connector_type": "duckdb", "role": "source"},
            {"id": "c-wh", "name": "Warehouse PG", "connector_type": "postgres", "role": "both"}]}

    @app.get("/pipeline/list")
    def pipelines():
        return {"success": True, "pipelines": [{"id": "p-cars", "name": "Used cars"}]}

    @app.get("/connector/{cid}/tables")
    def tables(cid: str):
        return {"success": True, "schemas": {"raw": [{"name": "raw_used_car_10k_sample"}]}}

    @app.post("/connector/{cid}/columns")
    async def columns(cid: str, request: Request):
        body = await request.json()
        return {"success": True, "tables": {t: [{"name": "Brand"}, {"name": "Fuel_Type"}, {"name": "Price"}]
                                            for t in body["table_names"]}}

    @app.post("/pipeline/run-phase-1")
    async def phase1(request: Request):
        log("run-phase-1", await request.json())
        return {"success": True, "approval_id": "appr-model", "data": {"data_model": {
            "fact_tables": [{"name": "fact_listing"}],
            "dimension_tables": [{"name": "dim_car"}, {"name": "dim_fuel"}]}}}

    @app.post("/pipeline/approve-model")
    async def approve_model(request: Request):
        log("approve-model", await request.json())
        return {"success": True, "approval_id": "appr-sql", "data": {"sql_scripts": {"scripts": [
            {"name": "dim_fuel", "sql": "INSERT INTO warehouse_cars.dim_fuel ..."},
            {"name": "fact_listing", "sql": "INSERT INTO warehouse_cars.fact_listing ..."}]}}}

    @app.post("/pipeline/approve-sql")
    async def approve_sql(request: Request):
        log("approve-sql", await request.json())
        return {"success": True, "blocked": False, "data": {"sql_scripts": {"scripts": []}}}

    @app.post("/pipeline/save")
    async def save(request: Request):
        log("save", await request.json())
        return {"success": True, "pipeline": {"id": "p-new", "name": "Used cars v2"}}

    @app.post("/pipeline/execute-async/{pid}")
    def execute(pid: str):
        log("execute", pid)
        return {"success": True, "run_id": "run-1"}

    @app.get("/pipeline/execute-async/{run_id}/status")
    def status(run_id: str):
        return {"success": True, "status": "success", "log_count": 0,
                "result": {"message": "✓ 7,148 rows loaded"}, "error": None}

    return app


@pytest.fixture(scope="module")
def client(env):
    sys.path.insert(0, str(BACKEND))
    _install_stubs()
    from agent_engine.config import reload_settings

    reload_settings()
    from agent_engine import llm, router, runtime
    from agent_engine.agents import dev_etl as dev_etl_mod

    dev_etl_mod.POLL_S = 0.2
    llm.set_llm(fake_llm)

    import uvicorn

    server = uvicorn.Server(uvicorn.Config(_fake_etl_app(), host="127.0.0.1", port=env["port"], log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(50):
        if server.started:
            break
        time.sleep(0.1)

    from contextlib import asynccontextmanager
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    @asynccontextmanager
    async def lifespan(app):
        await runtime.start()
        yield
        await runtime.stop()

    from dictionary.api import router as dictionary_router
    from knowledge.api import router as knowledge_router
    from privacy.api import router as privacy_router

    app = FastAPI(lifespan=lifespan)
    app.include_router(router)
    app.include_router(privacy_router)
    app.include_router(knowledge_router)
    app.include_router(dictionary_router)
    with TestClient(app) as c:
        yield c
    server.should_exit = True


# ----------------------------------------------------------------- helpers
def wait_wf(client, wf, until, timeout=60):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = client.get(f"/agents/engine/workflows/{wf}").json()
        if until(last):
            return last
        time.sleep(0.2)
    raise AssertionError(json.dumps(last, indent=1, default=str)[:3000])


def pending(client, wf, timeout=60):
    deadline = time.time() + timeout
    while time.time() < deadline:
        for a in client.get("/agents/engine/approvals").json()["approvals"]:
            if a["payload"]["workflow_id"] == wf:
                return a
        time.sleep(0.2)
    raise AssertionError("no approval appeared")


def db(env, sql, *args):
    conn = psycopg2.connect(_dsn(env["base"], TEST_DB))
    try:
        with conn, conn.cursor() as cur:
            cur.execute(sql, args)
            return cur.fetchall() if cur.description else None
    finally:
        conn.close()


# -------------------------------------------------------------------- tests
def test_roster_maps_all_ten_agents(client):
    r = client.get("/agents/engine/roster").json()
    assert r["missing"] == []
    assert {a["key"] for a in r["agents"]} == {"sarah", "quinn", "marcus", "maya", "dev_etl",
                                              "monitor", "test", "dev", "qa", "sales"}
    assert all(a["agent_id"] for a in r["agents"])


def test_data_team_answers_a_question(client, env):
    EVENTS.clear()
    r = client.post("/agents/engine/tasks", json={"agent": "sarah", "pipeline_id": "p-cars",
                                                   "instruction": "Average price by fuel type?"})
    assert r.status_code == 200, r.text
    wf = wait_wf(client, r.json()["workflow_id"], lambda w: w["state"] in ("done", "failed"))
    assert wf["state"] == "done", wf
    assert [s["agent"] for s in wf["steps"]] == ["sarah", "quinn", "marcus", "maya"]
    final = wf["final"]
    assert final["rows"][0][0] == "Electric" and final["rows"][0][1] == 1
    # live updates Mission Control / Virtual Office understand
    types_seen = {e["type"] for e in EVENTS}
    assert {"agent_update", "task_update", "comm", "workflow_done"} <= types_seen
    busy = [e for e in EVENTS if e["type"] == "agent_update" and e["agent"]["status"] == "busy"]
    assert {e["agent"]["key"] for e in busy} >= {"sarah", "quinn", "marcus", "maya"}
    # durable state in the existing tables
    sarah = db(env, "SELECT status, tasks_today, current_task FROM ai_agents WHERE name='Sarah'")[0]
    assert sarah[0] == "online" and sarah[1] >= 1 and sarah[2] is None
    assert db(env, "SELECT COUNT(*) FROM agent_comms")[0][0] >= 4


def test_data_team_needs_a_source(client):
    r = client.post("/agents/engine/tasks", json={"agent": "sarah", "instruction": "How many cars?"})
    assert r.status_code == 400


def test_sales_draft_approved_from_mission_control_button(client, env):
    """The existing /agents/hil/{id}/respond endpoint only updates hil_queue; the engine must resume."""
    r = client.post("/agents/engine/tasks", json={"agent": "sales", "instruction": "Draft outreach for AIAC"})
    wf_id = r.json()["workflow_id"]
    item = pending(client, wf_id)
    assert item["agent_name"] == "Sales Agent" and item["status"] == "pending"
    status = db(env, "SELECT status FROM ai_agents WHERE name='Sales Agent'")[0][0]
    assert status == "waiting"
    # what Mission Control's Approve button does today:
    db(env, "UPDATE hil_queue SET status='approved', response='approved', responded_at=NOW() WHERE id=%s", item["id"])
    wf = wait_wf(client, wf_id, lambda w: w["steps"][0]["status"] == "done", timeout=30)
    assert "Sales never sends" in wf["steps"][0]["result"]["status"]
    assert db(env, "SELECT hil_approved FROM agent_tasks WHERE id=%s", wf["steps"][0]["id"])[0][0] is True


def test_dev_etl_builds_a_pipeline_with_two_approvals(client):
    ETL_CALLS.clear()
    r = client.post("/agents/engine/tasks", json={
        "agent": "dev_etl", "instruction": "Build a warehouse from the used car CSV into warehouse_cars; "
                                           "goals: price by fuel type"})
    wf_id = r.json()["workflow_id"]
    model = pending(client, wf_id)
    assert model["title"].startswith("Review data model") and "dim_fuel" in model["description"]
    client.post(f"/agents/engine/approvals/{model['id']}/approve", json={})
    deadline = time.time() + 30
    while time.time() < deadline:
        sql = [a for a in client.get("/agents/engine/approvals").json()["approvals"]
               if a["payload"]["workflow_id"] == wf_id and a["title"].startswith("Review SQL")]
        if sql:
            break
        time.sleep(0.2)
    assert sql and sql[0]["risk_level"] == "high"
    assert len(sql[0]["details"]["scripts"]) == 2
    client.post(f"/agents/engine/approvals/{sql[0]['id']}/approve", json={})
    wf = wait_wf(client, wf_id, lambda w: w["state"] in ("done", "failed"))
    assert wf["state"] == "done", wf
    assert wf["final"]["pipeline_id"] == "p-new" and "7,148" in wf["final"]["message"]
    calls = [c["call"] for c in ETL_CALLS]
    order = [c for c in calls if c in ("run-phase-1", "approve-model", "approve-sql", "save", "execute")]
    assert order == ["run-phase-1", "approve-model", "approve-sql", "save", "execute"]
    save = next(c for c in ETL_CALLS if c["call"] == "save")["body"]
    assert save["warehouse_schema"] == "warehouse_cars" and save["connector_id"] == "c-csv"
    assert save["target_connector_id"] == "c-wh"
    assert ETL_CALLS[0]["auth"] == "Bearer token-user-1"  # acts as the requesting user


def test_dev_etl_rejected_model_stops_cleanly(client):
    r = client.post("/agents/engine/tasks", json={"agent": "dev_etl", "instruction": "Build cars warehouse"})
    wf_id = r.json()["workflow_id"]
    model = pending(client, wf_id)
    client.post(f"/agents/engine/approvals/{model['id']}/reject", json={"note": "wrong grain"})
    wf = wait_wf(client, wf_id, lambda w: w["state"] in ("done", "failed"))
    assert wf["final"]["status"] == "stopped"


def test_dev_team_fixes_a_failing_test(client, env):
    r = client.post("/agents/engine/tasks", json={"agent": "dev", "instruction": "Run the tests and fix failures"})
    wf_id = r.json()["workflow_id"]
    item = pending(client, wf_id, timeout=120)
    assert item["agent_name"] == "QA Agent" and "return a + b" in item["details"]["diff"]
    assert "a - b" in (env["repo"] / "calc.py").read_text()  # your working copy is untouched
    client.post(f"/agents/engine/approvals/{item['id']}/approve", json={})
    wf = wait_wf(client, wf_id, lambda w: any(s["agent"] == "qa" and s["status"] == "done" for s in w["steps"]))
    branch = next(s for s in wf["steps"] if s["agent"] == "qa")["result"]["branch"]
    shown = subprocess.run(["git", "show", f"{branch}:calc.py"], cwd=env["repo"], capture_output=True, text=True)
    assert "a + b" in shown.stdout


def test_monitor_health(client):
    r = client.post("/agents/engine/tasks", json={"agent": "monitor", "instruction": "health check"})
    wf = wait_wf(client, r.json()["workflow_id"], lambda w: w["steps"][0]["status"] in ("done", "failed"))
    assert wf["steps"][0]["status"] == "done", wf
    assert wf["steps"][0]["result"]["checks"]["runtime_db"] == "ok"


def test_cancel_waiting_task(client, env):
    r = client.post("/agents/engine/tasks", json={"agent": "sales", "instruction": "Draft outreach for AIAC"})
    wf_id = r.json()["workflow_id"]
    item = pending(client, wf_id)
    task_id = item["task_id"]
    assert client.post(f"/agents/engine/tasks/{task_id}/cancel").json()["status"] == "cancelled"
    assert db(env, "SELECT status FROM hil_queue WHERE id=%s", item["id"])[0][0] == "rejected"


# ------------------------------------------------------------- data masking
def test_quinn_scans_and_masking_needs_approval(client, env):
    r = client.post("/privacy/scan", json={"connector_id": "c-crm"})
    assert r.json()["mode"] == "agent", r.text
    item = pending(client, r.json()["workflow_id"])
    found = {(f["column_name"], f["level"]) for f in item["details"]["privacy"]}
    assert {("email", "confidential"), ("mobile_no", "confidential"), ("full_name", "confidential"),
            ("pan_number", "restricted"), ("aadhaar", "restricted"), ("card_no", "restricted")} <= found
    assert not any(f[0] in ("city", "plan", "customer_id") for f in found)
    # nothing is masked until approved
    assert client.get("/privacy/policies?connector_id=c-crm&status=active").json()["policies"] == []
    client.post(f"/agents/engine/approvals/{item['id']}/approve", json={})
    wait_wf(client, r.json()["workflow_id"], lambda w: w["state"] in ("done", "failed"))
    active = client.get("/privacy/policies?connector_id=c-crm&status=active").json()["policies"]
    assert len(active) >= 6
    restricted = [p for p in active if p["level"] == "restricted"]
    assert all(p["mask_at_load"] for p in restricted)


def test_ai_never_sees_raw_pii_and_results_are_masked_by_role(client, env):
    from privacy import policy

    policy.invalidate()
    PROMPTS.clear()
    r = client.post("/agents/engine/tasks", json={"agent": "sarah", "connector_id": "c-crm",
                                                   "instruction": "List our customers"})
    wf = wait_wf(client, r.json()["workflow_id"], lambda w: w["state"] in ("done", "failed"))
    assert wf["state"] == "done", wf
    everything_sent = "\n".join(PROMPTS)
    for raw in ("kalesh@example.com", "9876543210", "ABCPE1234F", "Kalesh Venna"):
        assert raw not in everything_sent, f"{raw} reached the AI"
    # analyst (default: not a workspace owner) sees masked values
    first = wf["final"]["rows"][0]
    assert first[0] == "K*** V***" and first[1] == "k****@example.com" and first[3] == "XXXXX1234X"
    assert first[4] == "Bengaluru"  # non-sensitive untouched
    # an admin sees confidential values, never restricted ones
    db(env, "INSERT INTO privacy_roles (user_id, role) VALUES ('user-1','admin')")
    wf2 = client.get(f"/agents/engine/workflows/{r.json()['workflow_id']}").json()
    admin_row = wf2["final"]["rows"][0]
    assert admin_row[1] == "kalesh@example.com" and admin_row[3] == "XXXXX1234X"
    db(env, "DELETE FROM privacy_roles WHERE user_id='user-1'")


def test_preview_shows_what_each_audience_sees(client):
    r = client.post("/privacy/preview", json={"connector_id": "c-crm", "table": "customers"}).json()
    cols = r["columns"]
    email = cols.index("email")
    assert r["analyst"][0][email] == "k****@example.com" and r["ai"][0][email] == "k****@example.com"
    assert "email" in r["masked_for_analyst"] and "city" not in r["masked_for_analyst"]


def test_warehouse_gets_masked_data_at_load(client, env):
    import privacy

    parts = dict(p.split("=", 1) for p in env["base"].split())
    target = {"connector_type": "postgres", "host": parts.get("host"), "port": int(parts.get("port", 5432)),
              "database": TEST_DB, "username": parts.get("user"), "password": parts.get("password", "")}
    n = privacy.mask_staging(target, "staging", "c-crm", ["customers"], log=lambda m: None)
    assert n > 0
    pans = [r[0] for r in db(env, "SELECT pan_number FROM staging.stg_customers ORDER BY customer_id")]
    # PAN defaults to 'encrypt': the warehouse holds ciphertext, never the PAN (not even a masked form)
    assert all(p.startswith("enc:v1:pan:") for p in pans) and not any("1234" in p for p in pans)
    cards = [r[0] for r in db(env, "SELECT card_no FROM staging.stg_customers")]
    assert all(c.startswith("enc:v1:card_number:") for c in cards) and "4111111111111111" not in str(cards)
    emails = [r[0] for r in db(env, "SELECT email FROM staging.stg_customers")]
    assert "kalesh@example.com" in emails  # confidential: masked on read, not at load


def test_prompt_guard_round_trip():
    from privacy import guard_prompt, restore

    (p,), m = guard_prompt("orders for kalesh@example.com, PAN ABCPE1234F")
    assert "kalesh@example.com" not in p and "ABCPE1234F" not in p
    assert restore(f"SELECT * FROM o WHERE email = '{list(m)[0]}'", m).endswith("'kalesh@example.com'")


# ---------------------------------------------------------- context agents
def test_knowledge_base_ingest_and_search(client):
    doc = ("Motor Claims Policy\n\nClaims above ₹5,00,000 need senior adjuster approval before payment.\n\n"
           "Gold plan customers get roadside assistance and a 48-hour claim decision.")
    r = client.post("/knowledge/upload", files={"file": ("claims_policy.txt", doc.encode(), "text/plain")})
    assert r.status_code == 200, r.text
    assert r.json()["chunks"] >= 1
    r = client.post("/knowledge/kpis", json={"name": "Loss ratio", "formula": "claims paid / premiums earned",
                                            "unit": "%", "target": "below 65%", "alert_threshold": "70%"})
    assert r.status_code == 200, r.text
    r = client.post("/knowledge/schema", json={"connector_id": "c-crm"})
    assert r.status_code == 200, r.text
    hits = client.get("/knowledge/search", params={"q": "who approves big claims?"}).json()["results"]
    assert hits and "senior adjuster" in hits[0]["text"]
    sources = client.get("/knowledge/sources").json()["sources"]
    assert {s["kind"] for s in sources} == {"document", "schema"}
    schema_src = next(s for s in sources if s["kind"] == "schema")
    # the schema digest never stores raw personal data
    from knowledge import store as kb
    text = "\n".join(c["text"] for c in kb.search(sources[0]["workspace_id"], "email customers table", 10))
    assert "kalesh@example.com" not in text and "ABCPE1234F" not in text


def test_marcus_proposes_specialists_and_they_go_live(client, env):
    r = client.post("/knowledge/propose-agents", json={"connector_id": "c-crm"})
    wf_id = r.json()["workflow_id"]
    item = pending(client, wf_id)
    assert item["agent_name"] == "Marcus"
    assert [a["name"] for a in item["details"]["agents"]] == ["Priya", "Arjun"]
    assert client.get("/knowledge/agents").json()["agents"][0]["status"] == "proposed"
    client.post(f"/agents/engine/approvals/{item['id']}/approve", json={})
    wait_wf(client, wf_id, lambda w: w["state"] in ("done", "failed"))
    agents = client.get("/knowledge/agents").json()["agents"]
    assert {a["status"] for a in agents} == {"active"} and all(a["engine_key"] for a in agents)
    rows = db(env, "SELECT name, layer, status FROM ai_agents WHERE layer='client' ORDER BY name")
    assert rows == [("Arjun", "client", "online"), ("Priya", "client", "online")]
    roster = {a["name"] for a in client.get("/agents/engine/roster").json()["agents"]}
    assert {"Priya", "Arjun"} <= roster


def _priya_key(client):
    return next(a["engine_key"] for a in client.get("/knowledge/agents").json()["agents"] if a["name"] == "Priya")


def test_specialist_answers_policy_questions_from_documents(client):
    r = client.post("/agents/engine/tasks", json={"agent": _priya_key(client),
                                                   "instruction": "Which claims need senior approval?"})
    wf = wait_wf(client, r.json()["workflow_id"], lambda w: w["state"] in ("done", "failed"))
    assert wf["state"] == "done", wf
    assert "senior adjuster" in wf["final"]["answer"]
    assert wf["final"]["sources"][0]["title"] == "claims_policy.txt"


def test_specialist_briefs_data_team_with_client_definitions(client):
    r = client.post("/agents/engine/tasks", json={"agent": _priya_key(client),
                                                   "instruction": "How many Gold customers do we have per city?"})
    wf = wait_wf(client, r.json()["workflow_id"], lambda w: w["state"] in ("done", "failed"))
    assert wf["state"] == "done", wf
    agents = [s["agent"] for s in wf["steps"]]
    assert agents[0].startswith("ca_") and agents[1:] == ["sarah", "quinn", "marcus", "maya"]
    assert wf["final"]["agent"] == "Priya"
    assert sorted(r[0] for r in wf["final"]["rows"]) == ["Bengaluru", "Chennai"]


def test_retire_specialist(client, env):
    arjun = next(a for a in client.get("/knowledge/agents").json()["agents"] if a["name"] == "Arjun")
    assert client.post(f"/knowledge/agents/{arjun['id']}/retire").status_code == 200
    assert "Arjun" not in {a["name"] for a in client.get("/agents/engine/roster").json()["agents"]}
    assert db(env, "SELECT status FROM ai_agents WHERE name='Arjun'")[0][0] == "retired"


def test_website_reader_blocks_private_addresses():
    from knowledge import ingest

    for url in ("http://localhost:8888", "http://127.0.0.1/admin", "http://192.168.1.5"):
        try:
            ingest.fetch_site(url)
            raise AssertionError(f"{url} should be refused")
        except ingest.IngestError:
            pass
    text, title = ingest.html_to_text("<html><title>Acme Insurance</title><body><nav>menu</nav>"
                                      "<h1>Motor cover</h1><p>We settle claims in 48 hours.</p><script>x()</script></body></html>")
    assert title == "Acme Insurance" and "48 hours" in text and "x()" not in text


# ------------------------------------------------------------- dictionary
def test_dictionary_profiles_links_and_proposes_value_fixes(client, env):
    r = client.post("/dictionary/build", json={"connector_id": "c-cars"})
    assert r.json()["mode"] == "agent", r.text
    wf = r.json()["workflow_id"]
    item = pending(client, wf)
    fixes = {(m["raw_value"], m["canonical_value"], m["method"]) for m in item["details"]["value_maps"]}
    assert {("petrol", "Petrol", "case"), ("PETROL", "Petrol", "case"), ("diesel", "Diesel", "case"),
            ("electrik", "Electric", "fuzzy"), ("hybridd", "Hybrid", "fuzzy"), ("Gas", "Petrol", "ai")} <= fixes
    assert not any(m["column_name"] == "city" for m in item["details"]["value_maps"])

    tables = {t["table_name"]: t for t in client.get("/dictionary?connector_id=c-cars").json()["tables"]}
    assert tables["brands"]["table_role"] == "dimension" and tables["listings"]["table_role"] == "fact"
    cols = {c["column_name"]: c for c in tables["listings"]["columns"]}
    assert cols["brand_id"]["references_table"] == "brands" and cols["brand_id"]["column_role"] == "foreign_key"
    assert cols["listing_id"]["semantic_type"] == "identifier"
    assert cols["price"]["semantic_type"] == "money" and cols["listed_on"]["column_role"] == "date"
    assert cols["city"]["semantic_type"] == "geo" and cols["seller_email"]["semantic_type"] == "email"
    assert cols["fuel_type"]["description"] == "Fuel the car runs on"
    assert tables["listings"]["grain"] == "one row per listing"
    assert cols["fuel_type"]["values_status"] == "proposed"

    client.post(f"/agents/engine/approvals/{item['id']}/approve", json={})
    wait_wf(client, wf, lambda w: w["state"] in ("done", "failed"))
    assert client.get("/dictionary/value-maps?connector_id=c-cars&status=proposed").json()["value_maps"] == []
    fuel = next(c for c in client.get("/dictionary?connector_id=c-cars&table=listings").json()["tables"][0]["columns"]
                if c["column_name"] == "fuel_type")
    assert fuel["valid_values"] == ["Diesel", "Electric", "Hybrid", "Petrol"] and fuel["values_status"] == "approved"


def test_pipeline_standardises_values_in_staging(client, env):
    import dictionary

    parts = dict(p.split("=", 1) for p in env["base"].split())
    target = {"connector_type": "postgres", "host": parts.get("host"), "port": int(parts.get("port", 5432)),
              "database": TEST_DB, "username": parts.get("user"), "password": parts.get("password", "")}
    logs = []
    rep = dictionary.standardise_staging(target, "staging", "warehouse", "c-cars", "raw_cars", ["listings"],
                                         pipeline_id="p-x", run_id="run-9", log=logs.append)
    values = dict(db(env, "SELECT fuel_type, COUNT(*) FROM staging.stg_listings GROUP BY 1"))
    assert values == {"Petrol": 28, "Diesel": 19, "Electric": 9, "Hybrid": 5, "LPG": 1}, values
    assert rep["changed"] == 14 and [v["value"] for v in rep["new_values"]] == ["LPG"]
    audit = db(env, "SELECT reason FROM warehouse.dq_audit_log WHERE issue_type='standardised' AND run_id='run-9'")
    assert any("'electrik' → 'Electric'" in a[0] for a in audit) and any("'DIESEL' → 'Diesel'" in a[0] for a in audit)
    # the new case variant was learned; nothing else changed
    learned = client.get("/dictionary/value-maps?connector_id=c-cars&status=approved").json()["value_maps"]
    assert any(m["raw_value"] == "DIESEL" for m in learned)
    assert dict(db(env, "SELECT city, COUNT(*) FROM staging.stg_listings GROUP BY 1"))["Pune"] >= 20


def test_edits_survive_and_sarah_reads_the_dictionary(client, env):
    from dictionary import store as dstore

    t = client.get("/dictionary?connector_id=c-cars&table=listings").json()["tables"][0]
    price = next(c for c in t["columns"] if c["column_name"] == "price")
    r = client.patch(f"/dictionary/columns/{price['id']}", json={"description": "Asking price in rupees"})
    assert r.status_code == 200 and "description" in r.json()["edited"]
    dstore.save_descriptions(t["id"], {"columns": [{"name": "price", "description": "AI text"}]})
    price = next(c for c in client.get("/dictionary?connector_id=c-cars&table=listings").json()["tables"][0]["columns"]
                 if c["column_name"] == "price")
    assert price["description"] == "Asking price in rupees"

    PROMPTS.clear()
    r = client.post("/agents/engine/tasks", json={"agent": "sarah", "connector_id": "c-cars",
                                                   "instruction": "Average price by fuel type"})
    wait_wf(client, r.json()["workflow_id"], lambda w: w["state"] in ("done", "failed"))
    sent = next(p for p in PROMPTS if "SCHEMA (" in p)
    assert "Fuel the car runs on" in sent and "values: Diesel, Electric, Hybrid, Petrol" in sent
    assert "'electrik'='Electric'" in sent and "Asking price in rupees" in sent

    md = client.get("/dictionary/export?connector_id=c-cars&format=md").text
    assert "Car listings" in md and "`fuel_type`" in md
    csv_text = client.get("/dictionary/export?connector_id=c-cars").text
    assert "seller1@example.com" not in csv_text

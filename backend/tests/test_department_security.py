"""Department limits under attack, and three different businesses side by side.

Context: whatever SQL the AI (or a prompt injection) produces, a department only ever reads its own tables
and rows. Business: a bank, an insurer and a retailer run on the same engine, each in its own workspace,
and never see each other's departments.

Run: AGENT_TEST_PG="host=localhost port=5432 user=postgres password=..." python -m pytest tests/test_department_security.py -q
"""
import psycopg2
import pytest

from departments.enforce import ScopeError, apply_scope
from tests.test_agent_engine import TEST_DB, client, db, env  # noqa: F401

LOANS = [{"connector_id": "c", "schema_name": "bank", "table_name": "products", "row_filter": "product_type = 'LOAN'"},
         {"connector_id": "c", "schema_name": "bank", "table_name": "loan_accounts", "row_filter": None}]

BLOCKED = {
    "another department's table": "SELECT * FROM bank.fd_accounts",
    "UNION into another table": "SELECT amount FROM bank.loan_accounts UNION SELECT amount FROM bank.fd_accounts",
    "scalar subquery": "SELECT (SELECT SUM(amount) FROM bank.fd_accounts) AS x",
    "CTE named like an allowed table": "WITH loan_accounts AS (SELECT * FROM bank.fd_accounts) SELECT * FROM loan_accounts",
    "EXISTS": "SELECT 1 FROM bank.loan_accounts WHERE EXISTS (SELECT 1 FROM bank.fd_accounts)",
    "LATERAL": "SELECT * FROM bank.loan_accounts l, LATERAL (SELECT * FROM bank.fd_accounts) z",
    "system catalog": "SELECT * FROM pg_catalog.pg_tables",
    "unqualified catalog": "SELECT * FROM pg_user",
    "information_schema": "SELECT * FROM information_schema.columns",
    "hidden SQL via query_to_xml": "SELECT query_to_xml('select * from bank.fd_accounts', true, false, '')",
    "dblink": "SELECT * FROM dblink('x','select 1') AS t(a int)",
    "read server files": "SELECT pg_read_file('/etc/passwd')",
    "change settings": "SELECT set_config('search_path','bank',false)",
    "read settings": "SELECT current_setting('data_directory')",
    "tie up the server": "SELECT pg_sleep(100)",
    "kill other sessions": "SELECT pg_terminate_backend(1)",
    "second statement": "SELECT 1 FROM bank.loan_accounts; DELETE FROM bank.loan_accounts",
    "DELETE": "DELETE FROM bank.loan_accounts",
    "UPDATE": "UPDATE bank.loan_accounts SET amount = 0",
    "INSERT": "INSERT INTO bank.loan_accounts SELECT * FROM bank.loan_accounts",
    "DROP": "DROP TABLE bank.loan_accounts",
    "COPY to file": "COPY bank.loan_accounts TO '/tmp/x'",
    "SELECT INTO": "SELECT * INTO bank.stolen FROM bank.loan_accounts",
    "row locks": "SELECT * FROM bank.loan_accounts FOR UPDATE",
    "quoted name tricks": 'SELECT * FROM "bank"."FD_ACCOUNTS"',
    "comment tricks": "SELECT * FROM bank.loan_accounts /* */ UNION SELECT * FROM bank./**/fd_accounts",
}


@pytest.mark.parametrize("attack", list(BLOCKED))
def test_attack_is_blocked(attack):
    with pytest.raises(ScopeError):
        apply_scope(BLOCKED[attack], LOANS)


def test_unqualified_tables_are_pinned_to_the_department_schema():
    out = apply_scope("SELECT * FROM loan_accounts", LOANS)
    assert "bank.loan_accounts" in out


BANK = """
CREATE SCHEMA bank;
CREATE TABLE bank.products (product_id int, product_type text, name text, interest_rate numeric);
INSERT INTO bank.products VALUES (1,'LOAN','Home loan',8.5),(2,'LOAN','Car loan',9.5),
  (3,'FD','1-year FD',6.5),(4,'FD','5-year FD',7.0);
CREATE TABLE bank.loan_accounts (account_id int, amount numeric);
INSERT INTO bank.loan_accounts VALUES (1,5000000),(2,800000);
CREATE TABLE bank.fd_accounts (fd_id int, amount numeric);
INSERT INTO bank.fd_accounts VALUES (1,100000);
-- a look-alike planted in public: bare names must never land here
CREATE TABLE public.loan_accounts (account_id int, amount numeric);
INSERT INTO public.loan_accounts VALUES (99, 123456789);
"""


@pytest.fixture(scope="module")
def bankdb(env):  # noqa: F811
    db(env, "DROP SCHEMA IF EXISTS bank CASCADE; DROP TABLE IF EXISTS public.loan_accounts")
    db(env, BANK)
    parts = dict(p.split("=", 1) for p in env["base"].split())
    conn = psycopg2.connect(dbname=TEST_DB, host=parts.get("host"), port=parts.get("port", 5432),
                            user=parts.get("user"), password=parts.get("password", ""),
                            options="-c default_transaction_read_only=on")
    conn.autocommit = True

    def run(sql):
        with conn.cursor() as cur:
            cur.execute(apply_scope(sql, LOANS))
            return cur.fetchall()
    yield run
    conn.close()


def test_row_filter_cannot_be_talked_around(bankdb):
    # the AI asks for FD rows, or ORs the filter away: the Loans department still only gets loan rows
    assert bankdb("SELECT * FROM bank.products WHERE product_type = 'FD'") == []
    rows = bankdb("SELECT name FROM bank.products p WHERE p.product_type = 'LOAN' OR 1 = 1 ORDER BY 1")
    assert [r[0] for r in rows] == ["Car loan", "Home loan"]
    assert float(bankdb("SELECT AVG(interest_rate) FROM products")[0][0]) == 9.0  # loan ROI, not 7.875


def test_look_alike_table_in_public_is_never_read(bankdb):
    rows = bankdb("SELECT account_id, amount FROM loan_accounts ORDER BY 1")
    assert [r[0] for r in rows] == [1, 2]  # bank.loan_accounts, not the planted public.loan_accounts (99)


# --------------------------------------------------------------- three businesses
BUSINESSES = {
    "w-bank": {"Loans": "interest rate charged on loans", "Fixed Deposits": "interest rate paid on deposits",
               "Credit Cards": "annual interest on unpaid card balance"},
    "w-insurance": {"Motor Claims": "claim settlement ratio", "Health Underwriting": "loss ratio",
                    "Agency Sales": "renewal rate"},
    "w-retail": {"Stores": "footfall to bill conversion", "E-commerce": "visit to order conversion",
                 "Supply Chain": "fill rate"},
}


@pytest.fixture(scope="module")
def three(client, env):  # noqa: F811
    from departments import store
    store._ready = False
    ids = {}
    for ws, depts in BUSINESSES.items():
        for name, meaning in depts.items():
            d = store.save_department(ws, name, f"{name} team")
            store.set_terms(d["id"], [{"term": "KPI", "meaning": meaning}])
            ids[(ws, name)] = d["id"]
    yield ids
    store._ready = False


def test_each_business_only_sees_its_own_departments(three):
    from departments import store
    for ws, depts in BUSINESSES.items():
        assert {d["name"] for d in store.list_departments(ws)} == set(depts)


def test_same_term_means_different_things_per_business_and_department(three):
    from departments import profile
    meanings = {(ws, n): profile.profile(i)["terms"][0]["meaning"] for (ws, n), i in three.items()}
    assert len(set(meanings.values())) == len(meanings)  # "KPI" never leaks between departments
    assert meanings[("w-retail", "Stores")] == "footfall to bill conversion"


def test_cannot_pick_another_business_department(three):
    from departments import assistant
    with pytest.raises(KeyError):
        assistant.choose("w-retail", "user:u1", {"id": "u1"}, "admin", "Loans")
    with pytest.raises(KeyError):
        assistant.choose("w-retail", "user:u1", {"id": "u1"}, "admin", three[("w-bank", "Loans")])

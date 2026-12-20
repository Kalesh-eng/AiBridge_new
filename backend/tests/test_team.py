"""Users & roles: people join the owner's business, get an access level and departments, and can be turned off.

Run: AGENT_TEST_PG="host=localhost port=5432 user=postgres password=..." python -m pytest tests/test_team.py -q
"""
import pytest

from tests.test_agent_engine import client, db, env, fake_llm  # noqa: F401

OWNER = "user-1"  # the test stand-in signed-in user (kalesh@example.com)


class Who:
    def __init__(self, uid, email):
        self.id, self.email = uid, email


@pytest.fixture(scope="module")
def team(client, env):
    from departments import store as dstore
    from privacy import policy
    from team import store as tstore, accounts as taccounts
    dstore._ready = policy._ready = tstore._ready = taccounts._ready = False  # each test module gets a fresh database
    db(env, """
    CREATE TABLE IF NOT EXISTS public.users (id varchar PRIMARY KEY, email varchar UNIQUE, full_name varchar,
        password varchar, created_at timestamptz DEFAULT now());
    CREATE TABLE IF NOT EXISTS public.workspaces (id varchar PRIMARY KEY, owner_id varchar, name varchar,
        plan varchar, hil_mode varchar, created_at timestamptz DEFAULT now());
    INSERT INTO public.users (id, email, full_name, password) VALUES ('user-1','kalesh@example.com','Kalesh','x'),
        ('other-1','boss@otherco.test','Other owner','x');
    INSERT INTO public.workspaces (id, owner_id, name) VALUES ('ws-bank','user-1','Demo Bank'),
        ('ws-other','other-1','Other Co');
    """)
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from auth import get_current_user
    from team.api import router
    from departments.api import router as dept_router

    current = {"user": Who(OWNER, "kalesh@example.com")}
    app = FastAPI()
    app.include_router(router)
    app.include_router(dept_router)
    app.dependency_overrides[get_current_user] = lambda: current["user"]
    with TestClient(app) as c:
        c.as_user = lambda uid, email: current.__setitem__("user", Who(uid, email))
        c.as_owner = lambda: current.__setitem__("user", Who(OWNER, "kalesh@example.com"))
        yield c


def _dept(env, name):
    from departments import store as dstore
    return str(dstore.save_department("ws-bank", name, name)["id"])


def test_owner_sees_themself_and_can_add_a_person(team, env):
    from departments import store as dstore
    loans = _dept(env, "Loans")
    r = team.get("/team/members").json()
    assert [m["email"] for m in r["members"]] == ["kalesh@example.com"]
    assert r["members"][0]["is_owner"] and r["members"][0]["role"] == "admin"

    added = team.post("/team/users", json={"email": "Ravi@DemoBank.test", "full_name": "Ravi", "role": "analyst",
                                           "department_ids": [loans]})
    assert added.status_code == 200, added.text
    a = added.json()
    assert a["email"] == "ravi@demobank.test" and len(a["temp_password"]) == 12
    stored = db(env, "SELECT password FROM public.users WHERE id=%s", a["id"])[0][0]
    assert stored != a["temp_password"]  # only the hash is kept

    from knowledge.store import workspace_of
    assert workspace_of(Who(a["id"], a["email"])) == "ws-bank"  # works in the owner's business, not one of their own
    assert dstore.departments_of("ws-bank", ["ravi@demobank.test"]) == [loans]
    m = {x["email"]: x for x in team.get("/team/members").json()["members"]}["ravi@demobank.test"]
    assert m["role"] == "analyst" and [d["name"] for d in m["departments"]] == ["Loans"]

    assert team.post("/team/users", json={"email": "ravi@demobank.test", "role": "analyst"}).status_code == 409
    assert team.post("/team/users", json={"email": "boss@otherco.test", "role": "analyst"}).status_code == 409


def test_only_admins_manage_people(team, env):
    ravi = db(env, "SELECT id FROM public.users WHERE email='ravi@demobank.test'")[0][0]
    team.as_user(ravi, "ravi@demobank.test")
    try:
        assert team.get("/team/members").status_code == 403
        assert team.post("/team/users", json={"email": "x@y.test"}).status_code == 403
        me = team.get("/team/me").json()
        assert me == {"role": "analyst", "is_owner": False, "is_member": True, "workspace_id": "ws-bank"}
    finally:
        team.as_owner()


def test_change_access_and_departments(team, env):
    fd = _dept(env, "Fixed Deposits")
    ravi = db(env, "SELECT id FROM public.users WHERE email='ravi@demobank.test'")[0][0]
    r = team.patch(f"/team/members/{ravi}", json={"role": "management", "department_ids": [fd]})
    assert r.status_code == 200, r.text
    m = {x["email"]: x for x in team.get("/team/members").json()["members"]}["ravi@demobank.test"]
    assert m["role"] == "management" and [d["name"] for d in m["departments"]] == ["Fixed Deposits"]
    assert team.patch(f"/team/members/{ravi}", json={"role": "superuser"}).status_code == 400
    assert team.patch(f"/team/members/{ravi}", json={"department_ids": ["nope"]}).status_code == 400


def test_owner_and_last_admin_are_protected(team, env):
    assert team.patch(f"/team/members/{OWNER}", json={"role": "analyst"}).status_code == 400
    assert team.delete(f"/team/members/{OWNER}").status_code == 400
    assert team.patch(f"/team/members/{OWNER}", json={"status": "disabled"}).status_code == 400
    assert team.post(f"/team/members/{OWNER}/reset-password").status_code == 400
    assert team.patch("/team/members/other-1", json={"role": "analyst"}).status_code == 404  # not in this business


def test_turn_off_blocks_sign_in_and_reset_gives_new_password(team, env):
    from team import store
    ravi = db(env, "SELECT id FROM public.users WHERE email='ravi@demobank.test'")[0][0]
    before = db(env, "SELECT password FROM public.users WHERE id=%s", ravi)[0][0]
    pw = team.post(f"/team/members/{ravi}/reset-password").json()["temp_password"]
    assert len(pw) == 12 and db(env, "SELECT password FROM public.users WHERE id=%s", ravi)[0][0] != before

    assert team.patch(f"/team/members/{ravi}", json={"status": "disabled"}).status_code == 200
    assert "turned off" in store.login_block_reason(ravi)
    from knowledge.store import workspace_of
    assert workspace_of(Who(ravi, "ravi@demobank.test")) == f"user:{ravi}"  # no business data while off
    assert team.patch(f"/team/members/{ravi}", json={"status": "active"}).status_code == 200
    assert store.login_block_reason(ravi) is None
    assert store.login_block_reason(OWNER) is None


def test_invited_email_joins_the_business_on_sign_up(team, env):
    from team import store
    loans = db(env, "SELECT id FROM public.dept_departments WHERE name='Loans'")[0][0]
    inv = team.post("/team/invite", json={"email": "Asha@DemoBank.test", "role": "compliance",
                                          "department_ids": [loans]})
    assert inv.status_code == 200, inv.text
    assert [i["email"] for i in team.get("/team/members").json()["invites"]] == ["asha@demobank.test"]
    assert team.post("/team/invite", json={"email": "kalesh@example.com"}).status_code == 409  # has a login

    # what auth.signup does for an invited email: no business of their own, joins this one
    found = store.pending_invite("asha@demobank.test")
    db(env, "INSERT INTO public.users (id, email, full_name, password) VALUES ('asha-1','asha@demobank.test','Asha','x')")
    assert store.accept_invite(found, "asha-1") == "ws-bank"
    m = {x["email"]: x for x in team.get("/team/members").json()["members"]}["asha@demobank.test"]
    assert m["role"] == "compliance" and [d["name"] for d in m["departments"]] == ["Loans"]
    assert team.get("/team/members").json()["invites"] == []
    assert store.pending_invite("asha@demobank.test") is None

    again = team.post("/team/invite", json={"email": "later@demobank.test", "role": "analyst"}).json()
    assert team.delete(f"/team/invites/{again['id']}").status_code == 200
    assert team.delete(f"/team/invites/{again['id']}").status_code == 404


def test_remove_person_takes_away_access(team, env):
    from departments import store as dstore
    from knowledge.store import workspace_of
    assert team.delete("/team/members/asha-1").status_code == 200
    assert workspace_of(Who("asha-1", "asha@demobank.test")) == "user:asha-1"
    assert dstore.departments_of("ws-bank", ["asha@demobank.test"]) == []
    assert "asha@demobank.test" not in [m["email"] for m in team.get("/team/members").json()["members"]]


def test_demo_users_for_the_sample_bank(team, env):
    r = team.post("/team/demo-users")
    assert r.status_code == 200, r.text
    out = r.json()
    assert len(out["password"]) == 12
    by = {u["email"]: u for u in out["users"]}
    assert by["loans@demobank.test"]["role"] == "analyst" and by["manager@demobank.test"]["role"] == "management"
    assert any("Credit Cards" in n for n in out["notes"])  # that department isn't set up in this test business
    members = {m["email"]: m for m in team.get("/team/members").json()["members"]}
    assert [d["name"] for d in members["loans@demobank.test"]["departments"]] == ["Loans"]
    assert members["compliance@demobank.test"]["role"] == "compliance"
    assert members["developer@demobank.test"]["role"] == "developer"
    # running it again only refreshes the password; nobody is duplicated
    again = team.post("/team/demo-users").json()
    assert again["password"] != out["password"]
    assert len(team.get("/team/members").json()["members"]) == len(members)


def test_change_own_password(team, env):
    from team import store
    from passlib.context import CryptContext
    ctx = CryptContext(schemes=["bcrypt"], deprecated="auto")
    db(env, "UPDATE public.users SET password=%s WHERE id='user-1'", ctx.hash("old-password-69"))
    assert team.post("/team/password", json={"current_password": "wrong", "new_password": "new-password-1"}
                     ).status_code == 400
    assert team.post("/team/password", json={"current_password": "old-password-69", "new_password": "short"}
                     ).status_code == 400
    assert team.post("/team/password", json={"current_password": "old-password-69",
                                             "new_password": "new-password-1"}).status_code == 200
    assert ctx.verify("new-password-1", db(env, "SELECT password FROM public.users WHERE id='user-1'")[0][0])
    assert store.temp_password() != store.temp_password()


def test_developer_gets_the_building_pages_not_people(team, env):
    """A developer works on ETL / Exchange / Migration in the owner's business but can't manage people."""
    from team import store
    dev = team.post("/team/users", json={"email": "dev2@demobank.test", "full_name": "Dev", "role": "developer"}).json()
    assert dev["role"] == "developer"
    import auth
    assert hasattr(auth, "get_current_user")
    from privacy import policy
    assert policy.role_of({"id": dev["id"]}) == "developer" and "developer" in store.BUILDER_ROLES
    team.as_user(dev["id"], "dev2@demobank.test")
    try:
        assert team.get("/team/members").status_code == 403
        assert team.get("/team/me").json()["role"] == "developer"
    finally:
        team.as_owner()
    from departments import store as dstore
    dstore.set_whole_business_roles("ws-bank", ["admin", "developer"])  # accepted as a real access level


def test_access_end_date_for_prospects(team, env):
    """A prospect's access stops after its last day: no sign-in, no business data."""
    from datetime import date, timedelta
    from team import store
    from knowledge.store import workspace_of
    soon = (date.today() + timedelta(days=7)).isoformat()
    p = team.post("/team/users", json={"email": "prospect@bigbank.test", "role": "analyst", "access_until": soon}).json()
    assert p["access_until"] == soon
    m = {x["email"]: x for x in team.get("/team/members").json()["members"]}["prospect@bigbank.test"]
    assert m["access_until"] == soon and m["access_ended"] is False
    assert store.login_block_reason(p["id"]) is None and workspace_of(Who(p["id"], "x")) == "ws-bank"

    db(env, "UPDATE public.workspace_members SET access_until = CURRENT_DATE - 1 WHERE user_id=%s", p["id"])
    assert "ended" in store.login_block_reason(p["id"])
    assert workspace_of(Who(p["id"], "x")) == f"user:{p['id']}"
    assert {x["email"]: x for x in team.get("/team/members").json()["members"]}["prospect@bigbank.test"]["access_ended"]

    assert team.patch(f"/team/members/{p['id']}", json={"access_until": ""}).status_code == 200  # no end date
    assert store.login_block_reason(p["id"]) is None
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    assert team.patch(f"/team/members/{p['id']}", json={"access_until": yesterday}).status_code == 400
    assert team.patch(f"/team/members/{OWNER}", json={"access_until": soon}).status_code == 400

    inv = team.post("/team/invite", json={"email": "trial@bigbank.test", "role": "analyst", "access_until": soon}).json()
    found = store.pending_invite("trial@bigbank.test")
    db(env, "INSERT INTO public.users (id, email, full_name, password) VALUES ('trial-1','trial@bigbank.test','T','x')")
    store.accept_invite(found, "trial-1")
    assert {x["email"]: x for x in team.get("/team/members").json()["members"]}["trial@bigbank.test"]["access_until"] == soon
    assert inv["access_until"] == soon


def test_ai_team_area_is_only_for_the_install_team(team, env, client):
    """Mission Control / Approvals are shared by the whole install: only its own admins and developers get in,
    and each business only sees its own AI tasks."""
    from team import store
    from agent_engine.api import router as engine_router
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    assert store.install_workspace() == "ws-bank"  # the first business = the install's owner
    assert store.is_install_team(OWNER)
    dev = db(env, "SELECT id FROM public.users WHERE email='developer@demobank.test'")[0][0]
    analyst = db(env, "SELECT id FROM public.users WHERE email='loans@demobank.test'")[0][0]
    assert store.is_install_team(dev) and not store.is_install_team(analyst)
    assert not store.is_install_team("other-1")  # owner of another business on the same machine

    current = {"user": Who(OWNER, "kalesh@example.com")}
    app = FastAPI()
    app.include_router(engine_router)
    from agent_engine import api as engine_api
    app.dependency_overrides[engine_api.get_current_user] = lambda: current["user"]  # the engine's own sign-in
    with TestClient(app) as c:
        assert c.get("/agents/engine/approvals").status_code == 200
        current["user"] = Who(analyst, "loans@demobank.test")
        assert c.get("/agents/engine/tasks").status_code == 403
        assert c.get("/agents/engine/approvals").status_code == 403
        assert c.post("/agents/engine/tasks", json={"agent": "monitor", "instruction": "hello"}).status_code == 403
        current["user"] = Who("other-1", "boss@otherco.test")
        assert c.get("/agents/engine/roster").status_code == 403

    # tasks carry their business; one business never lists another's
    from agent_engine.store import store as estore
    estore.create_task("monitor", "x", {}, "bank work", org_id="ws-bank")
    estore.create_task("monitor", "x", {}, "other company work", org_id="ws-other")
    estore.create_task("monitor", "x", {}, "system check")
    titles = {t["title"] for t in estore.list_tasks(None, "monitor", None, 100, "ws-bank")}
    assert {"bank work", "system check"} <= titles and "other company work" not in titles


def test_sign_in_key_is_never_a_public_default(tmp_path, monkeypatch):
    import importlib.util
    import pathlib
    spec = importlib.util.spec_from_file_location("real_auth", pathlib.Path(__file__).parents[1] / "auth.py")
    src = spec.loader.get_source("real_auth")
    assert '"aibridge-secret-key")' not in src and "_PUBLIC_KEYS" in src



def test_all_accounts_page(team, env):
    """Install admins see every account in every business, add people or client businesses, turn off, remove."""
    from team import accounts, store
    from knowledge.store import workspace_of
    analyst = db(env, "SELECT id FROM public.users WHERE email='loans@demobank.test'")[0][0]
    dev = db(env, "SELECT id FROM public.users WHERE email='developer@demobank.test'")[0][0]
    assert accounts.is_install_admin(OWNER) and not accounts.is_install_admin(dev)
    assert not accounts.is_install_admin("other-1")  # owner of another business is not an install admin
    team.as_user(analyst, "loans@demobank.test")
    try:
        assert team.get("/team/accounts").status_code == 403
        assert team.post("/team/accounts", json={"email": "x@y.test"}).status_code == 403
    finally:
        team.as_owner()

    accounts.record_login(analyst); accounts.record_login(analyst)
    r = team.get("/team/accounts").json()
    by = {a["email"]: a for a in r["accounts"]}
    assert by["kalesh@example.com"]["is_install_owner"] and by["kalesh@example.com"]["your_business"]
    assert by["boss@otherco.test"]["business"] == "Other Co" and not by["boss@otherco.test"]["your_business"]
    assert by["boss@otherco.test"]["is_business_owner"]
    assert by["loans@demobank.test"]["logins"] == 2 and by["loans@demobank.test"]["last_login"]
    assert {b["name"] for b in r["businesses"]} >= {"Demo Bank", "Other Co"}

    # a new client business: separate data, its own admin, not in the AI team
    c = team.post("/team/accounts", json={"mode": "client", "email": "cio@citybank.test", "full_name": "CIO",
                                          "business_name": "City Bank pilot"}).json()
    assert len(c["temp_password"]) == 12 and c["business"] == "City Bank pilot"
    ws = workspace_of(Who(c["id"], c["email"]))
    assert ws == c["business_id"] and ws != "ws-bank"
    assert store.owned_workspace(c["id"]) == ws and not store.is_install_team(c["id"])
    assert team.post("/team/accounts", json={"mode": "client", "email": "cio@citybank.test"}).status_code == 409
    m = team.post("/team/accounts", json={"mode": "mine", "email": "new@demobank.test", "role": "analyst"}).json()
    assert workspace_of(Who(m["id"], m["email"])) == "ws-bank"

    # turn off / on, remove / restore: also works for owners of other businesses
    assert team.post(f"/team/accounts/{c['id']}/off").status_code == 200
    assert "turned off" in store.login_block_reason(c["id"])
    assert {a["email"]: a for a in team.get("/team/accounts").json()["accounts"]}["cio@citybank.test"]["status"] == "off"
    assert team.post(f"/team/accounts/{c['id']}/on").status_code == 200
    assert store.login_block_reason(c["id"]) is None
    assert team.post(f"/team/accounts/{c['id']}/remove").status_code == 200
    assert "removed" in store.login_block_reason(c["id"])
    listed = {a["email"]: a for a in team.get("/team/accounts").json()["accounts"]}
    assert listed["cio@citybank.test"]["status"] == "removed"
    assert team.post(f"/team/accounts/{c['id']}/restore").status_code == 200
    assert store.login_block_reason(c["id"]) is None
    pw = team.post(f"/team/accounts/{c['id']}/reset-password").json()["temp_password"]
    assert len(pw) == 12

    # protections
    assert team.post(f"/team/accounts/{OWNER}/off").status_code == 400  # yourself / the install owner
    assert team.post(f"/team/accounts/{OWNER}/remove").status_code == 400
    assert team.post("/team/accounts/nobody/off").status_code == 404
    assert team.post(f"/team/accounts/{c['id']}/explode").status_code == 404


def test_how_people_joined_and_moving_a_self_sign_up_in(team, env):
    """The All accounts page says how everyone got in; someone who signed up on their own can be moved in."""
    from team import store
    from knowledge.store import workspace_of
    from departments import store as dstore
    # two people who used Sign up without an invite: each got their own empty business
    db(env, "INSERT INTO public.users (id, email, full_name, password) VALUES ('solo-1','solo1@gmail.test','Solo One','x'),"
            "('solo-2','solo2@gmail.test','Solo Two','x')")
    db(env, "INSERT INTO public.workspaces (id, owner_id, name) VALUES ('ws-solo1','solo-1','Solo One''s Workspace'),"
            "('ws-solo2','solo-2','Solo Two''s Workspace')")
    dstore.save_department("ws-solo2", "Their own dept", "x")  # solo-2 already built something

    r = team.get("/team/accounts").json()
    how = {a["email"]: a["joined"] for a in r["accounts"]}
    assert how["kalesh@example.com"] == "first"
    assert how["solo1@gmail.test"] == "self" and how["boss@otherco.test"] == "self"
    assert how["asha@demobank.test"] == "invited" or "asha@demobank.test" not in how
    assert how["trial@bigbank.test"] == "invited"
    assert how["loans@demobank.test"] == "demo"
    assert how["new@demobank.test"] == "added"
    assert how["cio@citybank.test"] == "client"
    assert {a["email"]: a for a in r["accounts"]}["trial@bigbank.test"]["joined_by"] == "kalesh@example.com"
    assert "joined_labels" in r and isinstance(r["invites"], list)

    loans = db(env, "SELECT id FROM public.dept_departments WHERE name='Loans' AND workspace_id='ws-bank'")[0][0]
    ok = team.post("/team/accounts/solo-1/move-to-my-business", json={"role": "analyst", "department_ids": [loans]})
    assert ok.status_code == 200, ok.text
    assert workspace_of(Who("solo-1", "solo1@gmail.test")) == "ws-bank"
    assert dstore.departments_of("ws-bank", ["solo1@gmail.test"]) == [loans]
    assert db(env, "SELECT owner_id FROM public.workspaces WHERE id='ws-solo1'")[0][0] == "retired:solo-1"  # kept
    after = team.get("/team/accounts").json()
    assert {a["email"]: a["joined"] for a in after["accounts"]}["solo1@gmail.test"] == "moved"
    assert "Solo One's Workspace" not in {b["name"] for b in after["businesses"]}
    assert "solo1@gmail.test" in [m["email"] for m in team.get("/team/members").json()["members"]]

    refused = team.post("/team/accounts/solo-2/move-to-my-business", json={"role": "analyst"})
    assert refused.status_code == 400 and "departments" in refused.json()["detail"]
    assert team.post(f"/team/accounts/{OWNER}/move-to-my-business", json={}).status_code == 400
    assert team.post("/team/accounts/solo-1/move-to-my-business", json={}).status_code == 400  # already moved

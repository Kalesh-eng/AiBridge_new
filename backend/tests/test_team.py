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
    from team import store as tstore
    dstore._ready = policy._ready = tstore._ready = False  # each test module gets a fresh database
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

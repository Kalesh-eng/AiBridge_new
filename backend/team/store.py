"""People in a business: members of the owner's workspace, their access level and departments.

- A business = a workspace (owned by the person who signed up). Members belong to exactly one business.
- Access level (admin / management / compliance / analyst) lives in privacy_roles; departments in dept_members
  (by email). This module ties them together for the Team page.
- Admin adds a person: a new login with a one-time temporary password (shown once, never stored in the clear).
- Invites: an email invited to the business joins it when they sign up (instead of getting a new business).
- Deactivated members can't sign in; removed members lose all access to the business.
"""
from __future__ import annotations

import json
import secrets
import string
import threading
import uuid
from datetime import date
from typing import Any, Dict, List, Optional

DDL = """
CREATE TABLE IF NOT EXISTS public.workspace_members (
    user_id varchar PRIMARY KEY, workspace_id varchar NOT NULL, status varchar NOT NULL DEFAULT 'active',
    added_by varchar, created_at timestamptz DEFAULT now(), updated_at timestamptz DEFAULT now());
CREATE INDEX IF NOT EXISTS workspace_members_ws ON public.workspace_members (workspace_id);
CREATE TABLE IF NOT EXISTS public.team_invites (
    id varchar PRIMARY KEY, workspace_id varchar NOT NULL, email varchar NOT NULL, role varchar NOT NULL,
    department_ids jsonb NOT NULL DEFAULT '[]', invited_by varchar, created_at timestamptz DEFAULT now(),
    accepted_at timestamptz, accepted_user_id varchar);
CREATE INDEX IF NOT EXISTS team_invites_email ON public.team_invites (lower(email));
ALTER TABLE public.workspace_members ADD COLUMN IF NOT EXISTS access_until date;
ALTER TABLE public.team_invites ADD COLUMN IF NOT EXISTS access_until date;
"""

ROLES = ("admin", "developer", "management", "compliance", "analyst")
BUILDER_ROLES = ("admin", "developer")  # may use the ETL / Exchange / Migration pages
_ready = False
_lock = threading.Lock()


class TeamError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _store():
    from agent_engine.store import store
    return store


def ensure_tables() -> None:
    global _ready
    if _ready:
        return
    with _lock:
        if not _ready:
            with _store().app_cursor() as cur:
                cur.execute(DDL)
            _ready = True


def _hash(password: str) -> str:
    try:
        from auth import hash_password
        return hash_password(password)
    except Exception:
        from passlib.context import CryptContext
        return CryptContext(schemes=["bcrypt"], deprecated="auto", bcrypt__rounds=12).hash(password)


def temp_password() -> str:
    """Readable one-time password: 12 characters, no look-alikes (0/O, 1/l/I)."""
    alphabet = "".join(c for c in string.ascii_letters + string.digits if c not in "0O1lI")
    return "".join(secrets.choice(alphabet) for _ in range(12))


def _one(sql: str, args: tuple) -> Optional[Dict[str, Any]]:
    with _store().app_cursor() as cur:
        cur.execute(sql, args)
        r = cur.fetchone()
    return dict(r) if r else None


def _all(sql: str, args: tuple) -> List[Dict[str, Any]]:
    with _store().app_cursor() as cur:
        cur.execute(sql, args)
        return [dict(r) for r in cur.fetchall()]


# ------------------------------------------------------------------ which business
def owned_workspace(user_id: str) -> Optional[str]:
    r = _one("SELECT id FROM public.workspaces WHERE owner_id=%s ORDER BY created_at LIMIT 1", (str(user_id),))
    return str(r["id"]) if r else None


def membership(user_id: str) -> Optional[Dict[str, Any]]:
    ensure_tables()
    return _one("SELECT user_id, workspace_id, status, access_until FROM public.workspace_members WHERE user_id=%s",
                (str(user_id),))


def _ended(m: Optional[Dict[str, Any]]) -> bool:
    """Time-limited access (e.g. a prospect's trial) whose last day has passed."""
    return bool(m and m.get("access_until") and m["access_until"] < date.today())


def _until(value: Optional[str]) -> Optional[date]:
    """'YYYY-MM-DD' -> date (last day of access). Empty/None -> no end date."""
    if not value:
        return None
    try:
        d = date.fromisoformat(str(value)[:10])
    except ValueError:
        raise TeamError("Access end date must look like 2027-01-31.")
    if d < date.today():
        raise TeamError("The access end date is in the past.")
    return d


def member_workspace(user_id: str) -> Optional[str]:
    """The business a member works in (only while active)."""
    m = membership(user_id)
    return m["workspace_id"] if m and m["status"] == "active" and not _ended(m) else None


def install_workspace() -> Optional[str]:
    """The business that owns this AIBridge install: the first one created (you). None on a brand-new install."""
    try:
        r = _one("SELECT id FROM public.workspaces ORDER BY created_at, id LIMIT 1", ())
    except Exception as exc:
        if "does not exist" in str(exc):  # no accounts table yet: nothing to protect
            return None
        raise
    return str(r["id"]) if r else None


def is_install_team(user_id: str) -> bool:
    """Admins and developers of the business that owns the install. Only they see the AI team area
    (Mission Control, Virtual Office, Approvals, agent chat): it is shared by everything on this machine."""
    home = install_workspace()
    if home is None:
        return True
    if owned_workspace(user_id) == home:
        return True
    return member_workspace(user_id) == home and _role(user_id) in BUILDER_ROLES


def login_block_reason(user_id: str) -> Optional[str]:
    """Why this person can't sign in (account turned off/removed, member turned off, access ended), or None."""
    from team import accounts
    blocked = accounts.block_reason(user_id)
    if blocked:
        return blocked
    if owned_workspace(user_id):
        return None
    m = membership(user_id)
    if m and m["status"] != "active":
        return "Your access has been turned off. Ask your AIBridge admin."
    if _ended(m):
        return (f"Your access ended on {m['access_until'].strftime('%d %b %Y')}. "
                "Ask your AIBridge admin if you need more time.")
    return None


# ------------------------------------------------------------------ people
def _role(user_id: str) -> str:
    from privacy import policy
    return policy.role_of({"id": str(user_id)})


def _set_role(user_id: str, role: str) -> None:
    if role not in ROLES:
        raise TeamError(f"Access level must be one of: {', '.join(ROLES)}.")
    from privacy import policy
    policy.set_role(str(user_id), role)


def _departments_by_key(workspace_id: str) -> Dict[str, List[Dict[str, str]]]:
    from departments import store as dstore
    out: Dict[str, List[Dict[str, str]]] = {}
    for m in dstore.members(workspace_id):
        out.setdefault(m["user_key"], []).append({"id": str(m["department_id"]), "name": m["department"]})
    return out


def _set_departments(workspace_id: str, email: str, department_ids: Optional[List[str]]) -> None:
    if department_ids is None:
        return
    from departments import store as dstore
    valid = {str(d["id"]) for d in dstore.list_departments(workspace_id, include_drafts=True)}
    wanted = {str(d) for d in department_ids}
    unknown = wanted - valid
    if unknown:
        raise TeamError("Some of those departments don't exist in this business.")
    current = {str(d) for d in dstore.departments_of(workspace_id, [email])}
    for d in wanted - current:
        dstore.set_member(workspace_id, email, d, True)
    for d in current - wanted:
        dstore.set_member(workspace_id, email, d, False)


def people(workspace_id: str) -> Dict[str, Any]:
    ensure_tables()
    depts = _departments_by_key(workspace_id)
    owner = _one("SELECT u.id, u.email, u.full_name, w.created_at FROM public.workspaces w "
                 "JOIN public.users u ON u.id = w.owner_id WHERE w.id=%s", (workspace_id,))
    rows = _all("SELECT u.id, u.email, u.full_name, m.status, m.created_at, m.added_by, m.access_until "
                "FROM public.workspace_members m "
                "JOIN public.users u ON u.id = m.user_id WHERE m.workspace_id=%s ORDER BY lower(u.email)", (workspace_id,))
    out = []
    for r in ([{**owner, "status": "active", "is_owner": True}] if owner else []) + rows:
        email = (r["email"] or "").lower()
        out.append({"id": str(r["id"]), "email": r["email"], "full_name": r["full_name"],
                    "role": _role(r["id"]), "status": r.get("status") or "active", "is_owner": bool(r.get("is_owner")),
                    "departments": depts.get(email, []),
                    "access_until": r["access_until"].isoformat() if r.get("access_until") else None,
                    "access_ended": _ended(r),
                    "added": r["created_at"].isoformat() if hasattr(r.get("created_at"), "isoformat") else None})
    invites = _all("SELECT id, email, role, department_ids, created_at, access_until FROM public.team_invites "
                   "WHERE workspace_id=%s AND accepted_at IS NULL ORDER BY created_at DESC", (workspace_id,))
    for i in invites:
        i["created_at"] = i["created_at"].isoformat() if i.get("created_at") else None
        i["access_until"] = i["access_until"].isoformat() if i.get("access_until") else None
    return {"members": out, "invites": invites}


def _in_business(workspace_id: str, user_id: str) -> Dict[str, Any]:
    if owned_workspace(user_id) == workspace_id:
        u = _one("SELECT id, email FROM public.users WHERE id=%s", (str(user_id),))
        return {**u, "is_owner": True}
    m = _one("SELECT u.id, u.email FROM public.workspace_members m JOIN public.users u ON u.id = m.user_id "
             "WHERE m.user_id=%s AND m.workspace_id=%s", (str(user_id), workspace_id))
    if not m:
        raise TeamError("That person isn't in your business.", 404)
    return {**m, "is_owner": False}


def _admins(workspace_id: str) -> int:
    return sum(1 for p in people(workspace_id)["members"] if p["role"] == "admin" and p["status"] == "active")


def add_person(workspace_id: str, email: str, full_name: str, role: str, department_ids: Optional[List[str]],
               by: str, access_until: Optional[str] = None) -> Dict[str, Any]:
    """New login in this business with a one-time temporary password (returned once)."""
    ensure_tables()
    email = (email or "").strip().lower()
    if "@" not in email or "." not in email.split("@")[-1]:
        raise TeamError("Enter a valid email address.")
    full_name = (full_name or "").strip() or email.split("@")[0]
    if role not in ROLES:
        raise TeamError(f"Access level must be one of: {', '.join(ROLES)}.")
    until = _until(access_until)
    existing = _one("SELECT id FROM public.users WHERE lower(email)=%s", (email,))
    password = None
    if existing:
        uid = str(existing["id"])
        if owned_workspace(uid):
            raise TeamError("This email already has its own AIBridge business. Use a different email.", 409)
        m = membership(uid)
        if m and m["workspace_id"] != workspace_id:
            raise TeamError("This person already belongs to another business.", 409)
        if m:
            raise TeamError("This person is already in your business.", 409)
    else:
        uid, password = str(uuid.uuid4()), temp_password()
        with _store().app_cursor() as cur:
            cur.execute("INSERT INTO public.users (id, email, full_name, password, created_at) "
                        "VALUES (%s,%s,%s,%s,now())", (uid, email, full_name, _hash(password)))
    with _store().app_cursor() as cur:
        cur.execute("INSERT INTO public.workspace_members (user_id, workspace_id, added_by, access_until) "
                    "VALUES (%s,%s,%s,%s)", (uid, workspace_id, by, until))
    _set_role(uid, role)
    _set_departments(workspace_id, email, department_ids)
    return {"id": uid, "email": email, "full_name": full_name, "role": role, "temp_password": password,
            "access_until": until.isoformat() if until else None}


def update_person(workspace_id: str, user_id: str, role: Optional[str] = None,
                  department_ids: Optional[List[str]] = None, status: Optional[str] = None,
                  full_name: Optional[str] = None, access_until: Optional[str] = None) -> Dict[str, Any]:
    """access_until: None = unchanged, '' = no end date, 'YYYY-MM-DD' = last day of access."""
    p = _in_business(workspace_id, user_id)
    if access_until is not None:
        if p["is_owner"]:
            raise TeamError("The business owner's access never ends.")
        until = _until(access_until)
        with _store().app_cursor() as cur:
            cur.execute("UPDATE public.workspace_members SET access_until=%s, updated_at=now() WHERE user_id=%s",
                        (until, str(user_id)))
    if p["is_owner"] and ((role and role != "admin") or (status and status != "active")):
        raise TeamError("The business owner always stays an active admin.")
    if status and status not in ("active", "disabled"):
        raise TeamError("Status must be active or disabled.")
    if (role and role != "admin" or status == "disabled") and _role(user_id) == "admin" and _admins(workspace_id) <= 1:
        raise TeamError("You need at least one active admin.")
    if role:
        _set_role(user_id, role)
    if status and not p["is_owner"]:
        with _store().app_cursor() as cur:
            cur.execute("UPDATE public.workspace_members SET status=%s, updated_at=now() WHERE user_id=%s",
                        (status, str(user_id)))
    if full_name and full_name.strip():
        with _store().app_cursor() as cur:
            cur.execute("UPDATE public.users SET full_name=%s WHERE id=%s", (full_name.strip(), str(user_id)))
    _set_departments(workspace_id, p["email"].lower(), department_ids)
    return {"ok": True}


def reset_password(workspace_id: str, user_id: str) -> str:
    p = _in_business(workspace_id, user_id)
    if p["is_owner"]:
        raise TeamError("The owner changes their own password (Team → Change my password).")
    password = temp_password()
    with _store().app_cursor() as cur:
        cur.execute("UPDATE public.users SET password=%s WHERE id=%s", (_hash(password), str(user_id)))
    return password


def remove_person(workspace_id: str, user_id: str) -> None:
    p = _in_business(workspace_id, user_id)
    if p["is_owner"]:
        raise TeamError("The business owner can't be removed.")
    if _role(user_id) == "admin" and _admins(workspace_id) <= 1:
        raise TeamError("You need at least one active admin.")
    _set_departments(workspace_id, p["email"].lower(), [])
    with _store().app_cursor() as cur:
        cur.execute("DELETE FROM public.workspace_members WHERE user_id=%s AND workspace_id=%s",
                    (str(user_id), workspace_id))
    try:
        from privacy import policy
        policy.ensure_tables()
        with _store().cursor() as cur:
            cur.execute("DELETE FROM public.privacy_roles WHERE user_id=%s", (str(user_id),))
    except Exception:
        pass


def change_own_password(user_id: str, current: str, new: str) -> None:
    from passlib.context import CryptContext
    if len(new or "") < 8:
        raise TeamError("Use at least 8 characters.")
    u = _one("SELECT password FROM public.users WHERE id=%s", (str(user_id),))
    if not u:
        raise TeamError("Unknown user.", 404)
    try:
        from auth import verify_password
        ok = verify_password(current, u["password"])
    except Exception:
        ok = CryptContext(schemes=["bcrypt"], deprecated="auto").verify(current, u["password"])
    if not ok:
        raise TeamError("Your current password doesn't match.")
    with _store().app_cursor() as cur:
        cur.execute("UPDATE public.users SET password=%s WHERE id=%s", (_hash(new), str(user_id)))


# ------------------------------------------------------------------ invites
def invite(workspace_id: str, email: str, role: str, department_ids: Optional[List[str]], by: str,
           access_until: Optional[str] = None) -> Dict[str, Any]:
    ensure_tables()
    email = (email or "").strip().lower()
    if "@" not in email:
        raise TeamError("Enter a valid email address.")
    if role not in ROLES:
        raise TeamError(f"Access level must be one of: {', '.join(ROLES)}.")
    if _one("SELECT 1 AS x FROM public.users WHERE lower(email)=%s", (email,)):
        raise TeamError("That email already has an AIBridge login: use Add person instead.", 409)
    _set_departments_check(workspace_id, department_ids)
    until = _until(access_until)
    iid = str(uuid.uuid4())
    with _store().app_cursor() as cur:
        cur.execute("DELETE FROM public.team_invites WHERE workspace_id=%s AND lower(email)=%s AND accepted_at IS NULL",
                    (workspace_id, email))
        cur.execute("INSERT INTO public.team_invites (id, workspace_id, email, role, department_ids, invited_by, "
                    "access_until) VALUES (%s,%s,%s,%s,%s,%s,%s)",
                    (iid, workspace_id, email, role, json.dumps(department_ids or []), by, until))
    return {"id": iid, "email": email, "role": role, "access_until": until.isoformat() if until else None}


def _set_departments_check(workspace_id: str, department_ids: Optional[List[str]]) -> None:
    if not department_ids:
        return
    from departments import store as dstore
    valid = {str(d["id"]) for d in dstore.list_departments(workspace_id, include_drafts=True)}
    if set(map(str, department_ids)) - valid:
        raise TeamError("Some of those departments don't exist in this business.")


def cancel_invite(workspace_id: str, invite_id: str) -> bool:
    ensure_tables()
    with _store().app_cursor() as cur:
        cur.execute("DELETE FROM public.team_invites WHERE id=%s AND workspace_id=%s AND accepted_at IS NULL",
                    (invite_id, workspace_id))
        return cur.rowcount > 0


def pending_invite(email: str) -> Optional[Dict[str, Any]]:
    ensure_tables()
    return _one("SELECT * FROM public.team_invites WHERE lower(email)=%s AND accepted_at IS NULL "
                "ORDER BY created_at DESC LIMIT 1", ((email or "").strip().lower(),))


def accept_invite(inv: Dict[str, Any], user_id: str) -> str:
    """Sign-up of an invited email: they join the inviting business (no business of their own)."""
    with _store().app_cursor() as cur:
        cur.execute("INSERT INTO public.workspace_members (user_id, workspace_id, added_by, access_until) "
                    "VALUES (%s,%s,%s,%s) ON CONFLICT (user_id) DO NOTHING",
                    (str(user_id), inv["workspace_id"], inv.get("invited_by"), inv.get("access_until")))
        cur.execute("UPDATE public.team_invites SET accepted_at=now(), accepted_user_id=%s WHERE id=%s",
                    (str(user_id), inv["id"]))
    _set_role(user_id, inv["role"])
    ids = inv.get("department_ids") or []
    if isinstance(ids, str):
        ids = json.loads(ids)
    try:
        _set_departments(inv["workspace_id"], inv["email"].lower(), ids)
    except TeamError:
        pass  # a department removed since the invite: join without it
    return inv["workspace_id"]


# ------------------------------------------------------------------ demo users
DEMO = [  # (email, name, access level, department names)
    ("loans@demobank.test", "Ravi (Loans)", "analyst", ["Loans"]),
    ("deposits@demobank.test", "Meena (Fixed Deposits)", "analyst", ["Fixed Deposits"]),
    ("cards@demobank.test", "Arjun (Credit Cards)", "analyst", ["Credit Cards"]),
    ("manager@demobank.test", "Priya (Manager)", "management", []),
    ("developer@demobank.test", "Kiran (ETL Developer)", "developer", []),
    ("compliance@demobank.test", "Sanjay (Compliance)", "compliance", []),
]


def demo_users(workspace_id: str, by: str) -> Dict[str, Any]:
    """Demo people for the sample bank (incl. an ETL developer), all with one shared password (returned once). Run again to reset it."""
    from departments import store as dstore
    names = {d["name"]: str(d["id"]) for d in dstore.list_departments(workspace_id, include_drafts=True)}
    password = temp_password()
    created, notes = [], []
    for email, name, role, dept_names in DEMO:
        ids = [names[n] for n in dept_names if n in names]
        if len(ids) < len(dept_names):
            notes.append(f"{email}: department {', '.join(n for n in dept_names if n not in names)} not found "
                         "(load the Bank sample on the Departments tab, then run this again)")
        existing = _one("SELECT id FROM public.users WHERE lower(email)=%s", (email,))
        if existing and member_workspace(str(existing["id"])) == workspace_id:
            uid = str(existing["id"])
            update_person(workspace_id, uid, role=role, department_ids=ids, status="active")
        elif existing:
            notes.append(f"{email}: already used by another business, skipped")
            continue
        else:
            uid = add_person(workspace_id, email, name, role, ids, by)["id"]
        with _store().app_cursor() as cur:
            cur.execute("UPDATE public.users SET password=%s WHERE id=%s", (_hash(password), uid))
        created.append({"email": email, "name": name, "role": role, "departments": dept_names})
    return {"password": password, "users": created, "notes": notes}

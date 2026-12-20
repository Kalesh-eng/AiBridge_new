"""All accounts on this AIBridge install — for the admins of the business that owns the install.

The Team page manages one business. This page sees every sign-in on the machine: people in your business, owners
of other businesses (client companies, trial sandboxes) and their people. From here an install admin can:
  - add someone to their own business, or create a new client business with its own owner (isolated data);
  - turn an account off / on (blocks sign-in and any open session, for owners too);
  - remove an account (no access at all; nothing they made is deleted, so it can be restored);
  - give a new temporary password.
Sign-ins are counted in account_activity (last sign-in, how many).
"""
from __future__ import annotations

import uuid
from typing import Any, Dict, List, Optional

from team import store
from team.store import TeamError, _all, _hash, _one, _store, temp_password

DDL = """
CREATE TABLE IF NOT EXISTS public.account_blocks (
    user_id varchar PRIMARY KEY, state varchar NOT NULL, reason text, by_user varchar,
    at timestamptz DEFAULT now());
CREATE TABLE IF NOT EXISTS public.account_activity (
    user_id varchar PRIMARY KEY, last_login_at timestamptz, login_count int NOT NULL DEFAULT 0);
"""
_ready = False


def ensure_tables() -> None:
    global _ready
    if not _ready:
        store.ensure_tables()
        with _store().app_cursor() as cur:
            cur.execute(DDL)
        _ready = True


def is_install_admin(user_id: str) -> bool:
    """Owner or admin of the business that owns this install."""
    home = store.install_workspace()
    if home is None:
        return False
    if store.owned_workspace(user_id) == home:
        return True
    return store.member_workspace(user_id) == home and store._role(user_id) == "admin"


def _install_owner() -> Optional[str]:
    home = store.install_workspace()
    r = _one("SELECT owner_id FROM public.workspaces WHERE id=%s", (home,)) if home else None
    return str(r["owner_id"]) if r else None


# ------------------------------------------------------------------ used at every sign-in / request
def block_reason(user_id: str) -> Optional[str]:
    try:
        ensure_tables()
        r = _one("SELECT state FROM public.account_blocks WHERE user_id=%s", (str(user_id),))
    except Exception:
        return None
    if not r:
        return None
    if r["state"] == "removed":
        return "This account has been removed. Ask your AIBridge admin."
    return "Your access has been turned off. Ask your AIBridge admin."


def record_login(user_id: str) -> None:
    try:
        ensure_tables()
        with _store().app_cursor() as cur:
            cur.execute("INSERT INTO public.account_activity (user_id, last_login_at, login_count) VALUES (%s, now(), 1) "
                        "ON CONFLICT (user_id) DO UPDATE SET last_login_at=now(), "
                        "login_count=public.account_activity.login_count+1", (str(user_id),))
    except Exception:
        pass  # never stop a sign-in over bookkeeping


# ------------------------------------------------------------------ the list
def _iso(v):
    return v.isoformat() if hasattr(v, "isoformat") else v


def list_accounts() -> Dict[str, Any]:
    ensure_tables()
    home = store.install_workspace()
    rows = _all("""
        SELECT u.id, u.email, u.full_name, u.created_at,
               ow.id AS own_ws, ow.name AS own_ws_name,
               m.workspace_id AS member_ws, mw.name AS member_ws_name, m.status AS member_status, m.access_until,
               b.state AS block, a.last_login_at, COALESCE(a.login_count, 0) AS login_count
          FROM public.users u
          LEFT JOIN LATERAL (SELECT id, name FROM public.workspaces w WHERE w.owner_id = u.id
                             ORDER BY created_at LIMIT 1) ow ON true
          LEFT JOIN public.workspace_members m ON m.user_id = u.id
          LEFT JOIN public.workspaces mw ON mw.id = m.workspace_id
          LEFT JOIN public.account_blocks b ON b.user_id = u.id
          LEFT JOIN public.account_activity a ON a.user_id = u.id
         ORDER BY u.created_at DESC NULLS LAST, lower(u.email)""", ())
    owner = _install_owner()
    out = []
    for r in rows:
        ws = r["own_ws"] or r["member_ws"]
        if r["block"] == "removed":
            status = "removed"
        elif r["block"] == "off" or (r["member_ws"] and not r["own_ws"] and r["member_status"] != "active"):
            status = "off"
        elif not r["own_ws"] and store._ended({"access_until": r["access_until"]}):
            status = "ended"
        elif not ws:
            status = "no_business"
        else:
            status = "active"
        out.append({
            "id": str(r["id"]), "email": r["email"], "full_name": r["full_name"],
            "business_id": ws, "business": r["own_ws_name"] or r["member_ws_name"],
            "is_business_owner": bool(r["own_ws"]), "your_business": bool(ws and ws == home),
            "is_install_owner": str(r["id"]) == owner,
            "role": store._role(r["id"]), "status": status,
            "access_until": _iso(r["access_until"]) if not r["own_ws"] else None,
            "signed_up": _iso(r["created_at"]), "last_login": _iso(r["last_login_at"]),
            "logins": r["login_count"],
        })
    businesses = _all("SELECT w.id, w.name, u.email AS owner_email, w.created_at FROM public.workspaces w "
                      "LEFT JOIN public.users u ON u.id = w.owner_id ORDER BY w.created_at", ())
    for b in businesses:
        b["created_at"] = _iso(b["created_at"])
        b["people"] = sum(1 for a in out if a["business_id"] == b["id"] and a["status"] != "removed")
        b["yours"] = b["id"] == home
    return {"accounts": out, "businesses": businesses, "home": home}


# ------------------------------------------------------------------ changes
def _target(user_id: str, by: str) -> Dict[str, Any]:
    u = _one("SELECT id, email FROM public.users WHERE id=%s", (str(user_id),))
    if not u:
        raise TeamError("No such account.", 404)
    if str(user_id) == str(by):
        raise TeamError("You can't change your own account here.")
    if str(user_id) == _install_owner():
        raise TeamError("The owner of this AIBridge can't be turned off or removed.")
    return u


def _block(user_id: str, state: str, by: str, reason: str = "") -> None:
    with _store().app_cursor() as cur:
        cur.execute("INSERT INTO public.account_blocks (user_id, state, reason, by_user) VALUES (%s,%s,%s,%s) "
                    "ON CONFLICT (user_id) DO UPDATE SET state=EXCLUDED.state, reason=EXCLUDED.reason, "
                    "by_user=EXCLUDED.by_user, at=now()", (str(user_id), state, reason[:500], by))


def _last_admin_guard(user_id: str) -> None:
    """Don't leave your own business without an active admin."""
    home = store.install_workspace()
    if store.member_workspace(user_id) == home and store._role(user_id) == "admin" and store._admins(home) <= 1:
        raise TeamError("You need at least one active admin.")


def turn_off(user_id: str, by: str, reason: str = "") -> None:
    ensure_tables()
    _target(user_id, by)
    _last_admin_guard(user_id)
    _block(user_id, "off", by, reason)


def turn_on(user_id: str, by: str) -> None:
    ensure_tables()
    _target(user_id, by)
    with _store().app_cursor() as cur:
        cur.execute("DELETE FROM public.account_blocks WHERE user_id=%s", (str(user_id),))
        cur.execute("UPDATE public.workspace_members SET status='active', updated_at=now() WHERE user_id=%s",
                    (str(user_id),))


def remove(user_id: str, by: str, reason: str = "") -> None:
    """No access at all. Nothing is deleted (their business and data stay), so it can be restored."""
    ensure_tables()
    _target(user_id, by)
    _last_admin_guard(user_id)
    _block(user_id, "removed", by, reason)


def restore(user_id: str, by: str) -> None:
    turn_on(user_id, by)


def reset_password(user_id: str, by: str) -> str:
    ensure_tables()
    _target(user_id, by)
    password = temp_password()
    with _store().app_cursor() as cur:
        cur.execute("UPDATE public.users SET password=%s WHERE id=%s", (_hash(password), str(user_id)))
    return password


def add_account(mode: str, email: str, full_name: str, by: str, role: str = "analyst",
                department_ids: Optional[List[str]] = None, business_name: str = "",
                access_until: Optional[str] = None) -> Dict[str, Any]:
    """mode 'mine': a person in your business (same as the Team page).
    mode 'client': a new, separate business with this person as its owner/admin (a client company or a trial)."""
    ensure_tables()
    home = store.install_workspace()
    if mode == "mine":
        if not home:
            raise TeamError("Set up your own business first.")
        return {**store.add_person(home, email, full_name, role, department_ids, by, access_until), "mode": "mine"}
    if mode != "client":
        raise TeamError("Choose: add to my business, or a new client business.")
    email = (email or "").strip().lower()
    if "@" not in email or "." not in email.split("@")[-1]:
        raise TeamError("Enter a valid email address.")
    if _one("SELECT 1 AS x FROM public.users WHERE lower(email)=%s", (email,)):
        raise TeamError("That email already has an AIBridge account.", 409)
    full_name = (full_name or "").strip() or email.split("@")[0]
    business_name = (business_name or "").strip() or f"{full_name}'s Workspace"
    uid, wid, password = str(uuid.uuid4()), str(uuid.uuid4()), temp_password()
    with _store().app_cursor() as cur:
        cur.execute("INSERT INTO public.users (id, email, full_name, password, created_at) VALUES (%s,%s,%s,%s,now())",
                    (uid, email, full_name, _hash(password)))
        cur.execute("INSERT INTO public.workspaces (id, owner_id, name, plan, hil_mode, created_at) "
                    "VALUES (%s,%s,%s,'starter','balanced',now())", (wid, uid, business_name[:200]))
    return {"id": uid, "email": email, "full_name": full_name, "business": business_name, "business_id": wid,
            "role": "admin", "temp_password": password, "mode": "client"}

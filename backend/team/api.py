"""Team page API: people in your business, their access level and departments. Admin only, except /team/me and
changing your own password."""
from __future__ import annotations

import asyncio
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from auth import get_current_user
from team import accounts, store

router = APIRouter(prefix="/team", tags=["team"])


def _uid(user) -> str:
    return str(getattr(user, "id", "") or (user.get("id") if isinstance(user, dict) else ""))


def _ws(user) -> str:
    from knowledge.store import workspace_of
    return workspace_of(user)


def _role(user) -> str:
    from privacy import policy
    return policy.role_of(user)


def _admin(user) -> str:
    if _role(user) != "admin":
        raise HTTPException(403, "Only an admin can manage people.")
    ws = _ws(user)
    if ws.startswith("user:"):
        raise HTTPException(400, "You're not part of a business yet.")
    return ws


async def _run(fn, *args, **kw):
    try:
        return await asyncio.to_thread(fn, *args, **kw)
    except store.TeamError as e:
        raise HTTPException(e.status, str(e))


class AddIn(BaseModel):
    email: str
    full_name: str = ""
    role: str = "analyst"
    department_ids: List[str] = []
    access_until: Optional[str] = None  # 'YYYY-MM-DD': last day (prospects, trials)


class UpdateIn(BaseModel):
    role: Optional[str] = None
    department_ids: Optional[List[str]] = None
    status: Optional[str] = None
    full_name: Optional[str] = None
    access_until: Optional[str] = None  # '' removes the end date


class InviteIn(BaseModel):
    email: str
    role: str = "analyst"
    department_ids: List[str] = []
    access_until: Optional[str] = None


class PasswordIn(BaseModel):
    current_password: str
    new_password: str


@router.get("/me")
async def me(user=Depends(get_current_user)):
    """Who I am in this business: access level, owner or not (the sidebar uses it to show the right pages)."""
    uid = _uid(user)
    owned = await asyncio.to_thread(store.owned_workspace, uid)
    ws = await asyncio.to_thread(_ws, user)
    return {"role": await asyncio.to_thread(_role, user), "is_owner": bool(owned),
            "is_member": not owned and not ws.startswith("user:"), "workspace_id": None if ws.startswith("user:") else ws}


@router.get("/members")
async def members(user=Depends(get_current_user)):
    ws = await asyncio.to_thread(_admin, user)
    out = await _run(store.people, ws)
    out["roles"] = list(store.ROLES)
    out["me"] = _uid(user)
    return out


@router.post("/users")
async def add_user(body: AddIn, user=Depends(get_current_user)):
    ws = await asyncio.to_thread(_admin, user)
    return await _run(store.add_person, ws, body.email, body.full_name, body.role, body.department_ids, _uid(user),
                      body.access_until)


@router.patch("/members/{user_id}")
async def update(user_id: str, body: UpdateIn, user=Depends(get_current_user)):
    ws = await asyncio.to_thread(_admin, user)
    if user_id == _uid(user) and body.status == "disabled":
        raise HTTPException(400, "You can't turn off your own access.")
    return await _run(store.update_person, ws, user_id, body.role, body.department_ids, body.status, body.full_name,
                      body.access_until)


@router.post("/members/{user_id}/reset-password")
async def reset(user_id: str, user=Depends(get_current_user)):
    ws = await asyncio.to_thread(_admin, user)
    return {"temp_password": await _run(store.reset_password, ws, user_id)}


@router.delete("/members/{user_id}")
async def remove(user_id: str, user=Depends(get_current_user)):
    ws = await asyncio.to_thread(_admin, user)
    if user_id == _uid(user):
        raise HTTPException(400, "You can't remove yourself.")
    await _run(store.remove_person, ws, user_id)
    return {"ok": True}


@router.post("/invite")
async def invite(body: InviteIn, user=Depends(get_current_user)):
    ws = await asyncio.to_thread(_admin, user)
    return await _run(store.invite, ws, body.email, body.role, body.department_ids, _uid(user), body.access_until)


@router.delete("/invites/{invite_id}")
async def cancel(invite_id: str, user=Depends(get_current_user)):
    ws = await asyncio.to_thread(_admin, user)
    if not await _run(store.cancel_invite, ws, invite_id):
        raise HTTPException(404, "Invite not found.")
    return {"ok": True}


@router.post("/demo-users")
async def demo(user=Depends(get_current_user)):
    ws = await asyncio.to_thread(_admin, user)
    return await _run(store.demo_users, ws, _uid(user))


# ------------------------------------------------------------------ All accounts (install admins)
def _install_admin(user) -> str:
    if not accounts.is_install_admin(_uid(user)):
        raise HTTPException(403, "Only the admins of the business that owns this AIBridge can see all accounts.")
    return _uid(user)


class AccountIn(BaseModel):
    mode: str = "mine"            # mine | client
    email: str
    full_name: str = ""
    role: str = "analyst"
    department_ids: List[str] = []
    business_name: str = ""
    access_until: Optional[str] = None


class ReasonIn(BaseModel):
    reason: str = ""


class MoveIn(BaseModel):
    role: str = "analyst"
    department_ids: List[str] = []
    access_until: Optional[str] = None


@router.post("/accounts/{user_id}/move-to-my-business")
async def move_in(user_id: str, body: MoveIn, user=Depends(get_current_user)):
    by = await asyncio.to_thread(_install_admin, user)
    return await _run(accounts.move_to_my_business, user_id, by, body.role, body.department_ids, body.access_until)


@router.get("/accounts")
async def all_accounts(user=Depends(get_current_user)):
    await asyncio.to_thread(_install_admin, user)
    out = await _run(accounts.list_accounts)
    out["me"] = _uid(user)
    return out


@router.post("/accounts")
async def add_account(body: AccountIn, user=Depends(get_current_user)):
    by = await asyncio.to_thread(_install_admin, user)
    return await _run(accounts.add_account, body.mode, body.email, body.full_name, by, body.role,
                      body.department_ids, body.business_name, body.access_until)


@router.post("/accounts/{user_id}/{action}")
async def account_action(user_id: str, action: str, body: Optional[ReasonIn] = None, user=Depends(get_current_user)):
    by = await asyncio.to_thread(_install_admin, user)
    reason = body.reason if body else ""
    if action == "off":
        await _run(accounts.turn_off, user_id, by, reason)
    elif action in ("on", "restore"):
        await _run(accounts.turn_on, user_id, by)
    elif action == "remove":
        await _run(accounts.remove, user_id, by, reason)
    elif action == "reset-password":
        return {"temp_password": await _run(accounts.reset_password, user_id, by)}
    else:
        raise HTTPException(404, "Unknown action.")
    return {"ok": True}


@router.post("/password")
async def change_password(body: PasswordIn, user=Depends(get_current_user)):
    await _run(store.change_own_password, _uid(user), body.current_password, body.new_password)
    return {"ok": True}

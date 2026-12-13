"""Privacy API (same login as the rest of AIBridge).

  GET   /privacy/me                         your role (admin | analyst)
  POST  /privacy/scan        {connector_id} Quinn scans for sensitive columns → approval in Mission Control
  GET   /privacy/policies    ?connector_id=&status=
  PATCH /privacy/policies/{id}  {method?, level?, status?, mask_at_load?}   (admin)
  POST  /privacy/policies/activate {ids}    approve pending suggestions directly (admin)
  POST  /privacy/preview     {connector_id, table}  the same rows as you, an analyst and the AI see them
  GET   /privacy/roles                      (admin)
  POST  /privacy/roles       {email, role}  (admin)
"""
from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from auth import get_current_user

from . import detect, enforce, mask, policy

router = APIRouter(prefix="/privacy", tags=["privacy"])


def _dump(model: BaseModel) -> Dict[str, Any]:
    return model.model_dump() if hasattr(model, "model_dump") else model.dict()  # pydantic v2 / v1


def _who(user: Any) -> str:
    return str(getattr(user, "email", "") or getattr(user, "id", "") or "user")


def _admin(user: Any) -> None:
    if policy.role_of(user) != "admin":
        raise HTTPException(403, "Only an admin can change masking settings.")


class ScanIn(BaseModel):
    connector_id: str
    tables: Optional[List[str]] = None


class PolicyPatch(BaseModel):
    method: Optional[str] = None
    level: Optional[str] = None
    status: Optional[str] = None
    mask_at_load: Optional[bool] = None


class IdsIn(BaseModel):
    ids: List[str]


class PreviewIn(BaseModel):
    connector_id: str
    table: str


class RoleIn(BaseModel):
    email: str
    role: str


@router.get("/me")
async def me(user=Depends(get_current_user)):
    from . import crypto, reveal as rv
    role = await asyncio.to_thread(policy.role_of, user)
    return {"role": role, "enabled": enforce.ENABLED,
            "methods": list(mask.METHODS), "categories": detect.CATEGORIES,
            "can_reveal": role in rv.roles(), "encryption_available": crypto.available()}


@router.post("/scan")
async def scan(body: ScanIn, user=Depends(get_current_user)):
    """Quinn scans and asks for approval in Mission Control; without the agent engine, scan directly."""
    try:
        from agent_engine import runtime

        if runtime.running and "quinn" in runtime.agents:
            task = await runtime.submit("quinn", "privacy_scan", _dump(body), "Scan for sensitive data",
                                        created_by={"id": str(getattr(user, "id", "")), "email": _who(user)})
            return {"mode": "agent", "workflow_id": task["workflow_id"],
                    "message": "Quinn is scanning. Approve the result in Mission Control → HIL Queue."}
    except Exception as exc:
        print(f"[Privacy] agent scan unavailable, scanning directly: {exc}")
    try:
        report = await asyncio.to_thread(enforce.scan_connector, body.connector_id, body.tables)
    except Exception as exc:
        raise HTTPException(400, f"Scan failed: {exc}")
    return {"mode": "direct", **report}


@router.get("/policies")
async def policies(connector_id: Optional[str] = None, status: Optional[str] = None,
                   user=Depends(get_current_user)):
    rows = await asyncio.to_thread(policy.list_policies, connector_id, status)
    for r in rows:
        r["label"] = detect.CATEGORIES.get(r["category"], {}).get("label", r["category"])
    return {"policies": rows}


@router.patch("/policies/{policy_id}")
async def update(policy_id: str, body: PolicyPatch, user=Depends(get_current_user)):
    _admin(user)
    if body.method and body.method not in mask.METHODS:
        raise HTTPException(400, f"method must be one of {mask.METHODS}")
    if body.level and body.level not in detect.LEVEL_ORDER:
        raise HTTPException(400, f"level must be one of {list(detect.LEVEL_ORDER)}")
    if body.status and body.status not in ("pending", "active", "rejected", "off"):
        raise HTTPException(400, "status must be pending, active, rejected or off")
    row = await asyncio.to_thread(policy.update_policy, policy_id, _who(user), **_dump(body))
    if not row:
        raise HTTPException(404, "policy not found")
    return row


@router.post("/policies/activate")
async def activate(body: IdsIn, user=Depends(get_current_user)):
    _admin(user)
    n = await asyncio.to_thread(policy.set_status_for_ids, body.ids, "active", _who(user))
    return {"activated": n}


@router.post("/preview")
async def preview(body: PreviewIn, user=Depends(get_current_user)):
    """Before/after for one table: what an admin, an analyst and the AI would see (5 rows)."""
    from .sampler import connector_record, sample_tables

    try:
        c = await asyncio.to_thread(connector_record, body.connector_id)
        samples = await asyncio.to_thread(sample_tables, c, [body.table])
    except Exception as exc:
        raise HTTPException(400, f"Could not read the table: {exc}")
    cols_map = samples.get(body.table)
    if not cols_map:
        raise HTTPException(404, "table not found")
    columns = list(cols_map)
    rows = [list(r) for r in zip(*cols_map.values())][:5]
    role = await asyncio.to_thread(policy.role_of, user)
    return {
        "columns": columns,
        "you": enforce.mask_rows(columns, rows, audience="user", role=role),
        "analyst": enforce.mask_rows(columns, rows, audience="user", role="analyst"),
        "ai": enforce.mask_rows(columns, rows, audience="ai"),
        "role": role,
        "masked_for_analyst": enforce.masked_columns(columns, audience="user", role="analyst"),
    }


@router.get("/roles")
async def roles(user=Depends(get_current_user)):
    _admin(user)
    return {"roles": await asyncio.to_thread(policy.list_roles)}


@router.post("/roles")
async def set_role(body: RoleIn, user=Depends(get_current_user)):
    _admin(user)
    from agent_engine.store import store

    def find_user():
        with store.app_cursor() as cur:
            cur.execute("SELECT id FROM public.users WHERE lower(email)=lower(%s)", (body.email,))
            row = cur.fetchone()
        return row["id"] if row else None

    uid = await asyncio.to_thread(find_user)
    if not uid:
        raise HTTPException(404, "no user with that email")
    try:
        await asyncio.to_thread(policy.set_role, uid, body.role)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return {"email": body.email, "role": body.role}


# ----------------------------------------------------------- encryption & reveal
class RevealIn(BaseModel):
    value: str
    reason: str
    password: str


class ShredIn(BaseModel):
    confirm: str
    password: str
    workspace: Optional[str] = None


def _workspaces(user: Any) -> List[str]:
    """Workspaces whose encrypted values this user may reveal: their own first, then every workspace that has
    keys in this installation. Reveal roles (privacy_roles) are installation-wide today, matching one company
    per AIBridge install; per-workspace roles come with multi-tenancy."""
    from . import crypto
    try:
        from knowledge.store import workspace_of
        own = workspace_of(user)
    except Exception:
        own = None
    out = [w for w in (own,) if w]
    for w in crypto.workspaces() + ["default"]:
        if w not in out:
            out.append(w)
    return out


def _reveal_role(user: Any) -> str:
    from . import reveal as rv
    role = policy.role_of(user)
    if role not in rv.roles():
        raise HTTPException(403, "Only " + " / ".join(rv.roles()) + " can see this.")
    return role


@router.get("/encryption")
async def encryption(user=Depends(get_current_user)):
    from . import crypto, reveal as rv
    _reveal_role(user)
    ws = await asyncio.to_thread(_workspaces, user)
    return {"workspaces": {w: await asyncio.to_thread(crypto.status, w) for w in ws},
            "reveal_roles": rv.roles(), "log_chain": await asyncio.to_thread(rv.verify_chain),
            "key_provider": await asyncio.to_thread(crypto.provider_status)}


@router.post("/reveal")
async def reveal_value(body: RevealIn, request: Request, user=Depends(get_current_user)):
    from . import reveal as rv
    role = policy.role_of(user)
    client = request.client.host if request.client else None
    try:
        out = await asyncio.to_thread(rv.reveal, user, role, await asyncio.to_thread(_workspaces, user), body.value, body.reason,
                                      body.password, client)
    except rv.RevealDenied as exc:
        raise HTTPException(exc.status, str(exc))
    return JSONResponse(out, headers={"Cache-Control": "no-store, max-age=0", "Pragma": "no-cache"})


@router.get("/reveal-log")
async def reveal_log(limit: int = 100, user=Depends(get_current_user)):
    from . import reveal as rv
    _reveal_role(user)
    return {"entries": await asyncio.to_thread(rv.recent, min(limit, 500)),
            "chain": await asyncio.to_thread(rv.verify_chain)}


@router.post("/keys/shred")
async def shred_keys(body: ShredIn, user=Depends(get_current_user)):
    """Crypto-shredding: every value encrypted for this workspace becomes permanently unreadable."""
    from auth import verify_password
    from . import crypto, reveal as rv
    _admin(user)
    ws = body.workspace or (await asyncio.to_thread(_workspaces, user))[0]
    if body.confirm.strip() != f"SHRED {ws}":
        raise HTTPException(400, f'Type exactly: SHRED {ws}')
    hashed = getattr(user, "password", None)
    if not hashed or not verify_password(body.password, hashed):
        raise HTTPException(401, "Password doesn't match.")
    n = await asyncio.to_thread(crypto.shred, ws, _who(user))
    await asyncio.to_thread(rv.log, {"workspace_id": ws, "user_id": str(getattr(user, "id", "")),
                                     "email": str(getattr(user, "email", "")), "role": "admin",
                                     "reason": "crypto-shred", "outcome": "keys_shredded"})
    return {"shredded_keys": n}


class PasswordIn(BaseModel):
    password: str


def _recheck(user: Any, password: str) -> None:
    from auth import verify_password
    hashed = getattr(user, "password", None)
    if not hashed or not password or not verify_password(password, hashed):
        raise HTTPException(401, "Password doesn't match.")


@router.post("/keys/migrate")
async def migrate_keys(body: PasswordIn, user=Depends(get_current_user)):
    """Re-wrap every data key with the key provider in use, e.g. move them from the local key file to Vault."""
    from . import crypto, reveal as rv
    _admin(user)
    _recheck(user, body.password)
    try:
        out = await asyncio.to_thread(crypto.migrate)
    except crypto.CryptoError as exc:
        raise HTTPException(502, str(exc))
    await asyncio.to_thread(rv.log, {"workspace_id": "*", "user_id": str(getattr(user, "id", "")),
                                     "email": str(getattr(user, "email", "")), "role": "admin",
                                     "reason": f"moved {out['moved']} key(s) to {crypto._provider()}",
                                     "outcome": "keys_migrated"})
    return out


@router.post("/keys/rewrap")
async def rewrap_keys(body: PasswordIn, user=Depends(get_current_user)):
    """After rotating the Vault key: re-wrap every data key with its newest version (inside Vault)."""
    from . import crypto, reveal as rv
    _admin(user)
    _recheck(user, body.password)
    try:
        out = await asyncio.to_thread(crypto.rewrap_vault)
    except crypto.CryptoError as exc:
        raise HTTPException(502, str(exc))
    await asyncio.to_thread(rv.log, {"workspace_id": "*", "user_id": str(getattr(user, "id", "")),
                                     "email": str(getattr(user, "email", "")), "role": "admin",
                                     "reason": f"re-wrapped {out['rewrapped']} key(s) with the newest Vault key",
                                     "outcome": "keys_rewrapped"})
    return out

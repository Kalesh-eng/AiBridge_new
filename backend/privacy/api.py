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

from fastapi import APIRouter, Depends, HTTPException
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
    return {"role": await asyncio.to_thread(policy.role_of, user), "enabled": enforce.ENABLED,
            "methods": list(mask.METHODS), "categories": detect.CATEGORIES}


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

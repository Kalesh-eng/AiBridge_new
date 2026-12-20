"""Department assistants API (same login as the rest of AIBridge).

Set-up (admin):
  GET    /departments                      tree, members, whole-business roles
  POST   /departments                      {name, description?, parent_id?}
  PATCH  /departments/{id}                 {name?, description?, parent_id?, status?}
  DELETE /departments/{id}
  GET    /departments/{id}                 own glossary, scope, documents + effective profile
  PUT    /departments/{id}/terms           {items: [{term, meaning, kind?}]}
  PUT    /departments/{id}/scope           {items: [{connector_id, schema_name, table_name, row_filter?}]}
  PUT    /departments/{id}/documents       {source_ids: [...]}
  POST   /departments/members              {email, department_id, member: true|false}
  PUT    /departments/settings             {whole_business_roles: ["admin", "management"]}
  POST   /departments/propose              {connector_id}   Marcus drafts departments (approve in HIL)
Use (everyone):
  GET    /departments/me                   departments I can pick, my current one
  POST   /departments/select               {choice: id | name | "whole business"}
  POST   /departments/ask                  {question}
"""
from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from auth import get_current_user

from . import assistant, profile as prof, store

router = APIRouter(prefix="/departments", tags=["departments"])


def _ws(user: Any) -> str:
    from knowledge.store import workspace_of
    return workspace_of(user)


def _admin(user: Any) -> None:
    if assistant.role_of(user) != "admin":
        raise HTTPException(403, "Only an admin can set up departments.")


def _own(dept_id: str, user: Any) -> Dict[str, Any]:
    d = store.get_department(dept_id)
    if not d or d["workspace_id"] != _ws(user):
        raise HTTPException(404, "department not found")
    return d


class DeptIn(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    parent_id: Optional[str] = None
    status: Optional[str] = None


class ItemsIn(BaseModel):
    items: List[Dict[str, Any]] = []


class DocsIn(BaseModel):
    source_ids: List[str] = []


class MemberIn(BaseModel):
    email: str
    department_id: str
    member: bool = True


class SettingsIn(BaseModel):
    whole_business_roles: Optional[List[str]] = None
    routing_mode: Optional[str] = None  # suggest | auto | off


class ProposeIn(BaseModel):
    connector_id: str


class SelectIn(BaseModel):
    choice: str


class AskIn(BaseModel):
    question: str
    conversation_id: Optional[str] = None  # continue this chat ("new" = start a fresh one)
    edit_of: Optional[int] = None  # history id of one of my earlier questions that this one replaces
    route_to: Optional[str] = None  # answer this one question as that department (one the person may use)


@router.get("")
async def list_all(user=Depends(get_current_user)):
    ws = await asyncio.to_thread(_ws, user)
    return {"departments": await asyncio.to_thread(store.list_departments, ws),
            "members": await asyncio.to_thread(store.members, ws),
            "whole_business_roles": await asyncio.to_thread(store.whole_business_roles, ws),
            "routing_mode": await asyncio.to_thread(store.routing_mode, ws),
            "role": assistant.role_of(user)}


@router.post("")
async def create(body: DeptIn, user=Depends(get_current_user)):
    _admin(user)
    ws = await asyncio.to_thread(_ws, user)
    try:
        return await asyncio.to_thread(store.save_department, ws, body.name or "", body.description or "",
                                       body.parent_id or None, body.status or "active")
    except Exception as exc:
        raise HTTPException(400, str(exc).split("\n")[0])


@router.get("/me")
async def me(user=Depends(get_current_user)):
    ws = await asyncio.to_thread(_ws, user)
    role = assistant.role_of(user)
    opts = await asyncio.to_thread(assistant.options_for, ws, user, role)
    cur = await asyncio.to_thread(store.current, assistant.user_key(user), ws)
    name = None
    if cur["department_id"]:
        d = await asyncio.to_thread(store.get_department, cur["department_id"])
        name = d["name"] if d else None
    return {"options": opts, "current": {**cur, "name": "Whole business" if cur["whole_business"] else name},
            "role": role, "has_departments": bool(opts["departments"])}


@router.post("/select")
async def select(body: SelectIn, user=Depends(get_current_user)):
    ws = await asyncio.to_thread(_ws, user)
    try:
        return await asyncio.to_thread(assistant.choose, ws, assistant.user_key(user), user,
                                       assistant.role_of(user), body.choice)
    except PermissionError as exc:
        raise HTTPException(403, str(exc))
    except KeyError as exc:
        raise HTTPException(404, str(exc).strip("'\""))


@router.post("/ask")
async def ask(body: AskIn, user=Depends(get_current_user)):
    if len(body.question.strip()) < 2:
        raise HTTPException(400, "Ask a question.")
    ws = await asyncio.to_thread(_ws, user)
    try:
        return await assistant.ask(ws, user, body.question, conversation_id=body.conversation_id, edit_of=body.edit_of,
                                   route_to=body.route_to)
    except PermissionError as exc:
        raise HTTPException(403, str(exc))


@router.put("/settings")
async def settings(body: SettingsIn, user=Depends(get_current_user)):
    _admin(user)
    ws = await asyncio.to_thread(_ws, user)
    try:
        if body.whole_business_roles is not None:
            await asyncio.to_thread(store.set_whole_business_roles, ws, body.whole_business_roles)
        if body.routing_mode is not None:
            await asyncio.to_thread(store.set_routing_mode, ws, body.routing_mode)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return {"whole_business_roles": await asyncio.to_thread(store.whole_business_roles, ws),
            "routing_mode": await asyncio.to_thread(store.routing_mode, ws)}


@router.post("/members")
async def member(body: MemberIn, user=Depends(get_current_user)):
    _admin(user)
    await asyncio.to_thread(_own, body.department_id, user)
    ws = await asyncio.to_thread(_ws, user)
    await asyncio.to_thread(store.set_member, ws, body.email.strip(), body.department_id, body.member)
    return {"members": await asyncio.to_thread(store.members, ws)}


@router.post("/propose")
async def propose(body: ProposeIn, user=Depends(get_current_user)):
    _admin(user)
    from agent_engine import runtime
    if not runtime.running:
        raise HTTPException(503, "The agent engine isn't running.")
    ws = await asyncio.to_thread(_ws, user)
    task = await runtime.submit("marcus", "propose_departments", {"workspace_id": ws, "connector_id": body.connector_id},
                                "Draft department assistants",
                                created_by={"id": str(getattr(user, "id", "")), "email": str(getattr(user, "email", ""))})
    return {"workflow_id": task["workflow_id"],
            "message": "Marcus is drafting departments. Approve them in Mission Control → HIL Queue."}


# ------------------------------------------------------------ department test (Data Governance -> Department Test)
class EvalIn(BaseModel):
    businesses: List[str] = []


@router.get("/eval/scenarios")
async def eval_scenarios(user=Depends(get_current_user)):
    from agent_engine import runtime
    from . import evaluate
    return {"businesses": evaluate.scenarios(), "engine_running": bool(runtime.running),
            "running": evaluate.running()}


@router.post("/eval/run")
async def eval_run(body: EvalIn, user=Depends(get_current_user)):
    _admin(user)
    from agent_engine import runtime
    from . import evaluate
    if not runtime.running:
        raise HTTPException(503, "The agent engine isn't running, so the assistants can't answer. Start it first.")
    try:
        return evaluate.start(user, body.businesses)
    except RuntimeError as exc:
        raise HTTPException(409, str(exc))


@router.get("/eval/runs")
async def eval_runs(user=Depends(get_current_user)):
    from . import evaluate
    return {"runs": await asyncio.to_thread(evaluate.recent)}


@router.get("/eval/runs/{run_id}")
async def eval_get(run_id: str, user=Depends(get_current_user)):
    from . import evaluate
    run = await asyncio.to_thread(evaluate.get_run, run_id)
    if not run:
        raise HTTPException(404, "Test run not found")
    return run


# ------------------------------------------------------------ chat history
class RetentionIn(BaseModel):
    retention_days: int


def _my_keys(user: Any) -> List[str]:
    keys = assistant._user_keys(user)
    return keys + ["try:" + k for k in keys]


@router.get("/history/mine")
async def history_mine(limit: int = 100, user=Depends(get_current_user)):
    from . import history
    ws = await asyncio.to_thread(_ws, user)
    return {"items": await asyncio.to_thread(history.mine, _my_keys(user), ws, limit),
            "retention_days": await asyncio.to_thread(history.retention_days, ws)}


@router.delete("/history/mine")
async def history_delete_mine(user=Depends(get_current_user)):
    from . import history
    ws = await asyncio.to_thread(_ws, user)
    return {"deleted": await asyncio.to_thread(history.delete_mine, _my_keys(user), ws)}


class FeedbackIn(BaseModel):
    rating: int  # 1 = 👍, -1 = 👎, 0 = clear
    note: Optional[str] = None


@router.post("/history/{history_id}/feedback")
async def history_feedback(history_id: int, body: FeedbackIn, user=Depends(get_current_user)):
    from . import history
    ws = await asyncio.to_thread(_ws, user)
    try:
        ok = await asyncio.to_thread(history.set_feedback, history_id, _my_keys(user), ws, body.rating, body.note)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    if not ok:
        raise HTTPException(404, "Not one of your answers.")
    return {"ok": True}


@router.get("/history")
async def history_search(department_id: Optional[str] = None, outcome: Optional[str] = None,
                         channel: Optional[str] = None, person: Optional[str] = None, q: Optional[str] = None,
                         days: int = 30, limit: int = 100, offset: int = 0, user=Depends(get_current_user)):
    _admin(user)
    from . import history
    ws = await asyncio.to_thread(_ws, user)
    return await asyncio.to_thread(history.search, ws, department_id, outcome, channel, person, q, days, limit, offset)


@router.get("/history/insights")
async def history_insights(days: int = 30, user=Depends(get_current_user)):
    _admin(user)
    from . import history
    ws = await asyncio.to_thread(_ws, user)
    out = await asyncio.to_thread(history.insights, ws, days)
    out["retention_days"] = await asyncio.to_thread(history.retention_days, ws)
    return out


@router.put("/history/settings")
async def history_settings(body: RetentionIn, user=Depends(get_current_user)):
    _admin(user)
    from . import history
    ws = await asyncio.to_thread(_ws, user)
    try:
        return {"retention_days": await asyncio.to_thread(history.set_retention, ws, body.retention_days,
                                                          str(getattr(user, "email", "")))}
    except ValueError as exc:
        raise HTTPException(400, str(exc))


# ------------------------------------------------------------ try it live (Departments tab)
class TryIn(BaseModel):
    question: str
    route_to: Optional[str] = None


@router.get("/samples")
async def samples(user=Depends(get_current_user)):
    from agent_engine import runtime
    from . import evaluate
    ws = await asyncio.to_thread(_ws, user)
    return {"loaded": await asyncio.to_thread(evaluate.samples_loaded, ws), "available": list(evaluate.SETUP),
            "suggestions": evaluate.suggestions(), "engine_running": bool(runtime.running)}


@router.post("/samples/{business}")
async def load_sample(business: str, documents: bool = True, user=Depends(get_current_user)):
    """documents=false: departments and data only, so policy documents can be uploaded by hand (live demo)."""
    _admin(user)
    from . import evaluate
    ws = await asyncio.to_thread(_ws, user)
    try:
        return await asyncio.to_thread(evaluate.load_sample, business, ws, documents)
    except KeyError as exc:
        raise HTTPException(404, str(exc).strip("'\""))
    except ValueError as exc:
        raise HTTPException(409, str(exc))


@router.delete("/samples/{business}")
async def remove_sample(business: str, user=Depends(get_current_user)):
    _admin(user)
    from . import evaluate
    ws = await asyncio.to_thread(_ws, user)
    return {"removed": await asyncio.to_thread(evaluate.remove_sample, business, ws)}


@router.post("/{dept_id}/try")
async def try_department(dept_id: str, body: TryIn, user=Depends(get_current_user)):
    """Ask as a member of this department (admins; drafts too), without changing the admin's own department."""
    import time
    _admin(user)
    d = await asyncio.to_thread(_own, dept_id, user)
    if len(body.question.strip()) < 2:
        raise HTTPException(400, "Ask a question.")
    key = "try:" + assistant.user_key(user)
    await asyncio.to_thread(store.set_current, key, d["workspace_id"], dept_id, False)
    t0 = time.time()
    try:
        reply = await assistant.ask(d["workspace_id"], user, body.question, key=key, role=assistant.role_of(user),
                                    route_to=body.route_to)
    except PermissionError as exc:
        raise HTTPException(403, str(exc))
    return {**reply, "seconds": round(time.time() - t0, 1)}


@router.get("/{dept_id}")
async def get_one(dept_id: str, user=Depends(get_current_user)):
    d = await asyncio.to_thread(_own, dept_id, user)
    return {**d, "terms": await asyncio.to_thread(store.terms, dept_id),
            "scope": await asyncio.to_thread(store.scope, dept_id),
            "documents": await asyncio.to_thread(store.documents, dept_id),
            "effective": await asyncio.to_thread(prof.profile, dept_id)}


@router.patch("/{dept_id}")
async def update(dept_id: str, body: DeptIn, user=Depends(get_current_user)):
    _admin(user)
    d = await asyncio.to_thread(_own, dept_id, user)
    parent = d.get("parent_id") if body.parent_id is None else (body.parent_id or None)
    try:
        return await asyncio.to_thread(store.save_department, d["workspace_id"], body.name or d["name"],
                                       d.get("description") if body.description is None else body.description,
                                       parent, body.status or d["status"], d.get("source") or "manual", dept_id)
    except Exception as exc:
        raise HTTPException(400, str(exc).split("\n")[0])


@router.delete("/{dept_id}")
async def delete(dept_id: str, user=Depends(get_current_user)):
    _admin(user)
    d = await asyncio.to_thread(_own, dept_id, user)
    return {"deleted": await asyncio.to_thread(store.delete_department, dept_id, d["workspace_id"])}


@router.put("/{dept_id}/terms")
async def put_terms(dept_id: str, body: ItemsIn, user=Depends(get_current_user)):
    _admin(user)
    await asyncio.to_thread(_own, dept_id, user)
    return {"terms": await asyncio.to_thread(store.set_terms, dept_id, body.items)}


@router.put("/{dept_id}/scope")
async def put_scope(dept_id: str, body: ItemsIn, user=Depends(get_current_user)):
    _admin(user)
    await asyncio.to_thread(_own, dept_id, user)
    try:
        return {"scope": await asyncio.to_thread(store.set_scope, dept_id, body.items)}
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.put("/{dept_id}/documents")
async def put_documents(dept_id: str, body: DocsIn, user=Depends(get_current_user)):
    _admin(user)
    await asyncio.to_thread(_own, dept_id, user)
    return {"documents": await asyncio.to_thread(store.set_documents, dept_id, body.source_ids)}

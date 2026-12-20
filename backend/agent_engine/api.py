"""Agent engine API (all under /agents/engine, same login as the rest of AIBridge).

  GET  /agents/engine/roster                    the 10 agents and what each can do
  POST /agents/engine/tasks                     give an agent a task in plain language
       {agent, instruction, connector_id?, pipeline_id?, schema?, language?}
  GET  /agents/engine/tasks?agent=&status=      recent engine tasks
  GET  /agents/engine/workflows/{workflow_id}   every step + the final answer
  POST /agents/engine/tasks/{task_id}/cancel
  GET  /agents/engine/approvals?status=pending
  POST /agents/engine/approvals/{hil_id}/approve   {note?}
  POST /agents/engine/approvals/{hil_id}/reject    {note?}

Live progress arrives on the existing /ws/agents socket.
"""
from __future__ import annotations

import asyncio
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from auth import get_current_user  # backend/auth.py

from . import llm
from .runtime import runtime
from .store import store

async def _team_only(user=Depends(get_current_user)):
    """Only the install's own admins and developers (see auth.require_install_team)."""
    try:
        from team import store as team_store
        ok = await asyncio.to_thread(team_store.is_install_team, str(getattr(user, "id", "") or ""))
    except Exception:
        ok = False
    if not ok:
        raise HTTPException(403, "The AI team area is only for this company's admins and developers.")
    return user


router = APIRouter(prefix="/agents/engine", tags=["agent-engine"], dependencies=[Depends(_team_only)])

DATA_AGENTS = {"sarah", "quinn", "marcus", "maya"}


def _who(user: Any) -> Dict[str, str]:
    return {"id": str(getattr(user, "id", "") or ""), "email": str(getattr(user, "email", "") or "")}


def _running() -> None:
    if not runtime.running:
        raise HTTPException(503, "The agent engine isn't running. Check the backend log for '[Agents]'.")


def _mask_for(final: Optional[Dict[str, Any]], user: Any) -> Optional[Dict[str, Any]]:
    """Answers are stored once; each viewer sees them masked for their own role."""
    if not final or not final.get("rows"):
        return final
    try:
        from privacy import mask_rows, role_of
        out = dict(final)
        out["rows"] = mask_rows(final.get("columns") or [], final["rows"], audience="user", role=role_of(user))
        return out
    except Exception:
        return {**final, "rows": [], "note": "rows withheld: masking unavailable"}


class TaskIn(BaseModel):
    agent: str
    instruction: str
    connector_id: Optional[str] = None
    pipeline_id: Optional[str] = None
    schema_name: Optional[str] = None
    language: Optional[str] = None


class NoteIn(BaseModel):
    note: Optional[str] = None


async def _workspace(user: Any) -> Optional[str]:
    try:
        from knowledge.store import workspace_of
        return await asyncio.to_thread(workspace_of, user)
    except Exception:
        return None


@router.get("/roster")
async def roster(user=Depends(get_current_user)):
    _running()
    return {"agents": runtime.roster(await _workspace(user)), "missing": runtime.missing_agents}


@router.post("/tasks")
async def create_task(body: TaskIn, user=Depends(get_current_user)):
    _running()
    text = body.instruction.strip()
    if len(text) < 3:
        raise HTTPException(400, "Tell the agent what to do.")
    payload: Dict[str, Any] = {"instruction": text}
    for key, value in (("connector_id", body.connector_id), ("pipeline_id", body.pipeline_id),
                       ("schema", body.schema_name), ("language", body.language)):
        if value:
            payload[key] = value
    kind = "instruction"
    if body.agent == "sarah":
        kind, payload["question"] = "answer_question", text
    if body.agent in DATA_AGENTS and not (body.connector_id or body.pipeline_id):
        raise HTTPException(400, "Pick a connector or pipeline for the Data Team to query.")
    specialist = runtime.client_rows.get(body.agent)
    if specialist and specialist.get("workspace_id") != await _workspace(user):
        raise HTTPException(403, "That specialist belongs to another workspace.")
    try:
        task = await runtime.submit(body.agent, kind, payload, text[:300], created_by=_who(user))
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return {"task_id": task["id"], "workflow_id": task["workflow_id"]}


@router.get("/tasks")
async def list_tasks(agent: Optional[str] = None, status: Optional[str] = None,
                     limit: int = Query(50, le=500), user=Depends(get_current_user)):
    _running()
    org = await _workspace(user)
    return {"tasks": await asyncio.to_thread(store.list_tasks, None, agent, status, limit, org)}


@router.get("/workflows/{workflow_id}")
async def workflow(workflow_id: str, user=Depends(get_current_user)):
    _running()
    steps = await asyncio.to_thread(store.list_tasks, workflow_id, None, None, 200, await _workspace(user))
    if not steps:
        raise HTTPException(404, "workflow not found")
    final = next((t["result"] for t in steps if t["status"] == "done" and (t.get("result") or {}).get("final")), None)
    failed = next((t for t in steps if t["status"] == "failed"), None)
    open_ = [t for t in steps if t["status"] in ("queued", "running", "waiting_approval")]
    final = _mask_for(final, user)
    if final:
        state = "done"
    elif open_:
        state = "waiting_approval" if any(t["status"] == "waiting_approval" for t in open_) else "running"
    elif failed:
        state = "failed"
    else:
        state = "finished"
    return {"workflow_id": workflow_id, "state": state, "final": final,
            "error": failed["error"] if failed else None,
            "steps": [{k: t.get(k) for k in ("id", "agent", "agent_name", "kind", "stage", "status", "title",
                                              "error", "created_at", "completed_at", "result")} for t in steps]}


@router.post("/tasks/{task_id}/cancel")
async def cancel(task_id: str, user=Depends(get_current_user)):
    _running()
    task = await asyncio.to_thread(store.get_task, task_id)
    if task and not _same_org(task.get("org_id"), await _workspace(user)):
        raise HTTPException(404, "task not found")
    try:
        return await runtime.cancel(task_id, by=_who(user)["email"] or "user")
    except KeyError:
        raise HTTPException(404, "task not found")
    except ValueError as exc:
        raise HTTPException(409, str(exc))


@router.get("/approvals")
async def approvals(status: Optional[str] = "pending", limit: int = Query(50, le=500),
                    user=Depends(get_current_user)):
    _running()
    return {"approvals": await asyncio.to_thread(store.list_approvals, status, limit, await _workspace(user))}


def _same_org(org: Optional[str], mine: Optional[str]) -> bool:
    return not org or org == mine  # no business = install-wide system work (health checks)


async def _decide(hil_id: str, approved: bool, body: Optional[NoteIn], user) -> Dict[str, Any]:
    _running()
    hil = await asyncio.to_thread(store.get_approval, hil_id)
    if hil and not _same_org((hil.get("payload") or {}).get("org_id"), await _workspace(user)):
        raise HTTPException(404, "approval not found")
    try:
        return await runtime.decide(hil_id, approved, by=_who(user)["email"] or "user",
                                    note=body.note if body else None)
    except KeyError:
        raise HTTPException(404, "approval not found")
    except ValueError as exc:
        raise HTTPException(409, str(exc))


@router.post("/approvals/{hil_id}/approve")
async def approve(hil_id: str, body: Optional[NoteIn] = None, user=Depends(get_current_user)):
    return await _decide(hil_id, True, body, user)


@router.post("/approvals/{hil_id}/reject")
async def reject(hil_id: str, body: Optional[NoteIn] = None, user=Depends(get_current_user)):
    return await _decide(hil_id, False, body, user)


@router.get("/usage")
async def usage(user=Depends(get_current_user)):
    return llm.usage

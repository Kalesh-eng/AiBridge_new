"""Business knowledge API — everything is scoped to the signed-in user's workspace.

  GET    /knowledge/sources                 documents, websites and schemas added so far
  POST   /knowledge/upload       (file)     PDF, Word, text, markdown, CSV, JSON, HTML
  POST   /knowledge/website      {url}      reads the page plus a few same-site pages
  POST   /knowledge/schema       {connector_id}   tables/columns with masked examples
  DELETE /knowledge/sources/{id}
  GET    /knowledge/kpis   POST /knowledge/kpis {name, formula, unit, target, alert_threshold, description}
  DELETE /knowledge/kpis/{id}
  GET    /knowledge/search?q=               what an agent would read for a question
  POST   /knowledge/propose-agents {connector_id?}   Marcus proposes specialists → approval in Mission Control
  GET    /knowledge/agents                  proposed / active specialists
  POST   /knowledge/agents/{id}/retire
"""
from __future__ import annotations

import asyncio
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel

from auth import get_current_user

from . import ingest, store as kb

router = APIRouter(prefix="/knowledge", tags=["knowledge"])


def _who(user: Any) -> str:
    return str(getattr(user, "email", "") or getattr(user, "id", "") or "user")


async def _ws(user: Any) -> str:
    return await asyncio.to_thread(kb.workspace_of, user)


class UrlIn(BaseModel):
    url: str


class ConnectorIn(BaseModel):
    connector_id: Optional[str] = None


class KpiIn(BaseModel):
    name: str
    formula: Optional[str] = None
    description: Optional[str] = None
    unit: Optional[str] = None
    target: Optional[str] = None
    alert_threshold: Optional[str] = None
    direction: Optional[str] = "higher_is_better"


def _dump(model: BaseModel) -> Dict[str, Any]:
    return model.model_dump() if hasattr(model, "model_dump") else model.dict()


@router.get("/sources")
async def sources(user=Depends(get_current_user)):
    ws = await _ws(user)
    return {"workspace_id": ws, "sources": await asyncio.to_thread(kb.list_sources, ws)}


@router.post("/upload")
async def upload(file: UploadFile = File(...), user=Depends(get_current_user)):
    data = await file.read()
    try:
        text = await asyncio.to_thread(ingest.text_from_upload, file.filename or "upload", data)
        src = await asyncio.to_thread(kb.add_source, await _ws(user), "document", file.filename or "Document",
                                      text, f"upload:{file.filename}", _who(user))
    except (ingest.IngestError, ValueError) as exc:
        raise HTTPException(400, str(exc))
    return src


@router.post("/website")
async def website(body: UrlIn, user=Depends(get_current_user)):
    ws = await _ws(user)
    try:
        pages = await asyncio.to_thread(ingest.fetch_site, body.url)
    except ingest.IngestError as exc:
        raise HTTPException(400, str(exc))
    added = []
    for page in pages:
        try:
            added.append(await asyncio.to_thread(kb.add_source, ws, "website", page["title"], page["text"],
                                                 page["url"], _who(user)))
        except ValueError:
            continue
    return {"pages": len(added), "sources": added}


@router.post("/schema")
async def schema(body: ConnectorIn, user=Depends(get_current_user)):
    if not body.connector_id:
        raise HTTPException(400, "connector_id is required")
    try:
        title, text = await asyncio.to_thread(ingest.schema_text, body.connector_id)
        return await asyncio.to_thread(kb.add_source, await _ws(user), "schema", title, text,
                                       f"connector:{body.connector_id}", _who(user))
    except Exception as exc:
        raise HTTPException(400, f"couldn't read the connector: {exc}")


@router.delete("/sources/{source_id}")
async def delete_source(source_id: str, user=Depends(get_current_user)):
    if not await asyncio.to_thread(kb.delete_source, await _ws(user), source_id):
        raise HTTPException(404, "not found")
    return {"deleted": source_id}


@router.get("/kpis")
async def kpis(user=Depends(get_current_user)):
    return {"kpis": await asyncio.to_thread(kb.list_kpis, await _ws(user))}


@router.post("/kpis")
async def add_kpi(body: KpiIn, user=Depends(get_current_user)):
    if not body.name.strip():
        raise HTTPException(400, "a KPI needs a name")
    return await asyncio.to_thread(kb.upsert_kpi, await _ws(user), _dump(body), _who(user))


@router.delete("/kpis/{kpi_id}")
async def delete_kpi(kpi_id: str, user=Depends(get_current_user)):
    if not await asyncio.to_thread(kb.delete_kpi, await _ws(user), kpi_id):
        raise HTTPException(404, "not found")
    return {"deleted": kpi_id}


@router.get("/search")
async def search(q: str, user=Depends(get_current_user)):
    return {"results": await asyncio.to_thread(kb.search, await _ws(user), q, 8)}


@router.post("/propose-agents")
async def propose_agents(body: ConnectorIn, user=Depends(get_current_user)):
    from agent_engine import runtime

    if not runtime.running:
        raise HTTPException(503, "The agent engine isn't running.")
    ws = await _ws(user)
    task = await runtime.submit("marcus", "propose_agents", {"workspace_id": ws, "connector_id": body.connector_id},
                                "Propose specialist agents from business knowledge",
                                created_by={"id": str(getattr(user, "id", "")), "email": _who(user)})
    return {"workflow_id": task["workflow_id"],
            "message": "Marcus is reading your material. Approve his proposal in Mission Control → HIL Queue."}


@router.get("/agents")
async def client_agents(user=Depends(get_current_user)):
    from agent_engine import runtime

    ws = await _ws(user)
    rows = await asyncio.to_thread(kb.list_client_agents, ws, None)
    keys = {r["id"]: k for k, r in runtime.client_rows.items()} if runtime.running else {}
    for r in rows:
        r["engine_key"] = keys.get(r["id"])
    return {"agents": rows}


@router.post("/agents/{agent_id}/retire")
async def retire(agent_id: str, user=Depends(get_current_user)):
    from agent_engine import runtime

    row = await asyncio.to_thread(kb.get_client_agent, agent_id)
    if not row or row["workspace_id"] != await _ws(user):
        raise HTTPException(404, "not found")
    await asyncio.to_thread(kb.set_status, None, agent_id, "retired")
    for key, r in list(runtime.client_rows.items()):
        if r["id"] == agent_id:
            await runtime.retire_client_agent(key)
    return {"retired": agent_id}

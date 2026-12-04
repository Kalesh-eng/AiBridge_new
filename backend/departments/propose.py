"""Marcus drafts the department set-up from what AIBridge already knows about the client:
business knowledge (documents, website, KPIs) and the data dictionary / schema of a connector.
Drafts wait for approval in Mission Control -> HIL Queue; an admin can edit them first."""
from __future__ import annotations

import asyncio
import json
from typing import Any, Dict, List

from . import store

PROPOSE_SYSTEM = """You map a business into departments for AIBridge's department assistants.
Each assistant answers ONLY about its own department, so give each department:
- a short description of what it owns,
- a glossary: the terms its people use and what each means IN THAT DEPARTMENT (the same word can mean
  different things in different departments, e.g. "ROI" in a lending team vs a deposits team),
- the tables it may read, and a row filter when a table is shared between departments.
Base everything on the material; never invent tables or columns. Reply with JSON only:
{"departments": [{"name": "...", "parent": "<name of a parent department or null>", "description": "...",
   "terms": [{"term": "...", "meaning": "..."}],
   "tables": [{"schema": "...", "table": "...", "row_filter": "<SQL condition on that table's columns, or null>"}]}]}"""


def _data_text(connector_id: str) -> str:
    try:
        from dictionary import store as dd
        tables = dd.dictionary(connector_id)
    except Exception:
        tables = []
    if tables:
        lines = []
        for t in tables[:60]:
            cols = ", ".join(c["column_name"] + (f"({'/'.join((c.get('valid_values') or [])[:6])})"
                                                 if c.get("valid_values") else "") for c in t["columns"][:25])
            lines.append(f"{t['schema_name']}.{t['table_name']}: {t.get('description') or ''} [{cols}]")
        return "\n".join(lines)
    try:
        from knowledge import ingest
        return ingest.schema_text(connector_id)[1]
    except Exception as exc:
        return f"(schema unavailable: {exc})"


async def propose(ctx):
    from agent_engine.base import AgentError, NeedApproval

    p = ctx.payload
    ws, cid = p.get("workspace_id"), p.get("connector_id")
    if not ws or not cid:
        raise AgentError("pick the connector that holds the business's data")
    await ctx.activity("Reading business knowledge and data…")
    digest = ""
    try:
        from knowledge import store as kb
        digest = await asyncio.to_thread(kb.overview, ws)
        digest += "\n\nKPIs:\n" + kb.kpi_text(await asyncio.to_thread(kb.list_kpis, ws))
    except Exception:
        pass
    data = await asyncio.to_thread(_data_text, cid)
    await ctx.activity("Drafting departments…")
    plan = await ctx.llm(PROPOSE_SYSTEM, f"BUSINESS KNOWLEDGE:\n{digest[:8000] or '(none)'}\n\nDATA:\n{data[:8000]}",
                         purpose="propose_departments", expect_json=True)
    items = (plan or {}).get("departments") if isinstance(plan, dict) else None
    if not items:
        raise AgentError("couldn't draft departments from this material")
    saved = await asyncio.to_thread(save_drafts, ws, cid, items)
    await ctx.save_payload(department_ids=[d["id"] for d in saved])
    return NeedApproval(
        title=f"Add {len(saved)} department assistant(s)",
        summary="; ".join(f"{d['name']} ({len(d['terms'])} terms, {len(d['tables'])} tables)" for d in saved),
        details={"departments": saved}, next_stage="activate_departments", reject_stage="reject_departments",
        risk="medium")


def save_drafts(workspace_id: str, connector_id: str, items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out, by_name, pairs = [], {}, []
    for it in items[:40]:
        name = str(it.get("name") or "").strip()
        if not name or store.find_by_name(workspace_id, name):
            continue
        d = store.save_department(workspace_id, name, str(it.get("description") or ""), None, "draft", "ai")
        by_name[name.lower()] = d["id"]
        terms = store.set_terms(d["id"], [t for t in it.get("terms") or [] if isinstance(t, dict)])
        scope = []
        for t in it.get("tables") or []:
            if isinstance(t, dict) and t.get("schema") and t.get("table"):
                scope.append({"connector_id": connector_id, "schema_name": t["schema"], "table_name": t["table"],
                              "row_filter": t.get("row_filter") or None})
        try:
            scope = store.set_scope(d["id"], scope)
        except ValueError:
            scope = store.set_scope(d["id"], [{**s, "row_filter": None} for s in scope])
        out.append({"id": d["id"], "name": name, "description": d.get("description"), "parent": it.get("parent"),
                    "terms": [{"term": t["term"], "meaning": t["meaning"]} for t in terms],
                    "tables": [f"{s['schema_name']}.{s['table_name']}" + (f" where {s['row_filter']}"
                                                                         if s.get("row_filter") else "")
                               for s in scope]})
        pairs.append((it, out[-1]))
    for it, d in pairs:
        parent = by_name.get(str(it.get("parent") or "").lower()) or \
            (store.find_by_name(workspace_id, str(it.get("parent")))["id"]
             if it.get("parent") and store.find_by_name(workspace_id, str(it.get("parent"))) else None)
        if parent and parent != d["id"]:
            cur = store.get_department(d["id"])
            store.save_department(workspace_id, cur["name"], cur.get("description") or "", parent, "draft", "ai",
                                  d["id"])
    return out


async def activate(ctx):
    from agent_engine.base import Done

    n = await asyncio.to_thread(store.set_status, ctx.payload.get("department_ids") or [], "active")
    return Done(output={"activated": n}, summary=f"{n} department assistant(s) are live", final=True)


async def reject(ctx):
    from agent_engine.base import Done

    ids = ctx.payload.get("department_ids") or []
    for i in ids:
        d = await asyncio.to_thread(store.get_department, i)
        if d and d["status"] == "draft":
            await asyncio.to_thread(store.delete_department, i, d["workspace_id"])
    return Done(output={"rejected": len(ids)}, summary="Department proposal rejected", final=True)


def dumps(v: Any) -> str:
    return json.dumps(v, default=str)

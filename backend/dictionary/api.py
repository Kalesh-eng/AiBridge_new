"""Data dictionary API (same login as the rest of AIBridge).

  POST  /dictionary/build        {connector_id, schema?, tables?, describe?}  Quinn builds it (Mission Control)
  GET   /dictionary/sources                                  dictionaries built so far
  GET   /dictionary              ?connector_id=&schema=&table=  tables with their columns
  PATCH /dictionary/tables/{id}  {business_name?, description?, table_role?, entity?, grain?}
  PATCH /dictionary/columns/{id} {business_name?, description?, semantic_type?, column_role?, valid_values?, …}
  GET   /dictionary/value-maps   ?connector_id=&schema=&status=
  PATCH /dictionary/value-maps/{id}  {status?, canonical_value?}            (admin)
  POST  /dictionary/value-maps/decide {ids, status}                         (admin)
  GET   /dictionary/export       ?connector_id=&schema=&format=csv|md
"""
from __future__ import annotations

import asyncio
import csv
import io
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel

from auth import get_current_user

from . import store

router = APIRouter(prefix="/dictionary", tags=["data-dictionary"])

SEMANTIC_TYPES = ["identifier", "foreign_key", "measure", "money", "percentage", "count", "year", "date",
                  "datetime", "time", "flag", "category", "geo", "email", "phone", "person_name", "address",
                  "url", "sensitive_id", "free_text", "code", "json", "attribute"]
COLUMN_ROLES = ["key", "foreign_key", "measure", "dimension", "date", "attribute"]
TABLE_ROLES = ["fact", "dimension", "bridge", "staging", "log", "other"]


def _dump(model: BaseModel) -> Dict[str, Any]:
    return model.model_dump(exclude_unset=True) if hasattr(model, "model_dump") else model.dict(exclude_unset=True)


def _who(user: Any) -> str:
    return str(getattr(user, "email", "") or getattr(user, "id", "") or "user")


def _admin(user: Any) -> None:
    try:
        from privacy import policy
        if policy.role_of(user) != "admin":
            raise HTTPException(403, "Only an admin can approve value fixes (they change loaded data).")
    except HTTPException:
        raise
    except Exception:
        pass


class BuildIn(BaseModel):
    connector_id: str
    schema_name: Optional[str] = None
    tables: Optional[List[str]] = None
    describe: bool = True


class TablePatch(BaseModel):
    business_name: Optional[str] = None
    description: Optional[str] = None
    table_role: Optional[str] = None
    entity: Optional[str] = None
    grain: Optional[str] = None


class ColumnPatch(BaseModel):
    business_name: Optional[str] = None
    description: Optional[str] = None
    semantic_type: Optional[str] = None
    column_role: Optional[str] = None
    references_table: Optional[str] = None
    references_column: Optional[str] = None
    valid_values: Optional[List[str]] = None


class MapPatch(BaseModel):
    status: Optional[str] = None
    canonical_value: Optional[str] = None


class DecideIn(BaseModel):
    ids: List[str]
    status: str


@router.get("/meta")
async def meta(user=Depends(get_current_user)):
    return {"semantic_types": SEMANTIC_TYPES, "column_roles": COLUMN_ROLES, "table_roles": TABLE_ROLES}


@router.post("/build")
async def build(body: BuildIn, user=Depends(get_current_user)):
    payload = {"connector_id": body.connector_id, "schema": body.schema_name, "tables": body.tables,
               "describe": body.describe}
    try:
        from agent_engine import runtime

        if runtime.running and "quinn" in runtime.agents:
            task = await runtime.submit("quinn", "build_dictionary", payload, "Build the data dictionary",
                                        created_by={"id": str(getattr(user, "id", "")), "email": _who(user)})
            return {"mode": "agent", "workflow_id": task["workflow_id"],
                    "message": "Quinn is profiling the source. Value fixes will wait for approval in Mission Control."}
    except Exception as exc:
        print(f"[Dictionary] agent build unavailable, profiling directly: {exc}")
    from . import builder  # without the agent engine: statistics and value fixes, no AI descriptions
    try:
        report = await asyncio.to_thread(builder.build, body.connector_id, body.schema_name, body.tables)
    except Exception as exc:
        raise HTTPException(400, f"Couldn't build the dictionary: {exc}")
    report.pop("ai_candidates", None)
    return {"mode": "direct", **report}


@router.get("/sources")
async def sources(user=Depends(get_current_user)):
    return {"sources": await asyncio.to_thread(store.sources)}


@router.get("")
async def get_dictionary(connector_id: str, schema: Optional[str] = None, table: Optional[str] = None,
                         user=Depends(get_current_user)):
    tables = await asyncio.to_thread(store.dictionary, connector_id, schema, table)
    try:  # show the current Data Governance decision next to each column
        from privacy import policy
        pol = {(p["table_name"], p["column_name"]): p for p in policy.list_policies(connector_id=connector_id)}
        for t in tables:
            for c in t["columns"]:
                p = pol.get((t["table_name"], c["column_name"]))
                if p:
                    c["privacy"] = {"level": p["level"], "status": p["status"], "method": p["method"]}
    except Exception:
        pass
    return {"tables": tables}


@router.patch("/tables/{item_id}")
async def patch_table(item_id: str, body: TablePatch, user=Depends(get_current_user)):
    values = _dump(body)
    if values.get("table_role") and values["table_role"] not in TABLE_ROLES:
        raise HTTPException(400, f"table_role must be one of {', '.join(TABLE_ROLES)}")
    row = await asyncio.to_thread(store.edit, "table", item_id, values, _who(user))
    if not row:
        raise HTTPException(404, "table not found")
    return row


@router.patch("/columns/{item_id}")
async def patch_column(item_id: str, body: ColumnPatch, user=Depends(get_current_user)):
    values = _dump(body)
    if values.get("semantic_type") and values["semantic_type"] not in SEMANTIC_TYPES:
        raise HTTPException(400, "unknown semantic_type")
    if values.get("column_role") and values["column_role"] not in COLUMN_ROLES:
        raise HTTPException(400, "unknown column_role")
    if "valid_values" in values:
        _admin(user)
    row = await asyncio.to_thread(store.edit, "column", item_id, values, _who(user))
    if not row:
        raise HTTPException(404, "column not found")
    return row


@router.get("/value-maps")
async def value_maps(connector_id: Optional[str] = None, schema: Optional[str] = None,
                     status: Optional[str] = None, user=Depends(get_current_user)):
    return {"value_maps": await asyncio.to_thread(store.value_maps, connector_id, schema, status)}


@router.patch("/value-maps/{map_id}")
async def patch_map(map_id: str, body: MapPatch, user=Depends(get_current_user)):
    _admin(user)
    if body.status and body.status not in ("proposed", "approved", "rejected"):
        raise HTTPException(400, "status must be proposed, approved or rejected")
    row = await asyncio.to_thread(store.update_map, map_id, _who(user), body.canonical_value, body.status)
    if not row:
        raise HTTPException(404, "value fix not found")
    return row


@router.post("/value-maps/decide")
async def decide(body: DecideIn, user=Depends(get_current_user)):
    _admin(user)
    if body.status not in ("approved", "rejected"):
        raise HTTPException(400, "status must be approved or rejected")
    n = await asyncio.to_thread(store.set_map_status, body.ids, body.status, _who(user))
    return {"updated": n}


@router.get("/export")
async def export(connector_id: str, schema: Optional[str] = None, format: str = "csv",
                 user=Depends(get_current_user)):
    tables = await asyncio.to_thread(store.dictionary, connector_id, schema)
    if not tables:
        raise HTTPException(404, "no dictionary for this source yet")
    name = f"data_dictionary_{(schema or tables[0]['schema_name'])}"
    if format == "md":
        return Response(to_markdown(tables), media_type="text/markdown",
                        headers={"Content-Disposition": f'attachment; filename="{name}.md"'})
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["schema", "table", "table description", "column", "business name", "description", "data type",
                "meaning", "role", "links to", "empty %", "distinct", "min", "max", "valid values", "notes"])
    for t in tables:
        for c in t["columns"]:
            total = (c.get("non_null") or 0) + (c.get("nulls") or 0)
            w.writerow([t["schema_name"], t["table_name"], t.get("description") or "", c["column_name"],
                        c.get("business_name") or "", c.get("description") or "", c.get("data_type"),
                        c.get("semantic_type"), c.get("column_role"),
                        f"{c['references_table']}.{c['references_column']}" if c.get("references_table") else "",
                        f"{(c.get('nulls') or 0) / total:.1%}" if total else "", c.get("distinct_count"),
                        "" if c.get("privacy_category") else (c.get("min_value") or ""),
                        "" if c.get("privacy_category") else (c.get("max_value") or ""),
                        "; ".join(c.get("valid_values") or []), "; ".join(c.get("notes") or [])])
    return Response(buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{name}.csv"'})


def to_markdown(tables: List[Dict[str, Any]]) -> str:
    out = ["# Data dictionary", ""]
    for t in tables:
        out.append(f"## {t.get('business_name') or t['table_name']} (`{t['schema_name']}.{t['table_name']}`)")
        meta = [f"Role: {t.get('table_role') or '?'}", f"Rows: {t.get('row_count') or 0:,}"]
        if t.get("grain"):
            meta.append(f"Grain: {t['grain']}")
        out += ["", " · ".join(meta), ""]
        if t.get("description"):
            out += [t["description"], ""]
        out += ["| Column | Meaning | Type | Description | Values |", "|---|---|---|---|---|"]
        for c in t["columns"]:
            vals = ", ".join((c.get("valid_values") or [])[:12])
            desc = (c.get("description") or "").replace("|", "/")
            link = f" → {c['references_table']}.{c['references_column']}" if c.get("references_table") else ""
            out.append(f"| `{c['column_name']}` | {c.get('semantic_type') or ''}{link} | {c.get('data_type') or ''} "
                       f"| {desc} | {vals} |")
        out.append("")
    return "\n".join(out)

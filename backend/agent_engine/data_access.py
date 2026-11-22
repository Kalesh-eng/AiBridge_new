"""Read-only warehouse access for the Data Team, through AIBridge connectors.

Sarah queries the database of a connector (picked in Mission Control) or the
warehouse of a saved pipeline (its target connector + warehouse schema).
Every query runs in a READ ONLY transaction with a statement timeout.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import decimal
import time
import uuid
from contextlib import closing
from typing import Any, Dict, List, Optional, Tuple

import psycopg2
import psycopg2.extras

from .config import settings
from .store import store

SYSTEM_SCHEMAS = {"information_schema", "pg_catalog", "pg_toast"}
MAX_TABLES = 40
SCHEMA_CACHE_S = 600
_schema_cache: Dict[Tuple[str, str], Tuple[float, str]] = {}


class DataSourceError(Exception):
    pass


def jsonable(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, decimal.Decimal):
        return float(value)
    if isinstance(value, (dt.datetime, dt.date, dt.time)):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return f"<{len(bytes(value))} bytes>"
    return str(value)


# ------------------------------------------------------------ resolve target
def resolve_source(connector_id: Optional[str] = None, pipeline_id: Optional[str] = None,
                   schema: Optional[str] = None) -> Dict[str, Any]:
    """Return {conn: {...psycopg2 kwargs}, schemas: [...], label: str}."""
    label = ""
    with store.app_cursor() as cur:
        if pipeline_id:
            cur.execute("SELECT name, target_connector_id, connector_id, warehouse_schema "
                        "FROM public.pipelines WHERE id=%s", (pipeline_id,))
            p = cur.fetchone()
            if not p:
                raise DataSourceError(f"pipeline {pipeline_id} not found")
            connector_id = connector_id or p["target_connector_id"] or p["connector_id"]
            schema = schema or p["warehouse_schema"]
            label = f"pipeline '{p['name']}'"
        if not connector_id:
            raise DataSourceError("choose a connector or a pipeline for the Data Team to query")
        cur.execute("SELECT name, connector_type, host, port, database_name, username, password, source_schema "
                    "FROM public.connectors WHERE id=%s", (connector_id,))
        c = cur.fetchone()
    if not c:
        raise DataSourceError(f"connector {connector_id} not found")
    ctype = (c["connector_type"] or "postgres").lower()
    if ctype not in ("postgres", "postgresql"):
        raise DataSourceError(f"the Data Team can query PostgreSQL connectors for now; '{c['name']}' is {ctype}")
    schemas = [s.strip() for s in (schema or c["source_schema"] or "").split(",") if s.strip()]
    return {
        "conn": {"host": c["host"] or "localhost", "port": c["port"] or 5432,
                 "dbname": c["database_name"], "user": c["username"], "password": c["password"] or ""},
        "schemas": schemas,
        "label": label if pipeline_id else f"connector '{c['name']}'",
        "connector_id": connector_id,
    }


def _connect(src: Dict[str, Any]):
    return closing(psycopg2.connect(
        connect_timeout=10,
        options=f"-c statement_timeout={int(settings.sql_timeout_s * 1000)} -c default_transaction_read_only=on",
        **src["conn"],
    ))


# ----------------------------------------------------------------- schema
def _dictionary_notes(src: Dict[str, Any], schemas: List[str]) -> Dict[Tuple[str, str], Dict[str, Any]]:
    if not src.get("connector_id"):
        return {}
    try:
        from dictionary.store import annotations
        return annotations(str(src["connector_id"]), schemas)
    except Exception:
        return {}


def _column_note(info: Dict[str, Any]) -> str:
    """The data dictionary's meaning, allowed values and known variants for one column."""
    bits: List[str] = []
    if info.get("description"):
        bits.append(str(info["description"])[:160])
    if info.get("references_table"):
        bits.append(f"links to {info['references_table']}.{info['references_column']}")
    valid = info.get("valid_values") or []
    if valid and info.get("semantic_type") in ("category", "flag", "geo") and len(valid) <= 40:
        bits.append("values: " + ", ".join(str(v) for v in valid))
    variants = info.get("variants") or {}
    if variants:
        shown = list(variants.items())[:12]
        bits.append("stored variants (group them with the standard value): "
                    + ", ".join(f"'{a}'='{b}'" for a, b in shown))
    for n in info.get("notes") or []:
        bits.append(str(n))
    return ("  -- " + "; ".join(bits)) if bits else ""


def _schema_text_sync(src: Dict[str, Any]) -> str:
    lines: List[str] = []
    with _connect(src) as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            schemas = src["schemas"]
            if not schemas:
                cur.execute("SELECT schema_name FROM information_schema.schemata")
                schemas = [r["schema_name"] for r in cur.fetchall()
                           if r["schema_name"] not in SYSTEM_SCHEMAS and not r["schema_name"].startswith("pg_")]
            cur.execute(
                "SELECT table_schema, table_name, column_name, data_type FROM information_schema.columns "
                "WHERE table_schema = ANY(%s) ORDER BY table_schema, table_name, ordinal_position",
                (schemas,),
            )
            tables: Dict[Tuple[str, str], List[Tuple[str, str]]] = {}
            for r in cur.fetchall():
                name = r["table_name"]
                if name.startswith(("stg_", "agentrt_")) or name in ("alembic_version", "dq_audit_log"):
                    continue
                tables.setdefault((r["table_schema"], name), []).append((r["column_name"], r["data_type"]))
            notes = _dictionary_notes(src, schemas)
            for i, ((sch, tbl), cols) in enumerate(sorted(tables.items())):
                if i >= MAX_TABLES:
                    lines.append(f"-- ({MAX_TABLES}-table limit reached; narrow the schema)")
                    break
                samples: Dict[str, List[str]] = {c: [] for c, _ in cols}
                try:
                    cur.execute(f'SELECT * FROM "{sch}"."{tbl}" LIMIT 3')
                    for row in cur.fetchall():
                        for col, val in row.items():
                            if val is not None and col in samples and len(samples[col]) < 2:
                                text = str(jsonable(val))[:30]
                                if text not in samples[col]:
                                    samples[col].append(text)
                except psycopg2.Error:
                    conn.rollback()
                try:  # the AI never sees raw sample values of sensitive columns
                    from privacy import mask_rows
                    for col in list(samples):
                        samples[col] = [str(v) for v in
                                        (r[0] for r in mask_rows([col], [[x] for x in samples[col]], audience="ai"))]
                except Exception:
                    samples = {c: [] for c in samples}
                info = notes.get((sch, tbl)) or {}
                parts = []
                for col, typ in cols:
                    part = f"{col} {typ}"
                    if samples.get(col):
                        part += " e.g. " + " | ".join(repr(s) for s in samples[col])
                    part += _column_note((info.get("columns") or {}).get(col) or {})
                    parts.append(part)
                head = f"TABLE {sch}.{tbl}:"
                if info.get("description"):
                    head += f"  -- {str(info['description'])[:200]}"
                if info.get("grain"):
                    head += f" (one row per {str(info['grain']).replace('one row per ', '')[:80]})"
                lines.append(head + "\n  " + "\n  ".join(parts))
    return "\n".join(lines) if lines else "-- no tables found"


async def schema_text(src: Dict[str, Any]) -> str:
    key = (str(src["conn"]), ",".join(src["schemas"]))
    hit = _schema_cache.get(key)
    if hit and time.monotonic() - hit[0] < SCHEMA_CACHE_S:
        return hit[1]
    text = await asyncio.to_thread(_schema_text_sync, src)
    _schema_cache[key] = (time.monotonic(), text)
    return text


def clear_cache() -> None:
    _schema_cache.clear()


# --------------------------------------------------------------- execution
def _explain_sync(src: Dict[str, Any], sql: str) -> Optional[str]:
    try:
        with _connect(src) as conn:
            with conn.cursor() as cur:
                cur.execute(f"EXPLAIN {sql}")
        return None
    except psycopg2.Error as exc:
        return (exc.pgerror or str(exc)).strip()[:800]


async def explain(src: Dict[str, Any], sql: str) -> Optional[str]:
    return await asyncio.to_thread(_explain_sync, src, sql)


def _execute_sync(src: Dict[str, Any], sql: str, max_rows: int) -> Dict[str, Any]:
    with _connect(src) as conn:
        with conn.cursor() as cur:
            cur.execute(sql)
            columns = [d[0] for d in cur.description] if cur.description else []
            rows = cur.fetchmany(max_rows + 1)
    truncated = len(rows) > max_rows
    rows = rows[:max_rows]
    return {"columns": columns, "rows": [[jsonable(v) for v in r] for r in rows],
            "row_count": len(rows), "truncated": truncated}


async def execute(src: Dict[str, Any], sql: str) -> Dict[str, Any]:
    return await asyncio.to_thread(_execute_sync, src, sql, settings.max_rows)


def ping(src: Dict[str, Any]) -> float:
    started = time.monotonic()
    with _connect(src) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT 1")
    return round((time.monotonic() - started) * 1000, 1)

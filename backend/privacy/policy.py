"""Masking policies and user roles, stored next to the agent tables (PG_* database).

  privacy_policies  one row per sensitive column: category, level, method, status
                    status: pending (detected, waiting for approval) | active | rejected | off
  privacy_roles     user -> admin | analyst. Without a row, a workspace owner is admin.

Active policies are cached for 30 seconds; every enforcement point reads the cache.
"""
from __future__ import annotations

import json
import threading
import time
import uuid
from typing import Any, Dict, List, Optional

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS public.privacy_policies (
    id uuid PRIMARY KEY,
    workspace_id varchar,
    connector_id varchar NOT NULL,
    schema_name varchar,
    table_name varchar NOT NULL,
    column_name varchar NOT NULL,
    category varchar NOT NULL,
    level varchar NOT NULL,
    method varchar NOT NULL,
    mask_at_load boolean NOT NULL DEFAULT false,
    status varchar NOT NULL DEFAULT 'pending',
    detected_by varchar,
    match_ratio real,
    approved_by varchar,
    created_at timestamp DEFAULT NOW(),
    updated_at timestamp DEFAULT NOW(),
    UNIQUE (connector_id, schema_name, table_name, column_name)
);
CREATE TABLE IF NOT EXISTS public.privacy_roles (
    user_id varchar PRIMARY KEY,
    role varchar NOT NULL,
    updated_at timestamp DEFAULT NOW()
);
"""

ROLES = ("admin", "developer", "management", "compliance", "analyst")  # developer: builds pipelines (ETL, Exchange, Migration), sees data masked like analyst; management: whole-business assistant; compliance: may reveal encrypted values; both see data like analyst
_ready = False
_lock = threading.Lock()
_cache: Dict[str, Any] = {"at": 0.0, "policies": []}
CACHE_S = 30


def _store():
    from agent_engine.store import store  # shared psycopg2 pool on the PG_* database
    return store


def ensure_tables() -> None:
    global _ready
    if _ready:
        return
    with _lock:
        if _ready:
            return
        with _store().cursor() as cur:
            cur.execute(SCHEMA_SQL)
        _ready = True


def invalidate() -> None:
    _cache["at"] = 0.0


def active_policies() -> List[Dict[str, Any]]:
    """All active policies (cached). Never raises: masking must not break the app."""
    if time.monotonic() - _cache["at"] < CACHE_S:
        return _cache["policies"]
    try:
        ensure_tables()
        with _store().cursor() as cur:
            cur.execute("SELECT * FROM public.privacy_policies WHERE status='active'")
            rows = [dict(r) for r in cur.fetchall()]
        _cache.update(at=time.monotonic(), policies=rows)
    except Exception as exc:
        print(f"[Privacy] could not load policies: {exc}")
    return _cache["policies"]


def by_column_name() -> Dict[str, Dict[str, Any]]:
    """lower(column_name) -> the strictest active policy with that name, across all sources.
    Warehouse columns usually keep the source column's name, so this follows data downstream."""
    out: Dict[str, Dict[str, Any]] = {}
    from .detect import LEVEL_ORDER
    for p in active_policies():
        key = p["column_name"].lower()
        if key not in out or LEVEL_ORDER[p["level"]] > LEVEL_ORDER[out[key]["level"]]:
            out[key] = p
    return out


def for_table(connector_id: str, table: str) -> Dict[str, Dict[str, Any]]:
    return {p["column_name"]: p for p in active_policies()
            if p["connector_id"] == connector_id and p["table_name"] == table}


def upsert_detected(workspace_id: Optional[str], connector_id: str, schema: Optional[str], table: str,
                    column: str, suggestion: Dict[str, Any]) -> Dict[str, Any]:
    """Record a detection as pending. Never downgrades a policy you already decided on."""
    ensure_tables()
    with _store().cursor() as cur:
        cur.execute(
            """
            INSERT INTO public.privacy_policies (id, workspace_id, connector_id, schema_name, table_name,
                column_name, category, level, method, mask_at_load, status, detected_by, match_ratio)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'pending',%s,%s)
            ON CONFLICT (connector_id, schema_name, table_name, column_name) DO UPDATE
               SET match_ratio = EXCLUDED.match_ratio, detected_by = EXCLUDED.detected_by, updated_at = NOW()
            RETURNING *
            """,
            (str(uuid.uuid4()), workspace_id, connector_id, schema or "", table, column,
             suggestion["category"], suggestion["level"], suggestion["method"],
             suggestion["level"] == "restricted", suggestion["by"], suggestion["match_ratio"]),
        )
        return dict(cur.fetchone())


def list_policies(connector_id: Optional[str] = None, status: Optional[str] = None,
                  workspace_id: Optional[str] = None) -> List[Dict[str, Any]]:
    ensure_tables()
    where, args = [], []
    if connector_id:
        where.append("connector_id=%s"); args.append(connector_id)
    if status:
        where.append("status = ANY(%s)"); args.append(status.split(","))
    if workspace_id:
        where.append("(workspace_id=%s OR workspace_id IS NULL)"); args.append(workspace_id)
    sql = "SELECT * FROM public.privacy_policies"
    if where:
        sql += " WHERE " + " AND ".join(where)
    with _store().cursor() as cur:
        cur.execute(sql + " ORDER BY table_name, column_name", args)
        return [_json(r) for r in cur.fetchall()]


def update_policy(policy_id: str, by: str, **fields: Any) -> Optional[Dict[str, Any]]:
    allowed = {"level", "method", "status", "mask_at_load", "category"}
    if fields.get("method") == "encrypt":
        fields["mask_at_load"] = True  # encryption happens while loading; the warehouse never holds the raw value
    sets, args = [], []
    for key, value in fields.items():
        if key in allowed and value is not None:
            sets.append(f"{key}=%s"); args.append(value)
    if not sets:
        return None
    sets += ["approved_by=%s", "updated_at=NOW()"]
    args += [by, policy_id]
    ensure_tables()
    with _store().cursor() as cur:
        cur.execute(f"UPDATE public.privacy_policies SET {', '.join(sets)} WHERE id=%s RETURNING *", args)
        row = cur.fetchone()
    invalidate()
    return _json(row) if row else None


def set_status_for_ids(ids: List[str], status: str, by: str) -> int:
    if not ids:
        return 0
    ensure_tables()
    with _store().cursor() as cur:
        cur.execute("UPDATE public.privacy_policies SET status=%s, approved_by=%s, updated_at=NOW() "
                    "WHERE id = ANY(%s::uuid[]) AND status='pending'", (status, by, ids))
        n = cur.rowcount
    invalidate()
    return n


def _json(row: Any) -> Dict[str, Any]:
    out = {}
    for k, v in dict(row).items():
        out[k] = v.isoformat() if hasattr(v, "isoformat") else (str(v) if isinstance(v, uuid.UUID) else v)
    return out


# ------------------------------------------------------------------ roles
def role_of(user: Any) -> str:
    """admin sees Confidential values; analyst sees them masked. Restricted is masked for everyone."""
    user_id = str(getattr(user, "id", "") or (user.get("id") if isinstance(user, dict) else "") or "")
    if not user_id:
        return "analyst"
    try:
        ensure_tables()
        with _store().cursor() as cur:
            cur.execute("SELECT role FROM public.privacy_roles WHERE user_id=%s", (user_id,))
            row = cur.fetchone()
        if row:
            return row["role"]
        with _store().app_cursor() as cur:
            cur.execute("SELECT 1 FROM public.workspaces WHERE owner_id=%s LIMIT 1", (user_id,))
            return "admin" if cur.fetchone() else "analyst"
    except Exception:
        return "analyst"  # fail closed


def set_role(user_id: str, role: str) -> None:
    if role not in ROLES:
        raise ValueError(f"role must be one of {ROLES}")
    ensure_tables()
    with _store().cursor() as cur:
        cur.execute("INSERT INTO public.privacy_roles (user_id, role) VALUES (%s,%s) "
                    "ON CONFLICT (user_id) DO UPDATE SET role=EXCLUDED.role, updated_at=NOW()", (user_id, role))


def list_roles() -> List[Dict[str, Any]]:
    ensure_tables()
    with _store().cursor() as cur:
        cur.execute("SELECT user_id, role FROM public.privacy_roles ORDER BY user_id")
        return [dict(r) for r in cur.fetchall()]


def summary(rows: List[Dict[str, Any]]) -> str:
    return json.dumps([{k: r.get(k) for k in ("table_name", "column_name", "category", "level", "method")}
                       for r in rows], default=str)

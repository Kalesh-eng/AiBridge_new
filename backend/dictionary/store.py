"""Dictionary tables (PG_* database, next to the agent tables).

  dd_tables      one row per table: role, entity, business name, description, grain, row count
  dd_columns     one row per column: type, meaning, role, statistics, description, valid values, links
  dd_value_maps  raw value -> standard value per category column (proposed | approved | rejected)

Human edits are recorded in `edited` (a list of field names) and never overwritten by a rebuild.
"""
from __future__ import annotations

import json
import threading
import uuid
from typing import Any, Dict, Iterable, List, Optional

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS public.dd_tables (
    id uuid PRIMARY KEY, workspace_id varchar, connector_id varchar NOT NULL, schema_name varchar NOT NULL,
    table_name varchar NOT NULL, business_name varchar, description text, table_role varchar, entity varchar,
    grain text, primary_key jsonb DEFAULT '[]', row_count bigint, profiled_rows bigint, notes jsonb DEFAULT '[]',
    edited jsonb DEFAULT '[]', status varchar DEFAULT 'draft', profiled_at timestamp, described_at timestamp,
    updated_at timestamp DEFAULT NOW(), UNIQUE (connector_id, schema_name, table_name));
CREATE TABLE IF NOT EXISTS public.dd_columns (
    id uuid PRIMARY KEY, table_id uuid NOT NULL REFERENCES public.dd_tables(id) ON DELETE CASCADE,
    workspace_id varchar, connector_id varchar NOT NULL, schema_name varchar NOT NULL, table_name varchar NOT NULL,
    column_name varchar NOT NULL, ordinal integer, data_type varchar, kind varchar, nullable boolean,
    business_name varchar, description text, semantic_type varchar, column_role varchar, privacy_category varchar,
    references_table varchar, references_column varchar,
    non_null bigint, nulls bigint, distinct_count bigint, min_value text, max_value text, avg_length real,
    top_values jsonb DEFAULT '[]', values_complete boolean DEFAULT false, samples jsonb DEFAULT '[]',
    notes jsonb DEFAULT '[]', valid_values jsonb, values_status varchar DEFAULT 'none',
    edited jsonb DEFAULT '[]', profiled_at timestamp, updated_at timestamp DEFAULT NOW(),
    UNIQUE (table_id, column_name));
CREATE INDEX IF NOT EXISTS dd_columns_src ON public.dd_columns (connector_id, schema_name, table_name);
CREATE TABLE IF NOT EXISTS public.dd_value_maps (
    id uuid PRIMARY KEY, workspace_id varchar, connector_id varchar NOT NULL, schema_name varchar NOT NULL,
    table_name varchar NOT NULL, column_name varchar NOT NULL, raw_value text NOT NULL, canonical_value text NOT NULL,
    method varchar, confidence real, rows_affected bigint, status varchar NOT NULL DEFAULT 'proposed',
    decided_by varchar, created_at timestamp DEFAULT NOW(), updated_at timestamp DEFAULT NOW(),
    UNIQUE (connector_id, schema_name, table_name, column_name, raw_value));
"""

TABLE_EDITABLE = ("business_name", "description", "table_role", "entity", "grain")
COLUMN_EDITABLE = ("business_name", "description", "semantic_type", "column_role", "references_table",
                   "references_column", "valid_values")

_ready = False
_lock = threading.Lock()


def _store():
    from agent_engine.store import store
    return store


def ensure_tables() -> None:
    global _ready
    if _ready:
        return
    with _lock:
        if not _ready:
            with _store().cursor() as cur:
                cur.execute(SCHEMA_SQL)
            _ready = True


def _out(row: Any) -> Dict[str, Any]:
    d: Dict[str, Any] = {}
    for k, v in dict(row).items():
        if hasattr(v, "isoformat"):
            v = v.isoformat()
        elif isinstance(v, uuid.UUID):
            v = str(v)
        d[k] = v
    return d


def _j(v: Any) -> str:
    return json.dumps(v, default=str)


def _changed(cur) -> None:
    try:  # Sarah re-reads the schema (with dictionary notes) on her next question
        from agent_engine import data_access
        data_access.clear_cache()
    except Exception:
        pass


# ------------------------------------------------------------------ write
def save_table(workspace_id: Optional[str], connector_id: str, schema: str, t: Dict[str, Any]) -> str:
    """Upsert a profiled + classified table and its columns. Human-edited fields stay as they are."""
    ensure_tables()
    with _store().cursor() as cur:
        cur.execute("SELECT id, edited FROM public.dd_tables WHERE connector_id=%s AND schema_name=%s AND table_name=%s",
                    (connector_id, schema, t["table"]))
        row = cur.fetchone()
        table_id = str(row["id"]) if row else str(uuid.uuid4())
        edited = set(row["edited"] or []) if row else set()
        fields = {"table_role": t.get("table_role"), "entity": t.get("entity"),
                  "primary_key": _j(t.get("primary_key") or []), "row_count": t.get("row_count"),
                  "profiled_rows": t.get("profiled_rows"), "notes": _j(t.get("notes") or [])}
        if row:
            sets = {k: v for k, v in fields.items() if k not in edited}
            cur.execute("UPDATE public.dd_tables SET " + ", ".join(f"{k}=%s" for k in sets)
                        + ", profiled_at=NOW(), updated_at=NOW() WHERE id=%s", (*sets.values(), table_id))
        else:
            cur.execute("INSERT INTO public.dd_tables (id, workspace_id, connector_id, schema_name, table_name, "
                        + ", ".join(fields) + ", profiled_at) VALUES (%s,%s,%s,%s,%s,"
                        + ",".join(["%s"] * len(fields)) + ", NOW())",
                        (table_id, workspace_id, connector_id, schema, t["table"], *fields.values()))
        seen = []
        for c in t.get("columns") or []:
            seen.append(c["name"])
            _save_column(cur, table_id, workspace_id, connector_id, schema, t["table"], c)
        if seen:  # columns dropped from the source leave the dictionary
            cur.execute("DELETE FROM public.dd_columns WHERE table_id=%s AND NOT (column_name = ANY(%s))",
                        (table_id, seen))
        _changed(cur)
    return table_id


def _save_column(cur, table_id: str, workspace_id: Optional[str], connector_id: str, schema: str, table: str,
                 c: Dict[str, Any]) -> None:
    cur.execute("SELECT id, edited FROM public.dd_columns WHERE table_id=%s AND column_name=%s", (table_id, c["name"]))
    row = cur.fetchone()
    edited = set(row["edited"] or []) if row else set()
    fields = {
        "ordinal": c.get("ordinal"), "data_type": c.get("data_type"), "kind": c.get("kind"),
        "nullable": c.get("nullable"), "semantic_type": c.get("semantic_type"), "column_role": c.get("column_role"),
        "privacy_category": c.get("privacy_category"),
        "references_table": c.get("references_table"), "references_column": c.get("references_column"),
        "non_null": c.get("non_null"), "nulls": c.get("nulls"), "distinct_count": c.get("distinct"),
        "min_value": c.get("min"), "max_value": c.get("max"), "avg_length": c.get("avg_length"),
        "top_values": _j((c.get("top_values") or [])[:200]), "values_complete": bool(c.get("values_complete")),
        "samples": _j(c.get("samples") or []), "notes": _j(c.get("notes") or []),
    }
    if "valid_values" in c:
        fields["valid_values"] = _j(c["valid_values"]) if c["valid_values"] is not None else None
        fields["values_status"] = c.get("values_status") or "proposed"
    if row:
        sets = {k: v for k, v in fields.items() if k not in edited
                and not (k == "values_status" and "valid_values" in edited)}
        cur.execute("UPDATE public.dd_columns SET " + ", ".join(f"{k}=%s" for k in sets)
                    + ", profiled_at=NOW(), updated_at=NOW() WHERE id=%s", (*sets.values(), row["id"]))
    else:
        cur.execute("INSERT INTO public.dd_columns (id, table_id, workspace_id, connector_id, schema_name, table_name, "
                    "column_name, " + ", ".join(fields) + ", profiled_at) VALUES (%s,%s,%s,%s,%s,%s,%s,"
                    + ",".join(["%s"] * len(fields)) + ", NOW())",
                    (str(uuid.uuid4()), table_id, workspace_id, connector_id, schema, table, c["name"], *fields.values()))


def save_descriptions(table_id: str, desc: Dict[str, Any]) -> None:
    """AI-written text; skipped for anything a person has edited."""
    ensure_tables()
    with _store().cursor() as cur:
        cur.execute("SELECT edited FROM public.dd_tables WHERE id=%s", (table_id,))
        row = cur.fetchone()
        if not row:
            return
        edited = set(row["edited"] or [])
        sets = {k: desc[k] for k in ("business_name", "description", "entity", "grain")
                if desc.get(k) and k not in edited}
        if sets:
            cur.execute("UPDATE public.dd_tables SET " + ", ".join(f"{k}=%s" for k in sets)
                        + ", described_at=NOW(), updated_at=NOW() WHERE id=%s", (*sets.values(), table_id))
        for c in desc.get("columns") or []:
            if not c.get("name"):
                continue
            cur.execute("SELECT id, edited FROM public.dd_columns WHERE table_id=%s AND column_name=%s",
                        (table_id, c["name"]))
            crow = cur.fetchone()
            if not crow:
                continue
            cedited = set(crow["edited"] or [])
            csets = {k: str(c[k])[:2000] for k in ("business_name", "description") if c.get(k) and k not in cedited}
            if csets:
                cur.execute("UPDATE public.dd_columns SET " + ", ".join(f"{k}=%s" for k in csets)
                            + ", updated_at=NOW() WHERE id=%s", (*csets.values(), crow["id"]))
        _changed(cur)


def save_value_maps(workspace_id: Optional[str], connector_id: str, schema: str, table: str, column: str,
                    maps: Iterable[Dict[str, Any]], auto_approve_case: bool = False) -> List[Dict[str, Any]]:
    """Record proposals. A decision already made (approved/rejected) is never reopened."""
    ensure_tables()
    out: List[Dict[str, Any]] = []
    with _store().cursor() as cur:
        for m in maps:
            status = "approved" if auto_approve_case and m["method"] in ("case", "spacing") else "proposed"
            cur.execute(
                """
                INSERT INTO public.dd_value_maps (id, workspace_id, connector_id, schema_name, table_name, column_name,
                    raw_value, canonical_value, method, confidence, rows_affected, status, decided_by)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT (connector_id, schema_name, table_name, column_name, raw_value) DO UPDATE
                   SET rows_affected = EXCLUDED.rows_affected,
                       canonical_value = CASE WHEN dd_value_maps.status = 'proposed'
                                              THEN EXCLUDED.canonical_value ELSE dd_value_maps.canonical_value END,
                       method = CASE WHEN dd_value_maps.status = 'proposed'
                                     THEN EXCLUDED.method ELSE dd_value_maps.method END,
                       confidence = CASE WHEN dd_value_maps.status = 'proposed'
                                         THEN EXCLUDED.confidence ELSE dd_value_maps.confidence END,
                       updated_at = NOW()
                RETURNING *
                """,
                (str(uuid.uuid4()), workspace_id, connector_id, schema, table, column, m["raw_value"],
                 m["canonical_value"], m["method"], m.get("confidence"), m.get("rows"), status,
                 "auto" if status == "approved" else None))
            out.append(_out(cur.fetchone()))
    return out


def set_map_status(ids: List[str], status: str, by: str) -> int:
    if not ids:
        return 0
    ensure_tables()
    with _store().cursor() as cur:
        cur.execute("UPDATE public.dd_value_maps SET status=%s, decided_by=%s, updated_at=NOW() "
                    "WHERE id = ANY(%s::uuid[]) RETURNING connector_id, schema_name, table_name, column_name",
                    (status, by, ids))
        rows = cur.fetchall()
        touched = {(r["connector_id"], r["schema_name"], r["table_name"], r["column_name"]) for r in rows}
        for connector_id, schema, table, column in touched:
            _refresh_valid_values(cur, connector_id, schema, table, column, approve=status == "approved")
        _changed(cur)
        return len(rows)


def _refresh_valid_values(cur, connector_id: str, schema: str, table: str, column: str, approve: bool) -> None:
    """Valid values = the column's values minus everything mapped to another value."""
    cur.execute("SELECT id, top_values, valid_values, values_status, edited FROM public.dd_columns "
                "WHERE connector_id=%s AND schema_name=%s AND table_name=%s AND column_name=%s",
                (connector_id, schema, table, column))
    col = cur.fetchone()
    if not col or "valid_values" in (col["edited"] or []):
        return
    cur.execute("SELECT raw_value, canonical_value, status FROM public.dd_value_maps WHERE connector_id=%s "
                "AND schema_name=%s AND table_name=%s AND column_name=%s",
                (connector_id, schema, table, column))
    maps = cur.fetchall()
    mapped_away = {m["raw_value"] for m in maps if m["status"] != "rejected"}
    values = [t["value"] for t in (col["top_values"] or []) if t.get("value") is not None]
    valid = sorted({v for v in values if v not in mapped_away} | {m["canonical_value"] for m in maps
                                                                     if m["status"] != "rejected"})
    pending = any(m["status"] == "proposed" for m in maps)
    status = "approved" if (approve and not pending) else ("proposed" if pending else col["values_status"])
    cur.execute("UPDATE public.dd_columns SET valid_values=%s, values_status=%s, updated_at=NOW() WHERE id=%s",
                (_j(valid), status, col["id"]))


def refresh_valid_values(connector_id: str, schema: str, table: str, column: str) -> None:
    ensure_tables()
    with _store().cursor() as cur:
        _refresh_valid_values(cur, connector_id, schema, table, column, approve=False)


def update_map(map_id: str, by: str, canonical_value: Optional[str] = None, status: Optional[str] = None
               ) -> Optional[Dict[str, Any]]:
    ensure_tables()
    with _store().cursor() as cur:
        sets, args = [], []
        if canonical_value is not None:
            sets.append("canonical_value=%s"); args.append(canonical_value)
            sets.append("method='manual'")
        if status:
            sets.append("status=%s"); args.append(status)
        sets.append("decided_by=%s"); args.append(by)
        cur.execute("UPDATE public.dd_value_maps SET " + ", ".join(sets) + ", updated_at=NOW() WHERE id=%s RETURNING *",
                    (*args, map_id))
        row = cur.fetchone()
        if row:
            _refresh_valid_values(cur, row["connector_id"], row["schema_name"], row["table_name"], row["column_name"],
                                  approve=row["status"] == "approved")
            _changed(cur)
        return _out(row) if row else None


def edit(kind: str, item_id: str, values: Dict[str, Any], by: str) -> Optional[Dict[str, Any]]:
    """A person's edit to a table or column; the fields are marked so rebuilds keep them."""
    ensure_tables()
    allowed = TABLE_EDITABLE if kind == "table" else COLUMN_EDITABLE
    table = "dd_tables" if kind == "table" else "dd_columns"
    vals = {k: v for k, v in values.items() if k in allowed and v is not None}
    if not vals:
        return get_item(kind, item_id)
    with _store().cursor() as cur:
        cur.execute(f"SELECT edited FROM public.{table} WHERE id=%s", (item_id,))
        row = cur.fetchone()
        if not row:
            return None
        edited = sorted(set(row["edited"] or []) | set(vals))
        args = [(_j(v) if k == "valid_values" else v) for k, v in vals.items()]
        extra = ", values_status='approved'" if "valid_values" in vals else ""
        cur.execute(f"UPDATE public.{table} SET " + ", ".join(f"{k}=%s" for k in vals)
                    + f", edited=%s{extra}, updated_at=NOW() WHERE id=%s RETURNING *", (*args, _j(edited), item_id))
        _changed(cur)
        return _out(cur.fetchone())


# ------------------------------------------------------------------- read
def get_item(kind: str, item_id: str) -> Optional[Dict[str, Any]]:
    ensure_tables()
    with _store().cursor() as cur:
        cur.execute(f"SELECT * FROM public.{'dd_tables' if kind == 'table' else 'dd_columns'} WHERE id=%s", (item_id,))
        row = cur.fetchone()
    return _out(row) if row else None


def sources(workspace_id: Optional[str] = None) -> List[Dict[str, Any]]:
    ensure_tables()
    with _store().cursor() as cur:
        cur.execute(
            "SELECT t.connector_id, t.schema_name, COUNT(DISTINCT t.id) AS tables, MAX(t.profiled_at) AS profiled_at, "
            "COUNT(c.id) AS columns, COUNT(c.id) FILTER (WHERE c.description IS NOT NULL) AS described, "
            "(SELECT COUNT(*) FROM public.dd_value_maps m WHERE m.connector_id=t.connector_id "
            " AND m.schema_name=t.schema_name AND m.status='proposed') AS pending_fixes "
            "FROM public.dd_tables t LEFT JOIN public.dd_columns c ON c.table_id=t.id "
            + ("WHERE t.workspace_id=%s OR t.workspace_id IS NULL " if workspace_id else "")
            + "GROUP BY t.connector_id, t.schema_name ORDER BY MAX(t.profiled_at) DESC",
            (workspace_id,) if workspace_id else ())
        return [_out(r) for r in cur.fetchall()]


def dictionary(connector_id: str, schema: Optional[str] = None, table: Optional[str] = None) -> List[Dict[str, Any]]:
    ensure_tables()
    where, args = ["connector_id=%s"], [connector_id]
    if schema:
        where.append("schema_name=%s"); args.append(schema)
    if table:
        where.append("table_name=%s"); args.append(table)
    with _store().cursor() as cur:
        cur.execute("SELECT * FROM public.dd_tables WHERE " + " AND ".join(where) + " ORDER BY schema_name, table_name",
                    args)
        tables = [_out(r) for r in cur.fetchall()]
        if not tables:
            return []
        cur.execute("SELECT * FROM public.dd_columns WHERE table_id = ANY(%s::uuid[]) ORDER BY ordinal",
                    ([t["id"] for t in tables],))
        cols: Dict[str, List[Dict[str, Any]]] = {}
        for r in cur.fetchall():
            cols.setdefault(str(r["table_id"]), []).append(_out(r))
    for t in tables:
        t["columns"] = cols.get(t["id"], [])
    return tables


def value_maps(connector_id: Optional[str] = None, schema: Optional[str] = None, status: Optional[str] = None,
               ids: Optional[List[str]] = None, tables: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    ensure_tables()
    where, args = [], []
    if connector_id:
        where.append("connector_id=%s"); args.append(connector_id)
    if schema:
        where.append("schema_name=%s"); args.append(schema)
    if status:
        where.append("status = ANY(%s)"); args.append(status.split(","))
    if ids:
        where.append("id = ANY(%s::uuid[])"); args.append(ids)
    if tables:
        where.append("table_name = ANY(%s)"); args.append(list(tables))
    sql = "SELECT * FROM public.dd_value_maps" + (" WHERE " + " AND ".join(where) if where else "")
    with _store().cursor() as cur:
        cur.execute(sql + " ORDER BY table_name, column_name, canonical_value, raw_value", args)
        return [_out(r) for r in cur.fetchall()]


def annotations(connector_id: str, schemas: List[str]) -> Dict[tuple, Dict[str, Any]]:
    """For Sarah's schema prompt: {(schema, table): {"description", "columns": {col: {...}}}}."""
    try:
        ensure_tables()
        with _store().cursor() as cur:
            cur.execute("SELECT t.schema_name, t.table_name, t.description AS tdesc, t.grain, c.column_name, "
                        "c.description, c.semantic_type, c.valid_values, c.values_status, c.notes, "
                        "c.references_table, c.references_column "
                        "FROM public.dd_tables t JOIN public.dd_columns c ON c.table_id=t.id "
                        "WHERE t.connector_id=%s" + (" AND t.schema_name = ANY(%s)" if schemas else ""),
                        (connector_id, schemas) if schemas else (connector_id,))
            rows = cur.fetchall()
            cur.execute("SELECT schema_name, table_name, column_name, raw_value, canonical_value FROM public.dd_value_maps "
                        "WHERE connector_id=%s AND status <> 'rejected'", (connector_id,))
            maps = cur.fetchall()
    except Exception:
        return {}
    out: Dict[tuple, Dict[str, Any]] = {}
    for r in rows:
        t = out.setdefault((r["schema_name"], r["table_name"]),
                           {"description": r["tdesc"], "grain": r["grain"], "columns": {}})
        t["columns"][r["column_name"]] = {k: r[k] for k in ("description", "semantic_type", "valid_values",
                                                            "values_status", "notes", "references_table",
                                                            "references_column")}
    for m in maps:
        t = out.get((m["schema_name"], m["table_name"]))
        if t and m["column_name"] in t["columns"]:
            t["columns"][m["column_name"]].setdefault("variants", {})[m["raw_value"]] = m["canonical_value"]
    return out

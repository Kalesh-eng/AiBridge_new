"""Column statistics straight from the source, read-only.

PostgreSQL/Redshift and DuckDB are profiled with SQL (counts and distinct values are exact
for the first DICT_PROFILE_ROWS rows). Any other database goes through universal_connector
and is profiled in Python on a sample.

Result per table:
  {"table", "row_count", "profiled_rows", "columns": [
      {"name", "ordinal", "data_type", "kind", "nullable", "non_null", "nulls", "distinct",
       "min", "max", "avg_length", "top_values": [{"value", "count"}], "values_complete", "samples"}]}
"""
from __future__ import annotations

import datetime as dt
import decimal
from collections import Counter
from contextlib import closing
from typing import Any, Callable, Dict, List, Optional, Sequence

from . import config

TOP_N = 10
COLUMN_CHUNK = 80


# ------------------------------------------------------------------ types
def type_kind(data_type: str) -> str:
    t = (data_type or "").lower()
    if "bool" in t:
        return "bool"
    if "timestamp" in t or "datetime" in t:
        return "datetime"
    if t == "date":
        return "date"
    if t.startswith("time") or t == "interval":
        return "time"
    if any(k in t for k in ("json", "xml", "array", "[]", "struct", "map", "list")):
        return "json"
    if "uuid" in t:
        return "uuid"
    if any(k in t for k in ("bytea", "blob", "binary")):
        return "binary"
    if any(k in t for k in ("int", "numeric", "decimal", "real", "double", "float", "money", "number")):
        return "number"
    if any(k in t for k in ("char", "text", "string", "name", "enum")):
        return "text"
    return "other"


ORDERABLE = {"number", "date", "datetime", "time", "text"}


def _text(v: Any) -> Optional[str]:
    if v is None:
        return None
    if isinstance(v, (dt.datetime, dt.date, dt.time)):
        return v.isoformat()
    if isinstance(v, decimal.Decimal):
        return format(v.normalize(), "f") if v == v.to_integral() else str(v)
    if isinstance(v, (bytes, bytearray, memoryview)):
        return f"<{len(bytes(v))} bytes>"
    return str(v)


# ------------------------------------------------------- SQL sources
class _SQL:
    """Tiny adapter: the same SQL runs on PostgreSQL and DuckDB; only placeholders differ."""

    def __init__(self, kind: str, conn: Any):
        self.kind, self.conn = kind, conn
        self.ph = "%s" if kind == "pg" else "?"

    def rows(self, sql: str, args: Sequence[Any] = ()) -> List[tuple]:
        if self.kind == "pg":
            with self.conn.cursor() as cur:
                cur.execute(sql, tuple(args))
                return cur.fetchall()
        return self.conn.execute(sql, list(args)).fetchall()

    def rollback(self) -> None:
        if self.kind == "pg":
            self.conn.rollback()


def _q(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def _connect_sql(c: Dict[str, Any]):
    ctype = (c.get("connector_type") or "postgres").lower()
    if ctype in ("postgres", "postgresql", "redshift"):
        import psycopg2

        conn = psycopg2.connect(host=c.get("host") or "localhost", port=c.get("port") or 5432,
                                dbname=c.get("database_name"), user=c.get("username"),
                                password=c.get("password") or "", connect_timeout=10,
                                options="-c statement_timeout=60000 -c default_transaction_read_only=on")
        return _SQL("pg", conn)
    if ctype == "duckdb":
        import duckdb

        return _SQL("duckdb", duckdb.connect(c.get("username"), read_only=True))  # file path lives in username
    return None


def list_tables(c: Dict[str, Any], schema: str) -> List[str]:
    db = _connect_sql(c)
    if db is None:
        from universal_connector import discover_tables

        return [t["name"] for t in discover_tables(_universal_config(c, schema), schema).get("tables", [])]
    with closing(db.conn):
        return [r[0] for r in db.rows(
            f"SELECT table_name FROM information_schema.tables WHERE table_schema = {db.ph} "
            "AND table_type IN ('BASE TABLE', 'VIEW') ORDER BY table_name", (schema,))]


def profile_source(c: Dict[str, Any], schema: str, tables: Optional[List[str]] = None,
                   progress: Callable[[str], Any] = lambda _m: None) -> Dict[str, Dict[str, Any]]:
    db = _connect_sql(c)
    if db is None:
        return _profile_universal(c, schema, tables, progress)
    out: Dict[str, Dict[str, Any]] = {}
    with closing(db.conn):
        cols = db.rows(
            "SELECT table_name, column_name, data_type, is_nullable, ordinal_position "
            f"FROM information_schema.columns WHERE table_schema = {db.ph} ORDER BY table_name, ordinal_position",
            (schema,))
        by_table: Dict[str, List[tuple]] = {}
        for t, col, typ, nullable, pos in cols:
            if not tables or t in tables:
                by_table.setdefault(t, []).append((col, typ, nullable, pos))
        for i, (table, columns) in enumerate(sorted(by_table.items())[:config.MAX_TABLES]):
            progress(f"Profiling {table} ({i + 1}/{min(len(by_table), config.MAX_TABLES)})…")
            try:
                out[table] = _profile_sql_table(db, schema, table, columns)
            except Exception as exc:  # one unreadable table must not stop the build
                db.rollback()
                out[table] = {"table": table, "error": str(exc)[:300], "row_count": None, "profiled_rows": 0,
                              "columns": [_empty_col(col, typ, nullable, pos) for col, typ, nullable, pos in columns]}
    return out


def _empty_col(name: str, typ: str, nullable: Any, pos: int) -> Dict[str, Any]:
    return {"name": name, "ordinal": int(pos or 0), "data_type": typ, "kind": type_kind(typ),
            "nullable": str(nullable).upper() in ("YES", "TRUE", "1"), "non_null": 0, "nulls": 0, "distinct": 0,
            "min": None, "max": None, "avg_length": None, "top_values": [], "values_complete": False, "samples": []}


def _profile_sql_table(db: _SQL, schema: str, table: str, columns: List[tuple]) -> Dict[str, Any]:
    src = f"{_q(schema)}.{_q(table)}"
    try:
        row_count = int(db.rows(f"SELECT COUNT(*) FROM {src}")[0][0])
    except Exception:
        db.rollback()
        row_count = None
    base = f"(SELECT * FROM {src} LIMIT {int(config.PROFILE_ROWS)}) s"
    profiled = row_count if row_count is not None and row_count <= config.PROFILE_ROWS else None
    result = [_empty_col(col, typ, nullable, pos) for col, typ, nullable, pos in columns]

    for start in range(0, len(result), COLUMN_CHUNK):
        chunk = result[start:start + COLUMN_CHUNK]
        parts: List[str] = ["COUNT(*)"]
        for col in chunk:
            q = _q(col["name"])
            as_text = f"CAST({q} AS TEXT)"
            parts.append(f"COUNT({q})")
            parts.append(f"COUNT(DISTINCT {as_text})")
            if col["kind"] in ORDERABLE:
                parts += [f"CAST(MIN({q}) AS TEXT)", f"CAST(MAX({q}) AS TEXT)"]
            else:
                parts += ["NULL", "NULL"]
            parts.append(f"AVG(LENGTH({as_text}))" if col["kind"] in ("text", "other") else "NULL")
        row = db.rows(f"SELECT {', '.join(parts)} FROM {base}")[0]
        profiled = int(row[0])
        for j, col in enumerate(chunk):
            non_null, distinct, mn, mx, avg_len = row[1 + j * 5: 6 + j * 5]
            col.update(non_null=int(non_null or 0), nulls=profiled - int(non_null or 0), distinct=int(distinct or 0),
                       min=_text(mn), max=_text(mx), avg_length=float(avg_len) if avg_len is not None else None)

    for col in result:
        if not col["non_null"]:
            continue
        q = _q(col["name"])
        complete = col["distinct"] <= config.MAX_CATEGORY_VALUES
        if not complete and col["distinct"] >= max(1, col["non_null"]) * 0.9:
            limit = 0  # (nearly) unique: frequencies say nothing
        else:
            limit = config.MAX_CATEGORY_VALUES if complete else TOP_N
        if limit:
            try:
                top = db.rows(f"SELECT CAST({q} AS TEXT) AS v, COUNT(*) AS n FROM {base} WHERE {q} IS NOT NULL "
                              f"GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT {limit}")
                col["top_values"] = [{"value": v, "count": int(n)} for v, n in top]
                col["values_complete"] = complete
            except Exception:
                db.rollback()
        if col["top_values"]:
            col["samples"] = [t["value"] for t in col["top_values"][:5]]
        else:
            try:
                col["samples"] = [r[0] for r in db.rows(
                    f"SELECT DISTINCT CAST({q} AS TEXT) FROM {base} WHERE {q} IS NOT NULL LIMIT 5")]
            except Exception:
                db.rollback()
    return {"table": table, "row_count": row_count if row_count is not None else profiled,
            "profiled_rows": profiled, "columns": result}


# ------------------------------------------------------------ others
def _universal_config(c: Dict[str, Any], schema: str) -> Dict[str, Any]:
    return {"connector_type": c.get("connector_type"), "host": c.get("host"), "port": c.get("port"),
            "database": c.get("database_name"), "database_name": c.get("database_name"),
            "username": c.get("username"), "password": c.get("password"), "source_schema": schema}


def _profile_universal(c: Dict[str, Any], schema: str, tables: Optional[List[str]],
                       progress: Callable[[str], Any]) -> Dict[str, Dict[str, Any]]:
    from universal_connector import _read_table_as_dataframe

    cfg = _universal_config(c, schema)
    names = [t for t in list_tables(c, schema) if not tables or t in tables][:config.MAX_TABLES]
    out: Dict[str, Dict[str, Any]] = {}
    sample_rows = min(config.PROFILE_ROWS, 50_000)
    for i, t in enumerate(names):
        progress(f"Profiling {t} ({i + 1}/{len(names)})…")
        try:
            df = _read_table_as_dataframe(cfg, schema, t).head(sample_rows)
            cols = [profile_values(col, str(df[col].dtype), df[col].tolist(), pos + 1)
                    for pos, col in enumerate(df.columns)]
            out[t] = {"table": t, "row_count": len(df), "profiled_rows": len(df), "columns": cols,
                      "note": f"profiled on the first {len(df):,} rows"}
        except Exception as exc:
            out[t] = {"table": t, "error": str(exc)[:300], "row_count": None, "profiled_rows": 0, "columns": []}
    return out


def profile_values(name: str, data_type: str, values: List[Any], ordinal: int = 0) -> Dict[str, Any]:
    """Same statistics as the SQL profiler, computed in Python (used for non-SQL sources)."""
    kind = type_kind(data_type)
    if kind == "other" and data_type.lower() == "object":
        kind = "text"
    present = [v for v in values if v is not None and not (isinstance(v, float) and v != v)]
    texts = [_text(v) for v in present]
    counts = Counter(texts)
    col = _empty_col(name, data_type, True, ordinal)
    col["kind"] = kind
    col.update(non_null=len(present), nulls=len(values) - len(present), distinct=len(counts))
    if present and kind in ORDERABLE:
        try:
            col.update(min=_text(min(present)), max=_text(max(present)))
        except TypeError:
            pass
    if texts and kind in ("text", "other"):
        col["avg_length"] = sum(len(t) for t in texts) / len(texts)
    if counts and (len(counts) <= config.MAX_CATEGORY_VALUES or len(counts) < 0.9 * len(present)):
        complete = len(counts) <= config.MAX_CATEGORY_VALUES
        top = counts.most_common(config.MAX_CATEGORY_VALUES if complete else TOP_N)
        col["top_values"] = [{"value": v, "count": n} for v, n in top]
        col["values_complete"] = complete
    col["samples"] = [t["value"] for t in col["top_values"][:5]] or list(dict.fromkeys(texts))[:5]
    return col


# ------------------------------------------------------- relationships
def check_containment(c: Dict[str, Any], schema: str, child: str, child_col: str, parent: str,
                      parent_col: str) -> Optional[float]:
    """Share of distinct child values (first 1,000) found in parent. None if it can't be checked."""
    db = _connect_sql(c)
    if db is None:
        return None
    with closing(db.conn):
        try:
            row = db.rows(
                f"SELECT COUNT(*), COUNT(p.v) FROM (SELECT DISTINCT CAST({_q(child_col)} AS TEXT) AS v "
                f"FROM {_q(schema)}.{_q(child)} WHERE {_q(child_col)} IS NOT NULL LIMIT 1000) x "
                f"LEFT JOIN (SELECT DISTINCT CAST({_q(parent_col)} AS TEXT) AS v FROM {_q(schema)}.{_q(parent)}) p "
                "ON p.v = x.v")[0]
        except Exception:
            return None
    total, found = int(row[0] or 0), int(row[1] or 0)
    return found / total if total else None

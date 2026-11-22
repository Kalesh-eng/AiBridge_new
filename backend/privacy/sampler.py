"""Reads a sample of each table in a connector so detection can look at real values.

Supports PostgreSQL/Redshift and DuckDB (file sources such as uploaded CSVs) directly,
and any other database through universal_connector. Samples never leave the server:
they're used for pattern checks only, never sent to the AI.
"""
from __future__ import annotations

from contextlib import closing
from typing import Any, Dict, List, Optional

SAMPLE_ROWS = 500
MAX_TABLES = 60


def connector_record(connector_id: str) -> Dict[str, Any]:
    from agent_engine.store import store

    with store.app_cursor() as cur:
        cur.execute("SELECT id, workspace_id, name, connector_type, host, port, database_name, username, "
                    "password, source_schema FROM public.connectors WHERE id=%s", (connector_id,))
        row = cur.fetchone()
    if not row:
        raise ValueError(f"connector {connector_id} not found")
    return dict(row)


def sample_tables(c: Dict[str, Any], tables: Optional[List[str]] = None) -> Dict[str, Dict[str, List[Any]]]:
    """{table: {column: [values...]}} for up to MAX_TABLES tables in the connector's source schema."""
    ctype = (c.get("connector_type") or "postgres").lower()
    if ctype in ("postgres", "postgresql", "redshift"):
        return _sample_pg(c, tables)
    if ctype == "duckdb":
        return _sample_duckdb(c, tables)
    return _sample_universal(c, tables)


def _sample_pg(c: Dict[str, Any], tables: Optional[List[str]]) -> Dict[str, Dict[str, List[Any]]]:
    import psycopg2

    schema = c.get("source_schema") or "public"
    out: Dict[str, Dict[str, List[Any]]] = {}
    with closing(psycopg2.connect(host=c["host"] or "localhost", port=c["port"] or 5432,
                                  dbname=c["database_name"], user=c["username"], password=c["password"] or "",
                                  connect_timeout=10,
                                  options="-c statement_timeout=30000 -c default_transaction_read_only=on")) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT table_name FROM information_schema.tables WHERE table_schema=%s "
                        "AND table_type IN ('BASE TABLE','VIEW') ORDER BY table_name", (schema,))
            names = [r[0] for r in cur.fetchall()]
            for t in [n for n in names if not tables or n in tables][:MAX_TABLES]:
                cur.execute(f'SELECT * FROM "{schema}"."{t}" LIMIT {SAMPLE_ROWS}')
                cols = [d[0] for d in cur.description]
                rows = cur.fetchall()
                out[t] = {col: [r[i] for r in rows] for i, col in enumerate(cols)}
    return out


def _sample_duckdb(c: Dict[str, Any], tables: Optional[List[str]]) -> Dict[str, Dict[str, List[Any]]]:
    import duckdb

    path = c.get("username")  # AIBridge stores the DuckDB file path in username
    schema = c.get("source_schema") or "main"
    out: Dict[str, Dict[str, List[Any]]] = {}
    con = duckdb.connect(path, read_only=True)
    try:
        names = [r[0] for r in con.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = ? ORDER BY table_name",
            [schema]).fetchall()]
        for t in [n for n in names if not tables or n in tables][:MAX_TABLES]:
            res = con.execute(f'SELECT * FROM "{schema}"."{t}" LIMIT {SAMPLE_ROWS}')
            cols = [d[0] for d in res.description]
            rows = res.fetchall()
            out[t] = {col: [r[i] for r in rows] for i, col in enumerate(cols)}
    finally:
        con.close()
    return out


def _sample_universal(c: Dict[str, Any], tables: Optional[List[str]]) -> Dict[str, Dict[str, List[Any]]]:
    from universal_connector import _read_table_as_dataframe, discover_tables

    config = {"connector_type": c.get("connector_type"), "host": c.get("host"), "port": c.get("port"),
              "database": c.get("database_name"), "database_name": c.get("database_name"),
              "username": c.get("username"), "password": c.get("password"),
              "source_schema": c.get("source_schema") or "public"}
    schema = config["source_schema"]
    names = [t["name"] for t in discover_tables(config, schema).get("tables", [])]
    out: Dict[str, Dict[str, List[Any]]] = {}
    for t in [n for n in names if not tables or n in tables][:MAX_TABLES]:
        df = _read_table_as_dataframe(config, schema, t).head(SAMPLE_ROWS)
        out[t] = {col: df[col].tolist() for col in df.columns}
    return out

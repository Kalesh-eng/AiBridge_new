"""Hard limits for a department's questions: enforced on the SQL itself, not just asked of the AI.

  * every table the SQL reads must be in the department's scope (CTE names excepted)
  * a table with a row filter is replaced by (SELECT * FROM table WHERE <filter>) under the same alias,
    so the query can only ever see the department's rows
  * functions that can read other tables from inside a string (dblink, query_to_xml, …) are refused

Uses sqlglot to parse the SQL. Without it, queries are refused for tables with row filters (fail closed).
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Tuple


class ScopeError(Exception):
    pass


BLOCKED_FUNCTIONS = {"dblink", "dblink_exec", "query_to_xml", "query_to_xml_and_xmlschema", "table_to_xml",
                     "cursor_to_xml", "pg_read_file", "pg_read_binary_file", "lo_import", "lo_export",
                     "pg_ls_dir", "pg_stat_file", "current_setting", "set_config",
                     "pg_sleep", "pg_sleep_for", "pg_sleep_until", "pg_terminate_backend", "pg_cancel_backend",
                     "pg_advisory_lock", "pg_advisory_xact_lock", "pg_try_advisory_lock", "pg_reload_conf",
                     "pg_rotate_logfile", "lo_get", "lo_put", "lo_from_bytea", "pg_logical_emit_message"}


def _key(schema: Optional[str], table: str) -> Tuple[str, str]:
    return ((schema or "").lower(), table.lower())


def allowed_map(scope: Iterable[Dict[str, Any]]) -> Dict[Tuple[str, str], Optional[str]]:
    """{(schema, table): row_filter or None}"""
    return {_key(s["schema_name"], s["table_name"]): (s.get("row_filter") or None) for s in scope}


def check_row_filter(row_filter: str) -> None:
    """A row filter is a plain condition on the table's own columns (no subqueries, no ';')."""
    if ";" in row_filter or "--" in row_filter or "/*" in row_filter:
        raise ValueError("a row filter is one condition, e.g. product_type = 'LOAN'")
    try:
        import sqlglot
        from sqlglot import exp
    except ImportError:
        return
    try:
        tree = sqlglot.parse_one(f"SELECT 1 FROM t WHERE {row_filter}", read="postgres")
    except Exception as exc:
        raise ValueError(f"row filter isn't a valid condition: {exc}")
    where = tree.args.get("where")
    if where is None or list(where.find_all(exp.Select)) or list(where.find_all(exp.Subquery)):
        raise ValueError("a row filter can't contain a subquery")


def apply_scope(sql: str, scope: Iterable[Dict[str, Any]]) -> str:
    """Return the SQL limited to the department's scope, or raise ScopeError."""
    allowed = allowed_map(scope)
    if not allowed:
        raise ScopeError("this department has no data connected yet")
    try:
        import sqlglot
        from sqlglot import exp
    except ImportError:
        return _fallback(sql, allowed)

    try:
        statements = [t for t in sqlglot.parse(sql, read="postgres") if t is not None]
    except Exception as exc:
        raise ScopeError(f"couldn't read the SQL to check the department's limits: {exc}")
    if len(statements) != 1:
        raise ScopeError("only one query at a time")
    tree = statements[0]
    readers = tuple(c for c in (getattr(exp, n, None) for n in ("Select", "Union", "Intersect", "Except"))
                    if c is not None)
    if not isinstance(tree, readers):
        raise ScopeError("department assistants can only read data (SELECT)")
    if tree.find(exp.Lock) is not None or tree.find(exp.Into) is not None:
        raise ScopeError("department assistants can only read data (no locks or SELECT INTO)")

    for fn in tree.find_all(exp.Func):
        name = (fn.name if isinstance(fn, exp.Anonymous) else fn.sql_name()).lower()
        if name in BLOCKED_FUNCTIONS:
            raise ScopeError(f"function {name} isn't allowed")

    cte_names = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    unqualified = {}
    for (sch, tbl) in allowed:
        unqualified.setdefault(tbl, []).append(sch)

    tables = list(tree.find_all(exp.Table))
    replacements = []
    for t in tables:
        name = (t.name or "").lower()
        if not name:
            continue
        schema = (t.db or "").lower()
        if not schema and name in cte_names:
            continue
        if not schema:
            options = unqualified.get(name, [])
            if len(options) != 1:
                raise ScopeError(f"table {t.name} is outside this department's data")
            schema = options[0]
        key = (schema, name)
        if key not in allowed:
            raise ScopeError(f"{schema}.{name} is outside this department's data")
        if not (t.db or ""):
            # pin it to the department's schema; left bare, Postgres' search_path could pick another table
            t.set("db", exp.to_identifier(schema))
        row_filter = allowed[key]
        if row_filter:
            replacements.append((t, schema, name, row_filter))

    for t, schema, name, row_filter in replacements:
        alias = t.alias or t.name
        sub = sqlglot.parse_one(f'SELECT * FROM "{schema}"."{name}" WHERE {row_filter}', read="postgres")
        t.replace(exp.Subquery(this=sub, alias=exp.TableAlias(this=exp.to_identifier(alias))))
    return tree.sql(dialect="postgres")


_FROM = re.compile(r'\b(?:from|join)\s+((?:"[^"]+"|\w+)(?:\.(?:"[^"]+"|\w+))?)', re.I)


def _fallback(sql: str, allowed: Dict[Tuple[str, str], Optional[str]]) -> str:
    if any(allowed.values()):
        raise ScopeError("row filters need the sqlglot package (pip install sqlglot)")
    ctes = {m.lower() for m in re.findall(r'\b(\w+)\s+as\s*\(', sql, re.I)}
    for ref in _FROM.findall(sql):
        parts = [p.strip('"').lower() for p in ref.split(".")]
        if len(parts) == 1 and parts[0] in ctes:
            continue
        key = (parts[0], parts[1]) if len(parts) == 2 else ("", parts[0])
        if key not in allowed and not (len(parts) == 1 and any(t == parts[0] for _, t in allowed)):
            raise ScopeError(f"{ref} is outside this department's data")
    return sql


def filter_schema_text(text: str, scope: Iterable[Dict[str, Any]]) -> str:
    """Keep only the department's tables in the schema Sarah sees; note row filters; drop sample values
    of filtered tables (they may come from other departments' rows)."""
    allowed = allowed_map(scope)
    blocks = re.split(r"\n(?=TABLE )", text if text.startswith("TABLE ") else "\n" + text)
    kept: List[str] = []
    for block in blocks:
        block = block.strip("\n")
        m = re.match(r"TABLE ([^.\s]+)\.([^:\s]+):", block)
        if not m:
            continue
        key = _key(m.group(1), m.group(2))
        if key not in allowed:
            continue
        if allowed[key]:
            block = re.sub(r" e\.g\. .*?(?=  -- |$)", "", block, flags=re.M)
            first, _, rest = block.partition("\n")
            block = f"{first}  -- this department sees only rows where {allowed[key]}\n{rest}"
        kept.append(block)
    return "\n".join(kept) if kept else "-- no tables in this department's scope"

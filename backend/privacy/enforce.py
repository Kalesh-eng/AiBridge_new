"""Where masking is applied.

  1. AI boundary   guard_prompt()/restore() around every LLM call (ai_provider, llm_client,
                   messaging router) + mask_rows(audience="ai") wherever rows go into a prompt
  2. Results       mask_rows(audience="user", role=...) on query results shown to people
  3. Logs/audit    mask_record() for dq_audit_log rows; redact_line() for pipeline logs
  4. Warehouse     mask_staging() rewrites restricted columns in staging before the
                   warehouse load, so the warehouse only ever holds masked/tokenized values

Policies decide by column name (they follow the data downstream, because warehouse
columns keep the source names); a value-pattern check is the safety net for anything
not tagged (emails, phones, PAN, Aadhaar, cards in any column).

Everything here fails safe: on an unexpected error, results are masked rather than shown raw,
and prompts still go through the pattern scrub.
"""
from __future__ import annotations

import os
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from . import detect, mask, policy

ENABLED = os.getenv("PRIVACY_ENABLED", "1").lower() not in ("0", "false", "off")


# --------------------------------------------------------------- decisions
def _hidden_levels(audience: str, role: str) -> Tuple[str, ...]:
    if audience == "user" and role == "admin":
        return ("restricted",)
    return ("confidential", "restricted")


def _column_rule(column: str, policies: Dict[str, Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    name = (column or "").lower()
    if name in policies:
        return policies[name]
    # common warehouse renames: customer_email -> email, "Email" alias, etc.
    for key, p in policies.items():
        if len(key) >= 4 and (name.endswith("_" + key) or name.startswith(key + "_")):
            return p
    return None


def mask_value_safety_net(value: Any, hidden: Sequence[str]) -> Any:
    cat = detect.value_category(value)
    if cat and detect.CATEGORIES[cat]["level"] in hidden:
        return mask.apply(value, detect.CATEGORIES[cat]["method"], cat)
    return value


def mask_rows(columns: Sequence[str], rows: List[Any], audience: str = "user", role: str = "analyst") -> List[Any]:
    """Mask query results. rows: list of lists/tuples or list of dicts. Returns the same shape."""
    if not ENABLED or not rows:
        return rows
    hidden = _hidden_levels(audience, role)
    try:
        by_name = policy.by_column_name()
        rules = [(_column_rule(c, by_name) or None) for c in columns]
        rules = [r if (r and r["level"] in hidden) else None for r in rules]

        def one(value: Any, rule: Optional[Dict[str, Any]]) -> Any:
            if value is None:
                return None
            if rule:
                return mask.apply(value, rule["method"], rule["category"])
            return mask_value_safety_net(value, hidden)

        out = []
        for row in rows:
            if isinstance(row, dict):
                out.append({k: one(v, rules[columns.index(k)] if k in columns else None) for k, v in row.items()})
            else:
                out.append([one(v, rules[i] if i < len(rules) else None) for i, v in enumerate(row)])
        return out
    except Exception as exc:
        print(f"[Privacy] mask_rows fell back to full masking: {exc}")
        return [[("[MASKED]" if v is not None else None) for v in (r.values() if isinstance(r, dict) else r)]
                for r in rows]


def mask_record(record: Dict[str, Any], audience: str = "log") -> Dict[str, Any]:
    if not ENABLED or not isinstance(record, dict):
        return record
    cols = list(record.keys())
    return mask_rows(cols, [record], audience=audience)[0]


def masked_columns(columns: Sequence[str], audience: str = "user", role: str = "analyst") -> List[str]:
    """Names of the columns a policy masks for this audience (shown as a hint in the UI)."""
    if not ENABLED:
        return []
    hidden = _hidden_levels(audience, role)
    by_name = policy.by_column_name()
    return [c for c in columns if (_column_rule(c, by_name) or {}).get("level") in hidden]


# --------------------------------------------------------------- AI boundary
def guard_prompt(*texts: Optional[str]) -> Tuple[List[Optional[str]], Dict[str, str]]:
    """Scrub PII from prompt parts (e.g. system + user) with one shared placeholder map."""
    if not ENABLED:
        return list(texts), {}
    state: Dict[str, Any] = {}
    out = [mask.scrub_text(t, state)[0] if t else t for t in texts]
    return out, state.get("mapping", {})


def restore(reply: Any, mapping: Dict[str, str]) -> Any:
    return mask.restore_text(reply, mapping)


def guarded_call(fn: Callable[..., Any], prompt: str, system: Optional[str] = None, **kwargs: Any) -> Any:
    """Run fn(prompt, system...) with PII scrubbed going out and restored coming back."""
    (p, s), mapping = guard_prompt(prompt, system)
    if system is None:
        result = fn(p, **kwargs)
    else:
        result = fn(p, s, **kwargs)
    return restore(result, mapping)


# --------------------------------------------------------------------- logs
def redact_line(line: str) -> str:
    if not ENABLED or not line:
        return line
    return mask.redact_secrets(mask.redact_text(line))


# --------------------------------------------------------------- warehouse
def mask_staging(target_config: Dict[str, Any], staging_schema: str, connector_id: str,
                 source_tables: Sequence[str], log: Callable[[str], Any] = print) -> int:
    """Rewrite mask-at-load columns in staging.stg_<table> before the warehouse load.

    Tokenize/partial/redact run in Python per distinct value (one UPDATE per value),
    so even large tables need only as many statements as there are distinct sensitive values.
    """
    if not ENABLED or not connector_id:
        return 0
    rules = [p for p in policy.active_policies()
             if p["connector_id"] == connector_id and p.get("mask_at_load") and p["table_name"] in source_tables]
    if not rules:
        return 0
    ttype = (target_config.get("connector_type") or "postgres").lower()
    if ttype not in ("postgres", "postgresql", "redshift"):
        raise RuntimeError(f"masking at load supports PostgreSQL warehouses; this target is {ttype}. "
                           "Turn off 'mask at load' for its columns on the Privacy page, or use a PostgreSQL target")
    import psycopg2

    from . import crypto
    from .protect import was_protected, workspace_key

    changed = 0
    conn = psycopg2.connect(host=target_config.get("host") or "localhost", port=target_config.get("port") or 5432,
                            dbname=target_config.get("database") or target_config.get("database_name"),
                            user=target_config.get("username"), password=target_config.get("password") or "",
                            connect_timeout=10)
    try:
        with conn.cursor() as cur:
            for p in rules:
                table, col = f"stg_{p['table_name']}", p["column_name"]
                if was_protected(staging_schema, table, col):
                    continue  # encrypted/masked in memory during extraction
                cur.execute("SELECT 1 FROM information_schema.columns WHERE table_schema=%s AND table_name=%s "
                            "AND column_name=%s", (staging_schema, table, col))
                if not cur.fetchone():
                    continue
                cur.execute(f'SELECT DISTINCT "{col}" FROM "{staging_schema}"."{table}" WHERE "{col}" IS NOT NULL')
                values = [r[0] for r in cur.fetchall()]
                for v in values:
                    masked = crypto.encrypt(workspace_key(p), p["category"], v) if p["method"] == "encrypt" \
                        else mask.apply(v, p["method"], p["category"])
                    if masked == v:
                        continue
                    cur.execute(f'UPDATE "{staging_schema}"."{table}" SET "{col}" = %s WHERE "{col}" = %s',
                                (str(masked), v))
                    changed += cur.rowcount or 0
                log(f"[Privacy] 🔒 {staging_schema}.{table}.{col}: {p['category']} {p['method']} "
                    f"({len(values)} distinct values) before warehouse load")
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return changed


# --------------------------------------------------------------------- scan
def scan_connector(connector_id: str, tables: Optional[List[str]] = None) -> Dict[str, Any]:
    """Detect sensitive columns and record them as pending policies (nothing is masked yet)."""
    from .sampler import connector_record, sample_tables

    c = connector_record(connector_id)
    samples = sample_tables(c, tables)
    found: List[Dict[str, Any]] = []
    scanned_cols = 0
    for table, columns in samples.items():
        for column, values in columns.items():
            scanned_cols += 1
            suggestion = detect.classify_column(column, values)
            if suggestion:
                row = policy.upsert_detected(c.get("workspace_id"), connector_id, c.get("source_schema"),
                                             table, column, suggestion)
                row.update(label=suggestion["label"])
                found.append(policy._json(row))
    return {"connector": c["name"], "tables": len(samples), "columns": scanned_cols, "found": found}

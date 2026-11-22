"""Apply approved value fixes in staging, before the quality checks and the warehouse load.

For every source column with approved fixes (Data Governance → Data Dictionary):
  1. approved maps:            'PETROL' -> 'Petrol', 'electrik' -> 'Electric'
  2. new case/spacing variants of a known value seen for the first time are fixed too
     (meaning can't change), and recorded as approved maps
  3. other values never seen before are left as they are, logged, and proposed for review
Each change is written to <warehouse>.dq_audit_log (issue_type 'standardised').

Never stops a load: if anything fails, the load continues with the values as they are.
"""
from __future__ import annotations

import json
from typing import Any, Callable, Dict, List, Optional, Sequence

from . import categories, config, store

AUDIT_DDL = """
CREATE TABLE IF NOT EXISTS "{s}"."dq_audit_log" (
    audit_id SERIAL PRIMARY KEY, check_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP, pipeline_id VARCHAR(100),
    run_id VARCHAR(100), table_name VARCHAR(200), column_name VARCHAR(200), issue_type VARCHAR(50),
    reason TEXT, row_data JSONB, check_type VARCHAR(50), created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)
"""


def _rules(connector_id: str, source_schema: str, tables: Sequence[str]) -> Dict[tuple, Dict[str, Any]]:
    """(table, column) -> {"maps": {raw: canonical}, "valid": [...]} for the pipeline's source tables."""
    store.ensure_tables()
    out: Dict[tuple, Dict[str, Any]] = {}
    for m in store.value_maps(connector_id=connector_id, schema=source_schema, status="approved,rejected,proposed",
                              tables=list(tables)):
        rule = out.setdefault((m["table_name"], m["column_name"]), {"maps": {}, "valid": [], "rejected": set()})
        if m["status"] == "approved":
            rule["maps"][m["raw_value"]] = m["canonical_value"]
        else:  # rejected, or still waiting for review: leave as is
            rule["rejected"].add(m["raw_value"])
    for t in store.dictionary(connector_id, source_schema):
        if t["table_name"] not in tables:
            continue
        for c in t["columns"]:
            if c.get("valid_values") and c.get("values_status") in ("approved", "observed", "proposed"):
                key = (t["table_name"], c["column_name"])
                if key in out or c.get("values_status") == "approved":
                    out.setdefault(key, {"maps": {}, "valid": [], "rejected": set()})["valid"] = list(c["valid_values"])
    return {k: v for k, v in out.items() if v["maps"] or v["valid"]}


def standardise_staging(target_config: Dict[str, Any], staging_schema: str, warehouse_schema: str,
                        connector_id: str, source_schema: str, source_tables: Sequence[str],
                        pipeline_id: Optional[str] = None, run_id: Optional[str] = None,
                        log: Callable[[str], Any] = print) -> Dict[str, Any]:
    report = {"changed": 0, "columns": 0, "new_values": []}
    if not connector_id or not source_tables:
        return report
    try:
        rules = _rules(connector_id, source_schema, source_tables)
    except Exception as exc:
        log(f"[Dictionary] value fixes skipped: {exc}")
        return report
    if not rules:
        return report
    ttype = (target_config.get("connector_type") or "postgres").lower()
    if ttype not in ("postgres", "postgresql", "redshift"):
        log(f"[Dictionary] value fixes run on PostgreSQL staging; this target is {ttype}, skipped")
        return report
    import psycopg2

    conn = psycopg2.connect(host=target_config.get("host") or "localhost", port=target_config.get("port") or 5432,
                            dbname=target_config.get("database") or target_config.get("database_name"),
                            user=target_config.get("username"), password=target_config.get("password") or "",
                            connect_timeout=10)
    audits: List[tuple] = []
    learned: Dict[tuple, List[Dict[str, Any]]] = {}
    try:
        with conn.cursor() as cur:
            for (table, column), rule in sorted(rules.items()):
                stg = f"stg_{table}"  # the extractor's naming (universal_connector / pipeline_executor)
                cur.execute("SELECT column_name FROM information_schema.columns WHERE table_schema=%s "
                            "AND table_name=%s AND lower(column_name)=lower(%s)", (staging_schema, stg, column))
                hit = cur.fetchone()
                if not hit:
                    continue
                col = hit[0]
                q = f'"{staging_schema}"."{stg}"'
                cur.execute(f'SELECT CAST("{col}" AS TEXT), COUNT(*) FROM {q} WHERE "{col}" IS NOT NULL GROUP BY 1')
                present = {v: n for v, n in cur.fetchall()}
                mapping = {raw: canon for raw, canon in rule["maps"].items() if raw in present and raw != canon}
                valid = set(rule["valid"]) | set(rule["maps"].values())
                for v, n in present.items():
                    if v in mapping or v in valid or v in rule["maps"] or v in rule["rejected"]:
                        continue
                    guess = categories.resolve_new_value(v, sorted(valid))
                    if guess and guess[1] == "case" and config.FIX_NEW_CASE_VARIANTS:
                        mapping[v] = guess[0]
                        learned.setdefault((table, column), []).append(
                            {"raw_value": v, "canonical_value": guess[0], "method": "case",
                             "confidence": guess[2], "rows": n, "status": "approved"})
                    elif valid:
                        report["new_values"].append({"table": table, "column": column, "value": v, "rows": n,
                                                     "suggestion": guess[0] if guess else None})
                        if guess:
                            learned.setdefault((table, column), []).append(
                                {"raw_value": v, "canonical_value": guess[0], "method": guess[1],
                                 "confidence": guess[2], "rows": n, "status": "proposed"})
                if not mapping:
                    continue
                cases = " ".join("WHEN %s THEN %s" for _ in mapping)
                args: List[Any] = []
                for raw, canon in mapping.items():
                    args += [raw, canon]
                cur.execute(f'UPDATE {q} SET "{col}" = CASE CAST("{col}" AS TEXT) {cases} ELSE "{col}" END '
                            f'WHERE CAST("{col}" AS TEXT) = ANY(%s)', (*args, list(mapping)))
                changed = cur.rowcount or 0
                report["changed"] += changed
                report["columns"] += 1
                for raw, canon in mapping.items():
                    audits.append((pipeline_id, run_id, stg, col, "standardised",
                                   f"'{raw}' → '{canon}' ({present[raw]} rows)",
                                   json.dumps({"from": raw, "to": canon, "rows": present[raw]}), "dictionary"))
                log(f"[Dictionary] ✓ {staging_schema}.{stg}.{col}: {len(mapping)} value fix(es), {changed} row(s)")
            if audits and warehouse_schema:
                cur.execute(f'CREATE SCHEMA IF NOT EXISTS "{warehouse_schema}"')
                cur.execute(AUDIT_DDL.format(s=warehouse_schema))
                cur.executemany(f'INSERT INTO "{warehouse_schema}"."dq_audit_log" (pipeline_id, run_id, table_name, '
                                "column_name, issue_type, reason, row_data, check_type) "
                                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s)", audits)
        conn.commit()
    except Exception as exc:
        conn.rollback()
        log(f"[Dictionary] ✗ value fixes not applied (load continues unchanged): {exc}")
        return {"changed": 0, "columns": 0, "new_values": [], "error": str(exc)}
    finally:
        conn.close()

    for (table, column), maps in learned.items():
        try:
            for status in ("approved", "proposed"):
                batch = [m for m in maps if m["status"] == status]
                if batch:
                    saved = store.save_value_maps(None, connector_id, source_schema, table, column, batch,
                                                  auto_approve_case=status == "approved")
                    if status == "approved":
                        store.set_map_status([m["id"] for m in saved if m["status"] != "approved"], "approved",
                                             "auto (case variant)")
            store.refresh_valid_values(connector_id, source_schema, table, column)
        except Exception as exc:
            log(f"[Dictionary] couldn't record new values for {table}.{column}: {exc}")
    for nv in report["new_values"][:10]:
        log(f"[Dictionary] ⚠ new value in {nv['table']}.{nv['column']}: '{nv['value']}' ({nv['rows']} rows)"
            + (f" — looks like '{nv['suggestion']}', review in Data Governance" if nv["suggestion"] else ""))
    return report

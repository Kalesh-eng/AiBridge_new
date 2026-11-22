"""Prompts for the AI steps. Sample values are masked before they're sent (Data Governance policies
and pattern checks), and sensitive columns send no samples at all."""
from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

SENSITIVE_TYPES = {"email", "phone", "person_name", "address", "sensitive_id"}

DESCRIBE_SYSTEM = """You write a data dictionary for business users.
Use the client's own business terms when the BUSINESS KNOWLEDGE gives them; never invent facts the
statistics don't support. Keep each description to one or two plain sentences.
Reply with JSON only:
{"business_name": "<table in plain words>", "description": "<what one row is and what the table is for>",
 "entity": "<the thing one row describes, singular>", "grain": "<one row per …>",
 "columns": [{"name": "<exact column name>", "business_name": "<plain words>", "description": "<meaning, units, how to use it>"}]}"""

SYNONYM_SYSTEM = """You review the distinct values of one category column.
Group only values that mean exactly the same thing (synonyms, abbreviations, translations).
Never group values that are merely similar or related. If nothing should be grouped, return no groups.
Reply with JSON only: {"groups": [{"canonical": "<one of the values>", "variants": ["<other values meaning the same>"]}]}"""


def _safe_samples(col: Dict[str, Any]) -> List[str]:
    if col.get("semantic_type") in SENSITIVE_TYPES or col.get("privacy_category"):
        return []
    values = [str(v)[:40] for v in (col.get("samples") or [])[:4]]
    try:
        from privacy import mask_rows
        return [str(r[0]) for r in mask_rows([col["column_name"] if "column_name" in col else col["name"]],
                                              [[v] for v in values], audience="ai")]
    except Exception:
        return []


def _col_line(c: Dict[str, Any]) -> str:
    name = c.get("column_name") or c.get("name")
    parts = [f"- {name} ({c.get('data_type')}; {c.get('semantic_type')}"]
    total = (c.get("non_null") or 0) + (c.get("nulls") or 0)
    if total:
        parts.append(f"; {c.get('distinct_count', c.get('distinct'))} distinct; "
                     f"{(c.get('nulls') or 0) / total:.0%} empty")
    lo, hi = c.get("min_value", c.get("min")), c.get("max_value", c.get("max"))
    if lo is not None and c.get("semantic_type") in ("measure", "money", "count", "percentage", "year", "date",
                                                       "datetime"):
        parts.append(f"; range {str(lo)[:24]} … {str(hi)[:24]}")
    if c.get("references_table"):
        parts.append(f"; links to {c['references_table']}.{c['references_column']}")
    line = "".join(parts) + ")"
    valid = c.get("valid_values")
    if valid and c.get("semantic_type") in ("category", "flag", "geo") and not c.get("privacy_category"):
        line += " values: " + ", ".join(str(v) for v in valid[:15]) + (" …" if len(valid) > 15 else "")
    else:
        samples = _safe_samples(c)
        if samples:
            line += " e.g. " + " | ".join(repr(s) for s in samples)
    for n in c.get("notes") or []:
        line += f" [{n}]"
    return line


def describe_prompt(table: Dict[str, Any], knowledge: str = "", kpis: str = "") -> str:
    head = (f"TABLE {table['schema_name']}.{table['table_name']} — role: {table.get('table_role')}, "
            f"{table.get('row_count') or 0:,} rows")
    if table.get("primary_key"):
        head += f", key: {', '.join(table['primary_key'])}"
    lines = [head, "COLUMNS:"] + [_col_line(c) for c in table.get("columns") or []]
    if knowledge:
        lines += ["", "BUSINESS KNOWLEDGE (the client's documents):", knowledge[:3500]]
    if kpis:
        lines += ["", "CLIENT KPIs:", kpis[:1500]]
    return "\n".join(lines)


def knowledge_for(workspace_id: Optional[str], table: Dict[str, Any]) -> Dict[str, str]:
    if not workspace_id:
        return {"knowledge": "", "kpis": ""}
    try:
        from knowledge import store as kstore
        words = [table["table_name"]] + [c["column_name"] for c in (table.get("columns") or [])[:30]]
        query = " ".join(w.replace("_", " ") for w in words)
        hits = [h for h in kstore.search(workspace_id, query, k=4) if h.get("kind") != "schema"]
        knowledge = "\n---\n".join(f"[{h['title']}] {h['text'][:900]}" for h in hits)
        return {"knowledge": knowledge, "kpis": kstore.kpi_text(kstore.list_kpis(workspace_id))}
    except Exception:
        return {"knowledge": "", "kpis": ""}


def parse_description(reply: Any, table: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(reply, dict):
        return {}
    names = {c["column_name"] for c in table.get("columns") or []}
    cols = [c for c in reply.get("columns") or [] if isinstance(c, dict) and c.get("name") in names]
    out = {k: str(reply[k])[:1000] for k in ("business_name", "description", "entity", "grain") if reply.get(k)}
    out["columns"] = cols
    return out


def synonym_prompt(candidate: Dict[str, Any]) -> str:
    counts = candidate.get("counts") or {}
    return (f"COLUMN {candidate['table']}.{candidate['column']}\nVALUES (rows):\n"
            + "\n".join(f"- {v} ({counts.get(v, '?')})" for v in candidate["values"]))


def parse_groups(reply: Any) -> List[Dict[str, Any]]:
    if isinstance(reply, dict):
        groups = reply.get("groups") or []
        return [g for g in groups if isinstance(g, dict)]
    return []


def column_batches(table: Dict[str, Any], size: int = 60) -> List[Dict[str, Any]]:
    cols = table.get("columns") or []
    if len(cols) <= size:
        return [table]
    return [{**table, "columns": cols[i:i + size]} for i in range(0, len(cols), size)]


def dumps(v: Any) -> str:
    return json.dumps(v, default=str)

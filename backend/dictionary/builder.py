"""Build (or refresh) the dictionary for one connector schema: profile -> classify -> link -> value fixes.

The AI steps (descriptions, synonym groups) run in Quinn's task so they show in Mission Control;
everything here works without an AI provider.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

from . import categories, classify, config, profile, store


def _privacy_categories(connector_id: str) -> Dict[tuple, Optional[str]]:
    """(table, column) -> category from Data Governance decisions (rejected ones count as 'not sensitive')."""
    out: Dict[tuple, Optional[str]] = {}
    try:
        from privacy import policy
        for p in policy.list_policies(connector_id=connector_id):
            out[(p["table_name"], p["column_name"])] = None if p["status"] in ("rejected", "off") else p["category"]
    except Exception:
        pass
    return out


def _detect(column: str, values: List[Any]) -> Optional[str]:
    try:
        from privacy import detect
        s = detect.classify_column(column, values)
        return s["category"] if s else None
    except Exception:
        return None


def build(connector_id: str, schema: Optional[str] = None, tables: Optional[List[str]] = None,
          progress: Callable[[str], Any] = lambda _m: None) -> Dict[str, Any]:
    from privacy.sampler import connector_record

    c = connector_record(connector_id)
    ctype = (c.get("connector_type") or "postgres").lower()
    schema = schema or (c.get("source_schema") or "").split(",")[0].strip() or ("main" if ctype == "duckdb" else "public")
    workspace_id = c.get("workspace_id")

    profiled = profile.profile_source(c, schema, tables, progress)
    if not profiled:
        raise ValueError(f"no tables found in {c['name']} / {schema}")

    progress("Working out what each column means…")
    decided = _privacy_categories(connector_id)
    for t in profiled.values():
        for col in t["columns"]:
            key = (t["table"], col["name"])
            cat = decided[key] if key in decided else _detect(col["name"], col.get("samples") or [])
            col["privacy_category"] = cat
            col.update(classify.classify_column(col, t.get("row_count"), cat))

    progress("Finding how tables link…")
    by_table = {name: t["columns"] for name, t in profiled.items()}
    relationships: List[Dict[str, Any]] = []
    for cand in classify.relationship_candidates(by_table):
        share = profile.check_containment(c, schema, cand["table"], cand["column"], cand["ref_table"],
                                          cand["ref_column"])
        if share is not None and share >= 0.95:
            col = next(x for x in by_table[cand["table"]] if x["name"] == cand["column"])
            if col.get("references_table"):
                continue
            col.update(references_table=cand["ref_table"], references_column=cand["ref_column"],
                       semantic_type="foreign_key", column_role="foreign_key")
            relationships.append({**cand, "match": round(share, 3)})
    referenced = {r["ref_table"] for r in relationships}

    report_tables, proposed_maps, ai_candidates = [], [], []
    for name, t in sorted(profiled.items()):
        cols = t["columns"]
        t["table_role"] = classify.table_role(name, cols, name in referenced)
        t["entity"] = classify.entity_name(name)
        t["primary_key"] = classify.primary_key(cols)
        notes = []
        if t.get("error"):
            notes.append(f"couldn't profile: {t['error']}")
        if t.get("note"):
            notes.append(t["note"])
        if t.get("profiled_rows") and t.get("row_count") and t["row_count"] > t["profiled_rows"]:
            notes.append(f"statistics from the first {t['profiled_rows']:,} of {t['row_count']:,} rows")
        t["notes"] = notes

        fixes: List[tuple] = []
        for col in cols:
            if categories.is_candidate(col) and not col.get("privacy_category"):
                prop = categories.propose(col)
                col["valid_values"] = prop["valid_values"]
                col["values_status"] = "proposed" if prop["maps"] else "observed"
                fixes.append((col, prop))
        table_id = store.save_table(workspace_id, connector_id, schema, t)

        for col, prop in fixes:
            saved = store.save_value_maps(workspace_id, connector_id, schema, name, col["name"], prop["maps"],
                                          auto_approve_case=config.AUTO_APPROVE_CASE)
            store.refresh_valid_values(connector_id, schema, name, col["name"])
            proposed_maps += [m for m in saved if m["status"] == "proposed"]
            if config.AI_SYNONYMS and 3 <= len(prop["valid_values"]) <= 60:
                ai_candidates.append({"table": name, "column": col["name"], "values": prop["valid_values"],
                                      "counts": {tv["value"]: tv["count"] for tv in col.get("top_values") or []}})
        report_tables.append({"table": name, "table_id": table_id, "role": t["table_role"], "entity": t["entity"],
                              "row_count": t.get("row_count"), "columns": len(cols),
                              "error": t.get("error")})
    return {"connector": c["name"], "connector_id": connector_id, "schema": schema, "workspace_id": workspace_id,
            "tables": report_tables, "relationships": relationships, "value_maps": proposed_maps,
            "ai_candidates": ai_candidates}


def add_ai_groups(connector_id: str, schema: str, workspace_id: Optional[str], candidate: Dict[str, Any],
                  groups: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Store the AI's synonym suggestions for one column as proposals."""
    result = categories.apply_ai_groups({"valid_values": list(candidate["values"]), "maps": []}, groups,
                                        candidate.get("counts") or {})
    if not result["maps"]:
        return []
    saved = store.save_value_maps(workspace_id, connector_id, schema, candidate["table"], candidate["column"],
                                  result["maps"])
    store.refresh_valid_values(connector_id, schema, candidate["table"], candidate["column"])
    return [m for m in saved if m["status"] == "proposed"]

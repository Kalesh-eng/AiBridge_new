"""A department's effective profile.

Inheritance down the tree (e.g. Bank -> Retail -> Loans -> Home Loans):
  * glossary: parents' terms apply too; a child's own meaning of a term wins
  * documents: the department's own plus its parents' (division policies apply to every team)
  * data scope: the department's own; if it has none, the nearest parent's (a child is never wider)
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from . import store


def chain(dept_id: str) -> List[Dict[str, Any]]:
    """[root, …, dept]"""
    out: List[Dict[str, Any]] = []
    seen = set()
    cur: Optional[str] = dept_id
    while cur and cur not in seen:
        seen.add(cur)
        d = store.get_department(cur)
        if not d:
            break
        out.append(d)
        cur = d.get("parent_id")
    return list(reversed(out))


def profile(dept_id: str) -> Dict[str, Any]:
    path = chain(dept_id)
    if not path:
        raise KeyError("department not found")
    dept = path[-1]
    terms: Dict[str, Dict[str, Any]] = {}
    docs: List[str] = []
    scope: List[Dict[str, Any]] = []
    for d in path:
        for t in store.terms(d["id"]):
            terms[t["term"].lower()] = {**t, "from": d["name"]}
        docs += store.documents(d["id"])
        own = store.scope(d["id"])
        if own:
            scope = own
    docs = list(dict.fromkeys(docs))
    return {"id": dept["id"], "name": dept["name"], "description": dept.get("description") or "",
            "workspace_id": dept["workspace_id"], "path": [d["name"] for d in path],
            "terms": sorted(terms.values(), key=lambda t: t["term"].lower()),
            "documents": docs, "document_titles": _titles(docs), "scope": scope}


def _titles(source_ids: List[str]) -> List[str]:
    """Titles of a department's documents, so the scope check knows which policies it owns."""
    if not source_ids:
        return []
    try:
        from knowledge.store import ensure_tables
        ensure_tables()
        with store._store().cursor() as cur:
            cur.execute("SELECT title FROM public.knowledge_sources WHERE id::text = ANY(%s) ORDER BY title",
                        (list(source_ids),))
            return [r["title"] for r in cur.fetchall()]
    except Exception:
        return []


def whole_business(workspace_id: str) -> Dict[str, Any]:
    """Everything: every department's scope and documents; terms kept per department."""
    depts = store.list_departments(workspace_id, include_drafts=False)
    scope: Dict[tuple, Dict[str, Any]] = {}
    docs: List[str] = []
    per_dept: List[Dict[str, Any]] = []
    for d in depts:
        p = profile(d["id"])
        per_dept.append(p)
        docs += p["documents"]
        for s in p["scope"]:
            key = (s["connector_id"], s["schema_name"].lower(), s["table_name"].lower())
            prev = scope.get(key)
            if prev is None:
                scope[key] = {**s}
            elif prev.get("row_filter") and s.get("row_filter") and prev["row_filter"] != s["row_filter"]:
                scope[key]["row_filter"] = f"({prev['row_filter']}) OR ({s['row_filter']})"
            else:
                scope[key]["row_filter"] = None  # someone sees the whole table, so the whole business does
    return {"id": None, "name": "Whole business", "description": "Every department", "workspace_id": workspace_id,
            "path": ["Whole business"], "terms": [], "departments": per_dept,
            "documents": list(dict.fromkeys(docs)), "scope": list(scope.values())}


def glossary_text(p: Dict[str, Any]) -> str:
    if p.get("departments"):
        lines = []
        for d in p["departments"]:
            for t in d["terms"]:
                lines.append(f"- In {d['name']}: {t['term']} = {t['meaning']}")
        return "\n".join(lines)
    return "\n".join(f"- {t['term']} = {t['meaning']}" for t in p["terms"])


def connectors_of(p: Dict[str, Any]) -> List[str]:
    return list(dict.fromkeys(s["connector_id"] for s in p["scope"]))


def scope_for(p: Dict[str, Any], connector_id: str) -> List[Dict[str, Any]]:
    return [s for s in p["scope"] if s["connector_id"] == connector_id]


def summary_line(p: Dict[str, Any]) -> str:
    """For the 'other departments' list the scope check reads."""
    terms = ", ".join(t["term"] for t in p["terms"][:12])
    tables = ", ".join(f"{s['schema_name']}.{s['table_name']}" for s in p["scope"][:10])
    docs = "; ".join((p.get("document_titles") or [])[:8])
    return f"{p['name']}: {p['description'][:200]}" + (f" | terms: {terms}" if terms else "") + \
        (f" | data: {tables}" if tables else "") + (f" | documents: {docs}" if docs else "")

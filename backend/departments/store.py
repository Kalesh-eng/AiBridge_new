"""Department tables (PG_* database, next to the agent tables)."""
from __future__ import annotations

import json
import threading
import uuid
from typing import Any, Dict, Iterable, List, Optional

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS public.dept_departments (
    id uuid PRIMARY KEY, workspace_id varchar NOT NULL, parent_id uuid, name varchar NOT NULL, description text,
    status varchar NOT NULL DEFAULT 'active', source varchar DEFAULT 'manual',
    created_at timestamp DEFAULT NOW(), updated_at timestamp DEFAULT NOW(), UNIQUE (workspace_id, name));
CREATE TABLE IF NOT EXISTS public.dept_terms (
    id uuid PRIMARY KEY, department_id uuid NOT NULL REFERENCES public.dept_departments(id) ON DELETE CASCADE,
    term varchar NOT NULL, meaning text NOT NULL, kind varchar DEFAULT 'term');
CREATE UNIQUE INDEX IF NOT EXISTS dept_terms_u ON public.dept_terms (department_id, lower(term));
CREATE TABLE IF NOT EXISTS public.dept_scope (
    id uuid PRIMARY KEY, department_id uuid NOT NULL REFERENCES public.dept_departments(id) ON DELETE CASCADE,
    connector_id varchar NOT NULL, schema_name varchar NOT NULL, table_name varchar NOT NULL, row_filter text,
    UNIQUE (department_id, connector_id, schema_name, table_name));
CREATE TABLE IF NOT EXISTS public.dept_documents (
    department_id uuid NOT NULL REFERENCES public.dept_departments(id) ON DELETE CASCADE, source_id varchar NOT NULL,
    PRIMARY KEY (department_id, source_id));
CREATE TABLE IF NOT EXISTS public.dept_members (
    workspace_id varchar NOT NULL, user_key varchar NOT NULL,
    department_id uuid NOT NULL REFERENCES public.dept_departments(id) ON DELETE CASCADE,
    PRIMARY KEY (user_key, department_id));
CREATE TABLE IF NOT EXISTS public.dept_current (
    user_key varchar NOT NULL, workspace_id varchar NOT NULL, department_id uuid, whole_business boolean DEFAULT false,
    updated_at timestamp DEFAULT NOW(), PRIMARY KEY (user_key, workspace_id));
CREATE TABLE IF NOT EXISTS public.dept_settings (
    workspace_id varchar PRIMARY KEY, whole_business_roles jsonb NOT NULL DEFAULT '["admin", "management"]',
    updated_at timestamp DEFAULT NOW());
ALTER TABLE public.dept_settings ADD COLUMN IF NOT EXISTS routing_mode varchar NOT NULL DEFAULT 'suggest';
"""

DEFAULT_WHOLE_ROLES = ["admin", "management"]
_ready = False
_lock = threading.Lock()


def _store():
    from agent_engine.store import store
    return store


def ensure_tables() -> None:
    global _ready
    if not _ready:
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


# ------------------------------------------------------------- departments
def list_departments(workspace_id: str, include_drafts: bool = True) -> List[Dict[str, Any]]:
    ensure_tables()
    with _store().cursor() as cur:
        cur.execute(
            "SELECT d.*, (SELECT COUNT(*) FROM public.dept_terms t WHERE t.department_id=d.id) AS terms, "
            "(SELECT COUNT(*) FROM public.dept_scope s WHERE s.department_id=d.id) AS tables, "
            "(SELECT COUNT(*) FROM public.dept_documents x WHERE x.department_id=d.id) AS documents, "
            "(SELECT COUNT(*) FROM public.dept_members m WHERE m.department_id=d.id) AS members "
            "FROM public.dept_departments d WHERE d.workspace_id=%s"
            + ("" if include_drafts else " AND d.status='active'") + " ORDER BY d.name", (workspace_id,))
        return [_out(r) for r in cur.fetchall()]


def get_department(dept_id: str) -> Optional[Dict[str, Any]]:
    ensure_tables()
    with _store().cursor() as cur:
        cur.execute("SELECT * FROM public.dept_departments WHERE id=%s", (dept_id,))
        row = cur.fetchone()
    return _out(row) if row else None


def find_by_name(workspace_id: str, name: str) -> Optional[Dict[str, Any]]:
    ensure_tables()
    with _store().cursor() as cur:
        cur.execute("SELECT * FROM public.dept_departments WHERE workspace_id=%s AND lower(name)=lower(%s)",
                    (workspace_id, name.strip()))
        row = cur.fetchone()
    return _out(row) if row else None


def save_department(workspace_id: str, name: str, description: str = "", parent_id: Optional[str] = None,
                    status: str = "active", source: str = "manual", dept_id: Optional[str] = None) -> Dict[str, Any]:
    ensure_tables()
    name = (name or "").strip()
    if not name:
        raise ValueError("a department needs a name")
    if parent_id and dept_id and _is_descendant(parent_id, dept_id):
        raise ValueError("a department can't sit under itself")
    with _store().cursor() as cur:
        if dept_id:
            cur.execute("UPDATE public.dept_departments SET name=%s, description=%s, parent_id=%s, status=%s, "
                        "updated_at=NOW() WHERE id=%s AND workspace_id=%s RETURNING *",
                        (name, description, parent_id, status, dept_id, workspace_id))
        else:
            cur.execute("INSERT INTO public.dept_departments (id, workspace_id, parent_id, name, description, status, "
                        "source) VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING *",
                        (str(uuid.uuid4()), workspace_id, parent_id, name, description, status, source))
        row = cur.fetchone()
    if not row:
        raise KeyError("department not found")
    return _out(row)


def _is_descendant(candidate: str, ancestor: str) -> bool:
    seen = set()
    cur_id: Optional[str] = candidate
    while cur_id and cur_id not in seen:
        if cur_id == ancestor:
            return True
        seen.add(cur_id)
        d = get_department(cur_id)
        cur_id = d.get("parent_id") if d else None
    return False


def delete_department(dept_id: str, workspace_id: str) -> bool:
    ensure_tables()
    with _store().cursor() as cur:
        cur.execute("UPDATE public.dept_departments SET parent_id=(SELECT parent_id FROM public.dept_departments "
                    "WHERE id=%s) WHERE parent_id=%s", (dept_id, dept_id))  # children move up a level
        cur.execute("DELETE FROM public.dept_departments WHERE id=%s AND workspace_id=%s", (dept_id, workspace_id))
        gone = cur.rowcount > 0
        if gone:  # nobody stays "with" a department that no longer exists: they're asked to pick again
            cur.execute("DELETE FROM public.dept_current WHERE department_id::text=%s AND workspace_id=%s",
                        (str(dept_id), workspace_id))
        return gone


def set_status(dept_ids: Iterable[str], status: str) -> int:
    ids = list(dept_ids)
    if not ids:
        return 0
    ensure_tables()
    with _store().cursor() as cur:
        cur.execute("UPDATE public.dept_departments SET status=%s, updated_at=NOW() WHERE id = ANY(%s::uuid[])",
                    (status, ids))
        return cur.rowcount


# ------------------------------------------------- glossary, scope, documents
def terms(dept_id: str) -> List[Dict[str, Any]]:
    ensure_tables()
    with _store().cursor() as cur:
        cur.execute("SELECT id, term, meaning, kind FROM public.dept_terms WHERE department_id=%s ORDER BY term",
                    (dept_id,))
        return [_out(r) for r in cur.fetchall()]


def set_terms(dept_id: str, items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Replace the department's glossary. items: [{term, meaning, kind?}]"""
    ensure_tables()
    clean, seen = [], set()
    for it in items or []:
        term, meaning = str(it.get("term") or "").strip(), str(it.get("meaning") or "").strip()
        if term and meaning and term.lower() not in seen:
            seen.add(term.lower())
            clean.append((term, meaning, "kpi" if it.get("kind") == "kpi" else "term"))
    with _store().cursor() as cur:
        cur.execute("DELETE FROM public.dept_terms WHERE department_id=%s", (dept_id,))
        for term, meaning, kind in clean:
            cur.execute("INSERT INTO public.dept_terms (id, department_id, term, meaning, kind) VALUES (%s,%s,%s,%s,%s)",
                        (str(uuid.uuid4()), dept_id, term, meaning, kind))
    return terms(dept_id)


def scope(dept_id: str) -> List[Dict[str, Any]]:
    ensure_tables()
    with _store().cursor() as cur:
        cur.execute("SELECT id, connector_id, schema_name, table_name, row_filter FROM public.dept_scope "
                    "WHERE department_id=%s ORDER BY connector_id, schema_name, table_name", (dept_id,))
        return [_out(r) for r in cur.fetchall()]


def set_scope(dept_id: str, items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Replace the department's data scope. items: [{connector_id, schema_name, table_name, row_filter?}]"""
    from .enforce import check_row_filter

    ensure_tables()
    rows = []
    for it in items or []:
        cid, sch, tbl = (str(it.get(k) or "").strip() for k in ("connector_id", "schema_name", "table_name"))
        if not (cid and sch and tbl):
            continue
        rf = (it.get("row_filter") or "").strip() or None
        if rf:
            check_row_filter(rf)
        rows.append((cid, sch, tbl, rf))
    with _store().cursor() as cur:
        cur.execute("DELETE FROM public.dept_scope WHERE department_id=%s", (dept_id,))
        for cid, sch, tbl, rf in rows:
            cur.execute("INSERT INTO public.dept_scope (id, department_id, connector_id, schema_name, table_name, "
                        "row_filter) VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                        (str(uuid.uuid4()), dept_id, cid, sch, tbl, rf))
    _clear_schema_cache()
    return scope(dept_id)


def documents(dept_id: str) -> List[str]:
    ensure_tables()
    with _store().cursor() as cur:
        cur.execute("SELECT source_id FROM public.dept_documents WHERE department_id=%s", (dept_id,))
        return [str(r["source_id"]) for r in cur.fetchall()]


def set_documents(dept_id: str, source_ids: List[str]) -> List[str]:
    ensure_tables()
    with _store().cursor() as cur:
        cur.execute("DELETE FROM public.dept_documents WHERE department_id=%s", (dept_id,))
        for sid in dict.fromkeys(str(s) for s in source_ids or [] if s):
            cur.execute("INSERT INTO public.dept_documents (department_id, source_id) VALUES (%s,%s)", (dept_id, sid))
    return documents(dept_id)


def _clear_schema_cache() -> None:
    try:
        from agent_engine import data_access
        data_access.clear_cache()
    except Exception:
        pass


# ---------------------------------------------------- members and choices
def members(workspace_id: str) -> List[Dict[str, Any]]:
    ensure_tables()
    with _store().cursor() as cur:
        cur.execute("SELECT m.user_key, m.department_id, d.name AS department FROM public.dept_members m "
                    "JOIN public.dept_departments d ON d.id=m.department_id WHERE m.workspace_id=%s "
                    "ORDER BY m.user_key, d.name", (workspace_id,))
        return [_out(r) for r in cur.fetchall()]


def set_member(workspace_id: str, user_key: str, dept_id: str, member: bool = True) -> None:
    ensure_tables()
    with _store().cursor() as cur:
        if member:
            cur.execute("INSERT INTO public.dept_members (workspace_id, user_key, department_id) VALUES (%s,%s,%s) "
                        "ON CONFLICT DO NOTHING", (workspace_id, user_key.lower(), dept_id))
        else:
            cur.execute("DELETE FROM public.dept_members WHERE user_key=%s AND department_id=%s",
                        (user_key.lower(), dept_id))


def departments_of(workspace_id: str, user_keys: Iterable[str]) -> List[str]:
    keys = [k.lower() for k in user_keys if k]
    if not keys:
        return []
    ensure_tables()
    with _store().cursor() as cur:
        cur.execute("SELECT DISTINCT department_id FROM public.dept_members WHERE workspace_id=%s AND user_key = ANY(%s)",
                    (workspace_id, keys))
        return [str(r["department_id"]) for r in cur.fetchall()]


def current(user_key: str, workspace_id: str) -> Dict[str, Any]:
    ensure_tables()
    with _store().cursor() as cur:
        cur.execute("SELECT department_id, whole_business FROM public.dept_current WHERE user_key=%s AND workspace_id=%s",
                    (user_key.lower(), workspace_id))
        row = cur.fetchone()
    if not row:
        return {"department_id": None, "whole_business": False}
    return {"department_id": str(row["department_id"]) if row["department_id"] else None,
            "whole_business": bool(row["whole_business"])}


def set_current(user_key: str, workspace_id: str, dept_id: Optional[str], whole_business: bool = False) -> None:
    ensure_tables()
    with _store().cursor() as cur:
        cur.execute("INSERT INTO public.dept_current (user_key, workspace_id, department_id, whole_business) "
                    "VALUES (%s,%s,%s,%s) ON CONFLICT (user_key, workspace_id) DO UPDATE SET "
                    "department_id=EXCLUDED.department_id, whole_business=EXCLUDED.whole_business, updated_at=NOW()",
                    (user_key.lower(), workspace_id, dept_id, whole_business))


def whole_business_roles(workspace_id: str) -> List[str]:
    ensure_tables()
    with _store().cursor() as cur:
        cur.execute("SELECT whole_business_roles FROM public.dept_settings WHERE workspace_id=%s", (workspace_id,))
        row = cur.fetchone()
    return list(row["whole_business_roles"]) if row else list(DEFAULT_WHOLE_ROLES)


ROUTING_MODES = ("suggest", "auto", "off")


def routing_mode(workspace_id: str) -> str:
    """What happens when a question belongs to another department the person may use:
    suggest = offer a button to ask it there (default), auto = answer it there straight away, off = just say who."""
    ensure_tables()
    with _store().cursor() as cur:
        cur.execute("SELECT routing_mode FROM public.dept_settings WHERE workspace_id=%s", (workspace_id,))
        row = cur.fetchone()
    mode = (row["routing_mode"] if row else None) or "suggest"
    return mode if mode in ROUTING_MODES else "suggest"


def set_routing_mode(workspace_id: str, mode: str) -> str:
    if mode not in ROUTING_MODES:
        raise ValueError(f"routing must be one of {', '.join(ROUTING_MODES)}")
    ensure_tables()
    with _store().cursor() as cur:
        cur.execute("INSERT INTO public.dept_settings (workspace_id, routing_mode) VALUES (%s,%s) "
                    "ON CONFLICT (workspace_id) DO UPDATE SET routing_mode=EXCLUDED.routing_mode, updated_at=NOW()",
                    (workspace_id, mode))
    return mode


def set_whole_business_roles(workspace_id: str, roles: List[str]) -> List[str]:
    ensure_tables()
    clean = sorted({str(r).strip().lower() for r in roles or [] if str(r).strip()})
    try:
        from privacy.policy import ROLES
    except Exception:
        ROLES = ("admin", "developer", "management", "compliance", "analyst")
    unknown = [r for r in clean if r not in ROLES]
    if unknown:  # a typo here could lock everyone, admins included, out of the whole-business assistant
        raise ValueError(f"Unknown role(s): {', '.join(unknown)}. Use: {', '.join(ROLES)}.")
    with _store().cursor() as cur:
        cur.execute("INSERT INTO public.dept_settings (workspace_id, whole_business_roles) VALUES (%s,%s) "
                    "ON CONFLICT (workspace_id) DO UPDATE SET whole_business_roles=EXCLUDED.whole_business_roles, "
                    "updated_at=NOW()", (workspace_id, json.dumps(clean)))
    return clean


def workspaces_with_departments() -> List[str]:
    ensure_tables()
    with _store().cursor() as cur:
        cur.execute("SELECT DISTINCT workspace_id FROM public.dept_departments WHERE status='active'")
        return [r["workspace_id"] for r in cur.fetchall()]

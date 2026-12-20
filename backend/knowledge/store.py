"""Business knowledge per client workspace (stored next to the agent tables, PG_* database).

  knowledge_sources  a document, website, schema snapshot or KPI set
  knowledge_chunks   searchable passages (Postgres full-text search, no extra installs)
  kpi_definitions    the client's own KPIs: formula in their words, target, alert threshold
  client_agents      specialist agents proposed from this knowledge (proposed | active | rejected | retired)
"""
from __future__ import annotations

import json
import re
import threading
import uuid
from typing import Any, Dict, List, Optional

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS public.knowledge_sources (
    id uuid PRIMARY KEY, workspace_id varchar NOT NULL, kind varchar NOT NULL, title varchar NOT NULL,
    uri text, chars integer DEFAULT 0, chunks integer DEFAULT 0, created_by varchar,
    created_at timestamp DEFAULT NOW());
CREATE TABLE IF NOT EXISTS public.knowledge_chunks (
    id uuid PRIMARY KEY, source_id uuid NOT NULL REFERENCES public.knowledge_sources(id) ON DELETE CASCADE,
    workspace_id varchar NOT NULL, ordinal integer NOT NULL, text text NOT NULL, tsv tsvector);
CREATE INDEX IF NOT EXISTS knowledge_chunks_tsv ON public.knowledge_chunks USING GIN (tsv);
CREATE INDEX IF NOT EXISTS knowledge_chunks_ws ON public.knowledge_chunks (workspace_id);
CREATE TABLE IF NOT EXISTS public.kpi_definitions (
    id uuid PRIMARY KEY, workspace_id varchar NOT NULL, name varchar NOT NULL, description text,
    formula text, unit varchar, target varchar, alert_threshold varchar, direction varchar DEFAULT 'higher_is_better',
    created_by varchar, created_at timestamp DEFAULT NOW(), UNIQUE (workspace_id, name));
CREATE TABLE IF NOT EXISTS public.client_agents (
    id uuid PRIMARY KEY, workspace_id varchar NOT NULL, ai_agent_id uuid, name varchar NOT NULL,
    role varchar, emoji varchar, persona text, responsibilities jsonb, kpis jsonb, sample_questions jsonb,
    tables jsonb, connector_id varchar, domain varchar, status varchar NOT NULL DEFAULT 'proposed',
    proposal_id varchar, created_at timestamp DEFAULT NOW(), updated_at timestamp DEFAULT NOW());
"""

_ready = False
_lock = threading.Lock()
CHUNK_CHARS = 1200
OVERLAP = 150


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
    d = {}
    for k, v in dict(row).items():
        d[k] = v.isoformat() if hasattr(v, "isoformat") else (str(v) if isinstance(v, uuid.UUID) else v)
    return d


# -------------------------------------------------------------- workspaces
def workspace_of(user: Any) -> str:
    """The workspace a user works in: the one they own, else the business they're an active member of."""
    user_id = str(getattr(user, "id", "") or (user.get("id") if isinstance(user, dict) else "") or "")
    try:
        with _store().app_cursor() as cur:
            cur.execute("SELECT id FROM public.workspaces WHERE owner_id=%s ORDER BY created_at LIMIT 1", (user_id,))
            row = cur.fetchone()
        if row:
            return str(row["id"])
        from team import store as team_store
        member_ws = team_store.member_workspace(user_id)
        if member_ws:
            return member_ws
    except Exception:
        pass
    return f"user:{user_id}"


# ----------------------------------------------------------------- chunks
def chunk_text(text: str) -> List[str]:
    text = re.sub(r"[ \t]+", " ", text or "")
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if not text:
        return []
    paras = [p.strip() for p in text.split("\n\n") if p.strip()]
    chunks, current = [], ""
    for p in paras:
        while len(p) > CHUNK_CHARS:  # very long paragraph: hard split
            head, p = p[:CHUNK_CHARS], p[CHUNK_CHARS - OVERLAP:]
            if current:
                chunks.append(current)
                current = ""
            chunks.append(head)
        if len(current) + len(p) + 2 > CHUNK_CHARS and current:
            chunks.append(current)
            current = current[-OVERLAP:] + "\n\n" + p
        else:
            current = (current + "\n\n" + p) if current else p
    if current:
        chunks.append(current)
    return chunks


def add_source(workspace_id: str, kind: str, title: str, text: str, uri: Optional[str] = None,
               created_by: Optional[str] = None, replace_uri: bool = True) -> Dict[str, Any]:
    ensure_tables()
    chunks = chunk_text(text)
    if not chunks:
        raise ValueError("no readable text found")
    source_id = str(uuid.uuid4())
    with _store().cursor() as cur:
        if replace_uri and uri:  # re-uploading the same document/page replaces it
            cur.execute("DELETE FROM public.knowledge_sources WHERE workspace_id=%s AND uri=%s", (workspace_id, uri))
        cur.execute("INSERT INTO public.knowledge_sources (id, workspace_id, kind, title, uri, chars, chunks, "
                    "created_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *",
                    (source_id, workspace_id, kind, title[:250], uri, len(text), len(chunks), created_by))
        source = _out(cur.fetchone())
        for i, chunk in enumerate(chunks):
            cur.execute("INSERT INTO public.knowledge_chunks (id, source_id, workspace_id, ordinal, text, tsv) "
                        "VALUES (%s,%s,%s,%s,%s, to_tsvector('english', %s))",
                        (str(uuid.uuid4()), source_id, workspace_id, i, chunk, f"{title}\n{chunk}"))
    return source


def list_sources(workspace_id: str) -> List[Dict[str, Any]]:
    ensure_tables()
    with _store().cursor() as cur:
        cur.execute("SELECT * FROM public.knowledge_sources WHERE workspace_id=%s ORDER BY created_at DESC",
                    (workspace_id,))
        return [_out(r) for r in cur.fetchall()]


def delete_source(workspace_id: str, source_id: str) -> bool:
    ensure_tables()
    with _store().cursor() as cur:
        cur.execute("DELETE FROM public.knowledge_sources WHERE workspace_id=%s AND id=%s", (workspace_id, source_id))
        return (cur.rowcount or 0) > 0


_STOP = set("a an the of to in on for and or is are was were be by with what which who how why when where "
            "show me give list tell our my we our this that these those per from at as it its do does".split())


def search(workspace_id: str, query: str, k: int = 6,
           source_ids: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """Best-matching passages (Postgres full-text search, OR of the meaningful words).
    source_ids limits the search to those documents (a department's); an empty list finds nothing."""
    ensure_tables()
    words = [w for w in re.findall(r"[A-Za-z0-9]+", query.lower()) if w not in _STOP and len(w) > 1]
    if not words or (source_ids is not None and not source_ids):
        return []
    tsq = " | ".join(words[:20])
    only = " AND c.source_id::text = ANY(%s)" if source_ids is not None else ""
    args = (tsq, workspace_id) + ((list(source_ids),) if source_ids is not None else ()) + (k,)
    with _store().cursor() as cur:
        cur.execute(
            """
            SELECT c.text, c.ordinal, s.title, s.kind, s.uri, ts_rank(c.tsv, q) AS score
              FROM public.knowledge_chunks c
              JOIN public.knowledge_sources s ON s.id = c.source_id,
                   to_tsquery('english', %s) q
             WHERE c.workspace_id = %s AND c.tsv @@ q""" + only + """
             ORDER BY score DESC LIMIT %s
            """,
            args,
        )
        return [_out(r) for r in cur.fetchall()]


def overview(workspace_id: str, per_source_chars: int = 900, limit_sources: int = 12) -> str:
    """A compact digest of everything known about the client (for proposing agents)."""
    ensure_tables()
    with _store().cursor() as cur:
        cur.execute(
            """
            SELECT s.title, s.kind, string_agg(c.text, ' ' ORDER BY c.ordinal) AS body
              FROM public.knowledge_sources s JOIN public.knowledge_chunks c ON c.source_id = s.id
             WHERE s.workspace_id = %s AND c.ordinal < 3
             GROUP BY s.id, s.title, s.kind, s.created_at ORDER BY s.created_at DESC LIMIT %s
            """, (workspace_id, limit_sources))
        rows = cur.fetchall()
    return "\n\n".join(f"[{r['kind']}] {r['title']}:\n{r['body'][:per_source_chars]}" for r in rows)


# -------------------------------------------------------------------- KPIs
def upsert_kpi(workspace_id: str, data: Dict[str, Any], created_by: Optional[str] = None) -> Dict[str, Any]:
    ensure_tables()
    with _store().cursor() as cur:
        cur.execute(
            """
            INSERT INTO public.kpi_definitions (id, workspace_id, name, description, formula, unit, target,
                alert_threshold, direction, created_by)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT (workspace_id, name) DO UPDATE SET description=EXCLUDED.description,
                formula=EXCLUDED.formula, unit=EXCLUDED.unit, target=EXCLUDED.target,
                alert_threshold=EXCLUDED.alert_threshold, direction=EXCLUDED.direction
            RETURNING *
            """,
            (str(uuid.uuid4()), workspace_id, data["name"].strip()[:120], data.get("description"),
             data.get("formula"), data.get("unit"), data.get("target"), data.get("alert_threshold"),
             data.get("direction") or "higher_is_better", created_by),
        )
        return _out(cur.fetchone())


def list_kpis(workspace_id: str) -> List[Dict[str, Any]]:
    ensure_tables()
    with _store().cursor() as cur:
        cur.execute("SELECT * FROM public.kpi_definitions WHERE workspace_id=%s ORDER BY name", (workspace_id,))
        return [_out(r) for r in cur.fetchall()]


def delete_kpi(workspace_id: str, kpi_id: str) -> bool:
    ensure_tables()
    with _store().cursor() as cur:
        cur.execute("DELETE FROM public.kpi_definitions WHERE workspace_id=%s AND id=%s", (workspace_id, kpi_id))
        return (cur.rowcount or 0) > 0


def kpi_text(kpis: List[Dict[str, Any]]) -> str:
    lines = []
    for k in kpis:
        line = f"- {k['name']}"
        if k.get("formula"):
            line += f" = {k['formula']}"
        if k.get("unit"):
            line += f" ({k['unit']})"
        if k.get("target"):
            line += f"; target {k['target']}"
        if k.get("alert_threshold"):
            line += f"; alert at {k['alert_threshold']}"
        if k.get("description"):
            line += f". {k['description']}"
        lines.append(line)
    return "\n".join(lines)


# ----------------------------------------------------------- client agents
def save_proposals(workspace_id: str, proposal_id: str, domain: str, agents: List[Dict[str, Any]],
                   connector_id: Optional[str]) -> List[Dict[str, Any]]:
    ensure_tables()
    out = []
    with _store().cursor() as cur:
        for a in agents:
            cur.execute(
                """
                INSERT INTO public.client_agents (id, workspace_id, name, role, emoji, persona, responsibilities,
                    kpis, sample_questions, tables, connector_id, domain, status, proposal_id)
                VALUES (%s,%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s::jsonb,%s::jsonb,%s,%s,'proposed',%s) RETURNING *
                """,
                (str(uuid.uuid4()), workspace_id, str(a.get("name", "Specialist"))[:80], str(a.get("role", ""))[:120],
                 str(a.get("emoji") or "🧭")[:8], a.get("persona", ""), json.dumps(a.get("responsibilities") or []),
                 json.dumps(a.get("kpis") or []), json.dumps(a.get("sample_questions") or []),
                 json.dumps(a.get("tables") or []), connector_id, domain[:80], proposal_id),
            )
            out.append(_out(cur.fetchone()))
    return out


def list_client_agents(workspace_id: Optional[str] = None, status: Optional[str] = None) -> List[Dict[str, Any]]:
    ensure_tables()
    where, args = [], []
    if workspace_id:
        where.append("workspace_id=%s"); args.append(workspace_id)
    if status:
        where.append("status = ANY(%s)"); args.append(status.split(","))
    sql = "SELECT * FROM public.client_agents" + (" WHERE " + " AND ".join(where) if where else "")
    with _store().cursor() as cur:
        cur.execute(sql + " ORDER BY created_at", args)
        return [_out(r) for r in cur.fetchall()]


def get_client_agent(agent_id: str) -> Optional[Dict[str, Any]]:
    ensure_tables()
    with _store().cursor() as cur:
        cur.execute("SELECT * FROM public.client_agents WHERE id=%s", (agent_id,))
        row = cur.fetchone()
    return _out(row) if row else None


def activate(proposal_id: str) -> List[Dict[str, Any]]:
    """Proposed -> active, each with a row in ai_agents (so Mission Control shows it)."""
    ensure_tables()
    activated = []
    with _store().cursor() as cur:
        cur.execute("SELECT * FROM public.client_agents WHERE proposal_id=%s AND status='proposed'", (proposal_id,))
        for a in cur.fetchall():
            ai_id = str(uuid.uuid4())
            cur.execute(
                "INSERT INTO public.ai_agents (id, name, role, emoji, personality, capabilities, status, layer, "
                "tasks_today, tasks_total, created_at) VALUES (%s,%s,%s,%s,%s,%s,'online','client',0,0,NOW())",
                (ai_id, a["name"], a["role"], a["emoji"], a["persona"],
                 [str(r)[:200] for r in (a["responsibilities"] or [])][:8]),
            )
            cur.execute("UPDATE public.client_agents SET status='active', ai_agent_id=%s, updated_at=NOW() "
                        "WHERE id=%s RETURNING *", (ai_id, a["id"]))
            activated.append(_out(cur.fetchone()))
    return activated


def set_status(proposal_id: Optional[str] = None, agent_id: Optional[str] = None, status: str = "rejected") -> int:
    ensure_tables()
    with _store().cursor() as cur:
        if agent_id:
            cur.execute("UPDATE public.client_agents SET status=%s, updated_at=NOW() WHERE id=%s RETURNING ai_agent_id",
                        (status, agent_id))
            row = cur.fetchone()
            if row and row["ai_agent_id"] and status == "retired":
                cur.execute("UPDATE public.ai_agents SET status='retired', current_task=NULL WHERE id=%s",
                            (row["ai_agent_id"],))
            return 1 if row else 0
        cur.execute("UPDATE public.client_agents SET status=%s, updated_at=NOW() "
                    "WHERE proposal_id=%s AND status='proposed'", (status, proposal_id))
        return cur.rowcount or 0

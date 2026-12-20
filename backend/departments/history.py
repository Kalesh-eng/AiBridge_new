"""Chat history for the department assistants: every question and answer on every channel.

- Saved:   who, channel (web / try / telegram / whatsapp), department, question, answer, outcome (answered /
           refused / no_documents / error), the team a refusal pointed to, meanings used, SQL, document sources,
           time taken. Result rows are NOT saved: the history must not become a copy of the warehouse.
- Masked:  PAN, Aadhaar, cards, bank accounts, phones, emails and the like are replaced by their kind before
           saving ([PAN], [EMAIL]...), and encrypted values by [encrypted]. Nothing here can be unmasked.
- Kept:    forever by default, so real questions can be used to measure and improve accuracy. An admin can set
           a limit per workspace (or CHAT_HISTORY_DAYS for all); then older chats are deleted once a day.
- Follow-ups: recent_turns() gives the last turns of the same person in the same department within a short
           window, so "and for car loans?" can be understood. A department switch starts afresh.
- Test runs (Department Test) are never saved.
- Edits: when someone edits a question, that turn and the turns after it in the chat are marked superseded
  (kept, for accuracy work, but no longer used as follow-up context) and the new turn points to the original
  (edited_from). Admins see "Questions people rephrased": usually a sign the AI misread the first one.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

DDL = """
CREATE TABLE IF NOT EXISTS public.chat_history (
    id bigserial PRIMARY KEY, at timestamptz NOT NULL DEFAULT now(), workspace_id varchar NOT NULL,
    conversation_id varchar NOT NULL, user_key varchar NOT NULL, user_email varchar, channel varchar NOT NULL,
    department_id varchar, department_name varchar, question text NOT NULL, answer text, outcome varchar NOT NULL,
    belongs_to varchar, terms_used jsonb, sql text, sources jsonb, seconds numeric, rewritten text);
CREATE INDEX IF NOT EXISTS chat_history_ws_at ON public.chat_history (workspace_id, at DESC);
CREATE INDEX IF NOT EXISTS chat_history_user_at ON public.chat_history (user_key, at DESC);
CREATE INDEX IF NOT EXISTS chat_history_dept_at ON public.chat_history (department_id, at DESC);
ALTER TABLE public.chat_history ADD COLUMN IF NOT EXISTS edited_from bigint;
ALTER TABLE public.chat_history ADD COLUMN IF NOT EXISTS superseded boolean NOT NULL DEFAULT false;
ALTER TABLE public.chat_history ADD COLUMN IF NOT EXISTS trace_id varchar;
ALTER TABLE public.chat_history ADD COLUMN IF NOT EXISTS workflow_id varchar;
ALTER TABLE public.chat_history ADD COLUMN IF NOT EXISTS feedback smallint;
ALTER TABLE public.chat_history ADD COLUMN IF NOT EXISTS feedback_note text;
ALTER TABLE public.chat_history ADD COLUMN IF NOT EXISTS feedback_at timestamptz;
CREATE INDEX IF NOT EXISTS chat_history_trace ON public.chat_history (trace_id);
ALTER TABLE public.chat_history ADD COLUMN IF NOT EXISTS routed_from varchar;
CREATE TABLE IF NOT EXISTS public.chat_history_settings (
    workspace_id varchar PRIMARY KEY, retention_days integer NOT NULL, updated_by varchar,
    updated_at timestamptz DEFAULT now());
"""

FOLLOW_UP_TURNS = int(os.getenv("CHAT_FOLLOW_UP_TURNS", "3"))
FOLLOW_UP_MINUTES = int(os.getenv("CHAT_FOLLOW_UP_MINUTES", "30"))
MIN_DAYS, MAX_DAYS = 1, 3650  # 0 = keep forever

_ready = False
_lock = threading.Lock()
_last_purge = {"at": 0.0}


def default_days() -> int:
    """0 = keep forever (the default)."""
    try:
        days = int(os.getenv("CHAT_HISTORY_DAYS", "0"))
    except ValueError:
        return 0
    return 0 if days <= 0 else max(MIN_DAYS, min(MAX_DAYS, days))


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
                cur.execute(DDL)
            _ready = True


# ------------------------------------------------------------------ masking
_ENCRYPTED = re.compile(r"enc:v\d+:[a-z_]+:[A-Za-z0-9_\-]+")


def mask(text: Optional[str]) -> Optional[str]:
    """One-way: sensitive values become their kind. Never stores anything that can be turned back."""
    if not text:
        return text
    from privacy.mask import redact_text
    text = _ENCRYPTED.sub("[encrypted]", str(text))
    try:
        return redact_text(text)
    except Exception:
        return "[not saved: couldn't mask this text]"


def channel_of(key: str) -> Optional[str]:
    """Where a chat came from, by its session key. None = don't save (test runs)."""
    prefix = (key or "").split(":", 1)[0]
    if prefix == "eval":
        return None
    return {"telegram": "telegram", "whatsapp": "whatsapp", "try": "try"}.get(prefix, "web")


def _email(user: Any) -> str:
    v = getattr(user, "email", None) or (user.get("email") if isinstance(user, dict) else None)
    return str(v or "")


# ------------------------------------------------------------------ write
def record(workspace_id: str, key: str, user: Any, question: str, reply: Dict[str, Any],
           department_id: Optional[str], seconds: float,
           conversation_id: Optional[str] = None, edited_from: Optional[int] = None) -> Optional[Tuple[int, str]]:
    """Save one exchange (masked). Returns (id, conversation_id). Best effort: never breaks answering."""
    channel = channel_of(key)
    if channel is None or reply.get("type") == "need_department":
        return None
    try:
        ensure_tables()
        outcome = ("refused" if reply.get("type") == "refused" else "error" if reply.get("type") == "error"
                   else "no_documents" if reply.get("no_documents") else "answered")
        if conversation_id == "new":
            conversation = str(uuid.uuid4())
        elif conversation_id and _owns(conversation_id, key, workspace_id,
                                       None if reply.get("routed_from") else department_id,
                                       any_department=bool(reply.get("routed_from"))):
            conversation = conversation_id  # a routed answer stays in the chat it was asked from
        else:
            prev = recent_turns(key, workspace_id, department_id, 1)
            conversation = prev[-1]["conversation_id"] if prev else str(uuid.uuid4())
        sources = [{"n": s.get("n"), "title": s.get("title")} for s in (reply.get("sources") or [])][:10]
        with _store().cursor() as cur:
            cur.execute(
                "INSERT INTO public.chat_history (workspace_id, conversation_id, user_key, user_email, channel, "
                "department_id, department_name, question, answer, outcome, belongs_to, terms_used, sql, sources, "
                "seconds, rewritten, edited_from, trace_id, workflow_id, routed_from) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
                (workspace_id, conversation, key, _email(user) or key,
                 channel, department_id, reply.get("department"), mask(question)[:4000],
                 (mask(reply.get("text")) or "")[:8000], outcome, reply.get("belongs_to"),
                 json.dumps(reply.get("terms_used") or []), mask(reply.get("sql")), json.dumps(sources),
                 round(float(seconds), 1), mask(reply.get("rewritten")), edited_from, reply.get("trace_id"),
                 reply.get("workflow_id"), reply.get("routed_from")))
            row = cur.fetchone()
        _note_masking(question, reply.get("department"))
        _maybe_purge()
        return int(row["id"] if isinstance(row, dict) else row[0]), conversation
    except Exception as exc:
        print(f"[Chat history] couldn't save: {exc}")
        return None


def _note_masking(question: str, department: Optional[str]) -> None:
    """Guardrail event when a question carried sensitive values (masked before saving)."""
    masked = mask(question) or ""
    kinds = sorted(set(re.findall(r"\[([A-Z][A-Z_]+)\]", masked)) - set(re.findall(r"\[([A-Z][A-Z_]+)\]", question)))
    if kinds or "[encrypted]" in masked:
        try:
            from observability import trace
            trace.guard("pii_masked", ", ".join(kinds or ["encrypted"]), department)
        except Exception:
            pass


def set_feedback(history_id: int, key_list: List[str], workspace_id: str, rating: int,
                 note: Optional[str] = None) -> bool:
    """👍 (1) / 👎 (-1) / clear (0) on one of the person's own answers. The note is masked."""
    if rating not in (-1, 0, 1):
        raise ValueError("rating must be 1, -1 or 0")
    ensure_tables()
    with _store().cursor() as cur:
        cur.execute("UPDATE public.chat_history SET feedback=%s, feedback_note=%s, feedback_at=now() "
                    "WHERE id=%s AND workspace_id=%s AND user_key = ANY(%s)",
                    (rating or None, mask((note or "").strip()[:1000]) or None if rating else None, int(history_id),
                     workspace_id, list(key_list)))
        return cur.rowcount > 0


# ------------------------------------------------------------------ follow-ups
def recent_turns(key: str, workspace_id: str, department_id: Optional[str], n: int = FOLLOW_UP_TURNS,
                 minutes: int = FOLLOW_UP_MINUTES) -> List[Dict[str, Any]]:
    """The person's last answered or refused turns in THIS department within the window, oldest first.
    Another department's turns are never returned, so nothing crosses department limits."""
    if not key or n <= 0 or channel_of(key) is None:
        return []
    ensure_tables()
    with _store().cursor() as cur:
        cur.execute("SELECT conversation_id, question, answer, outcome, rewritten, department_id FROM public.chat_history "
                    "WHERE user_key=%s AND workspace_id=%s AND department_id IS NOT DISTINCT FROM %s AND NOT superseded "
                    "AND at > now() - (%s || ' minutes')::interval ORDER BY at DESC, id DESC LIMIT %s",
                    (key, workspace_id, department_id, str(int(minutes)), n))
        rows = [dict(r) for r in cur.fetchall()]
    # a department switch in between ends the conversation
    with _store().cursor() as cur:
        cur.execute("SELECT department_id FROM public.chat_history WHERE user_key=%s AND workspace_id=%s "
                    "AND routed_from IS NULL ORDER BY at DESC, id DESC LIMIT 1", (key, workspace_id))
        last = cur.fetchone()
    if last and (last["department_id"] if isinstance(last, dict) else last[0]) != department_id:
        return []
    return list(reversed(rows))


def _owns(conversation_id: str, key: str, workspace_id: str, department_id: Optional[str],
          any_department: bool = False) -> bool:
    with _store().cursor() as cur:
        cur.execute("SELECT 1 FROM public.chat_history WHERE conversation_id=%s AND user_key=%s AND workspace_id=%s "
                    + ("" if any_department else "AND department_id IS NOT DISTINCT FROM %s ") + "LIMIT 1",
                    (conversation_id, key, workspace_id) + (() if any_department else (department_id,)))
        return cur.fetchone() is not None


def conversation_turns(conversation_id: str, key: str, workspace_id: str, department_id: Optional[str],
                       n: int = FOLLOW_UP_TURNS) -> List[Dict[str, Any]]:
    """The last turns of a chat the person reopened: only theirs, only in the department they're in now."""
    ensure_tables()
    with _store().cursor() as cur:
        cur.execute("SELECT conversation_id, question, answer, outcome, rewritten FROM public.chat_history "
                    "WHERE conversation_id=%s AND user_key=%s AND workspace_id=%s AND NOT superseded "
                    "AND department_id IS NOT DISTINCT FROM %s ORDER BY at DESC, id DESC LIMIT %s",
                    (conversation_id, key, workspace_id, department_id, n))
        return list(reversed([dict(r) for r in cur.fetchall()]))


def supersede(edit_of: int, key: str, workspace_id: str) -> str:
    """The person edits one of their questions: it and the later turns of that chat are set aside.
    Returns the chat's conversation_id. Only their own question, in this workspace."""
    ensure_tables()
    with _store().cursor() as cur:
        cur.execute("SELECT conversation_id, at, id FROM public.chat_history WHERE id=%s AND user_key=%s "
                    "AND workspace_id=%s", (int(edit_of), key, workspace_id))
        row = cur.fetchone()
        if not row:
            raise PermissionError("You can only edit your own questions.")
        conv = row["conversation_id"]
        cur.execute("UPDATE public.chat_history SET superseded=true WHERE conversation_id=%s AND user_key=%s "
                    "AND workspace_id=%s AND (at, id) >= (%s, %s)", (conv, key, workspace_id, row["at"], row["id"]))
    return conv


def turns_text(turns: List[Dict[str, Any]]) -> str:
    out = []
    for t in turns:
        out.append(f"Q: {t.get('rewritten') or t['question']}\nA: {(t.get('answer') or '')[:400]}")
    return "\n".join(out)


# ------------------------------------------------------------------ read
def _rows(sql: str, args: tuple) -> List[Dict[str, Any]]:
    ensure_tables()
    with _store().cursor() as cur:
        cur.execute(sql, args)
        out = []
        for r in cur.fetchall():
            d = dict(r)
            if d.get("at") is not None and hasattr(d["at"], "isoformat"):
                d["at"] = d["at"].isoformat()
            if d.get("seconds") is not None:
                d["seconds"] = float(d["seconds"])
            out.append(d)
        return out


def mine(key_list: List[str], workspace_id: str, limit: int = 100) -> List[Dict[str, Any]]:
    """A person's own chats, newest first (web and Try-it keys of that person)."""
    if not key_list:
        return []
    return _rows("SELECT id, at, conversation_id, channel, department_id, department_name, question, answer, outcome, "
                 "belongs_to, terms_used, sources, seconds, rewritten, superseded, edited_from, feedback, routed_from "
                 "FROM public.chat_history "
                 "WHERE workspace_id=%s AND user_key = ANY(%s) ORDER BY at DESC, id DESC LIMIT %s",
                 (workspace_id, list(key_list), min(int(limit), 500)))


def delete_mine(key_list: List[str], workspace_id: str) -> int:
    ensure_tables()
    with _store().cursor() as cur:
        cur.execute("DELETE FROM public.chat_history WHERE workspace_id=%s AND user_key = ANY(%s)",
                    (workspace_id, list(key_list)))
        return cur.rowcount


def search(workspace_id: str, department_id: Optional[str] = None, outcome: Optional[str] = None,
           channel: Optional[str] = None, user: Optional[str] = None, text: Optional[str] = None,
           days: int = 30, limit: int = 100, offset: int = 0) -> Dict[str, Any]:
    where, args = ["workspace_id=%s", "at > now() - (%s || ' days')::interval"], [workspace_id, str(int(days))]
    if department_id:
        where.append("department_id=%s"); args.append(department_id)
    if outcome:
        where.append("outcome=%s"); args.append(outcome)
    if channel:
        where.append("channel=%s"); args.append(channel)
    if user:
        where.append("(user_email ILIKE %s OR user_key ILIKE %s)"); args += [f"%{user}%", f"%{user}%"]
    if text:
        where.append("(question ILIKE %s OR answer ILIKE %s)"); args += [f"%{text}%", f"%{text}%"]
    w = " AND ".join(where)
    total = _rows(f"SELECT COUNT(*) AS n FROM public.chat_history WHERE {w}", tuple(args))[0]["n"]
    items = _rows(f"SELECT * FROM public.chat_history WHERE {w} ORDER BY at DESC, id DESC LIMIT %s OFFSET %s",
                  tuple(args) + (min(int(limit), 500), max(int(offset), 0)))
    return {"total": int(total), "items": items}


def insights(workspace_id: str, days: int = 30) -> Dict[str, Any]:
    """Where departments fall short: refused questions (and where they were sent), questions that couldn't be
    answered, policy questions without documents, slowest answers, and activity per department."""
    d = (workspace_id, str(int(days)))
    base = "FROM public.chat_history WHERE workspace_id=%s AND at > now() - (%s || ' days')::interval"
    per_dept = _rows(f"SELECT department_name, COUNT(*) AS chats, "
                     f"COUNT(*) FILTER (WHERE outcome='answered') AS answered, "
                     f"COUNT(*) FILTER (WHERE outcome='refused') AS refused, "
                     f"COUNT(*) FILTER (WHERE outcome IN ('error','no_documents')) AS unanswered, "
                     f"COUNT(*) FILTER (WHERE edited_from IS NOT NULL) AS edited, "
                     f"COUNT(*) FILTER (WHERE routed_from IS NOT NULL) AS routed_in, "
                     f"ROUND(AVG(seconds)::numeric, 1) AS avg_seconds, COUNT(DISTINCT COALESCE(user_email, user_key)) AS people "
                     f"{base} GROUP BY department_name ORDER BY chats DESC", d)
    for r in per_dept:
        r["avg_seconds"] = float(r["avg_seconds"]) if r["avg_seconds"] is not None else None
    refused = _rows(f"SELECT department_name, belongs_to, COUNT(*) AS n, "
                    f"(ARRAY_AGG(question ORDER BY at DESC))[1:3] AS examples "
                    f"{base} AND outcome='refused' GROUP BY department_name, belongs_to ORDER BY n DESC LIMIT 20", d)
    unanswered = _rows(f"SELECT department_name, outcome, question, answer, at {base} "
                       f"AND outcome IN ('error','no_documents') ORDER BY at DESC LIMIT 20", d)
    slow = _rows(f"SELECT department_name, question, seconds, at {base} AND seconds IS NOT NULL "
                 f"ORDER BY seconds DESC LIMIT 10", d)
    totals = _rows(f"SELECT COUNT(*) AS chats, COUNT(DISTINCT COALESCE(user_email, user_key)) AS people, "
                   f"COUNT(*) FILTER (WHERE outcome='refused') AS refused, "
                   f"COUNT(*) FILTER (WHERE outcome IN ('error','no_documents')) AS unanswered, "
                   f"COUNT(*) FILTER (WHERE edited_from IS NOT NULL) AS edited {base}", d)[0]
    rephrased = _rows("SELECT n.department_name, o.question AS original, o.outcome AS original_outcome, "
                      "o.answer AS original_answer, n.question AS edited, n.outcome AS edited_outcome, n.at "
                      "FROM public.chat_history n JOIN public.chat_history o ON o.id = n.edited_from "
                      "WHERE n.workspace_id=%s AND n.at > now() - (%s || ' days')::interval "
                      "ORDER BY n.at DESC LIMIT 20", d)
    return {"days": int(days), "totals": totals, "departments": per_dept, "refused": refused,
            "unanswered": unanswered, "slowest": slow, "rephrased": rephrased}


# ------------------------------------------------------------------ retention
def retention_days(workspace_id: str) -> int:
    ensure_tables()
    with _store().cursor() as cur:
        cur.execute("SELECT retention_days FROM public.chat_history_settings WHERE workspace_id=%s", (workspace_id,))
        r = cur.fetchone()
    return int(r["retention_days"] if isinstance(r, dict) else r[0]) if r else default_days()


def set_retention(workspace_id: str, days: int, by: str) -> int:
    days = int(days)
    if days != 0 and not MIN_DAYS <= days <= MAX_DAYS:
        raise ValueError(f"Keep chats forever (0) or between {MIN_DAYS} and {MAX_DAYS} days.")
    ensure_tables()
    with _store().cursor() as cur:
        cur.execute("INSERT INTO public.chat_history_settings (workspace_id, retention_days, updated_by) "
                    "VALUES (%s,%s,%s) ON CONFLICT (workspace_id) DO UPDATE SET retention_days=EXCLUDED.retention_days, "
                    "updated_by=EXCLUDED.updated_by, updated_at=now()", (workspace_id, days, by))
    purge()
    return days


def purge() -> int:
    """Delete chats older than each workspace's limit, where one is set (0 = keep forever)."""
    ensure_tables()
    with _store().cursor() as cur:
        cur.execute("DELETE FROM public.chat_history h USING (SELECT DISTINCT workspace_id FROM public.chat_history) w "
                    "LEFT JOIN public.chat_history_settings s ON s.workspace_id = w.workspace_id "
                    "WHERE h.workspace_id = w.workspace_id AND COALESCE(s.retention_days, %s) > 0 "
                    "AND h.at < now() - (COALESCE(s.retention_days, %s) || ' days')::interval",
                    (default_days(), default_days()))
        n = cur.rowcount
    _last_purge["at"] = time.time()
    if n:
        print(f"[Chat history] deleted {n} chat(s) past their retention")
    return n


def _maybe_purge() -> None:
    if time.time() - _last_purge["at"] > 24 * 3600:
        _last_purge["at"] = time.time()
        threading.Thread(target=lambda: _safe(purge), daemon=True).start()


def _safe(fn) -> None:
    try:
        fn()
    except Exception as exc:
        print(f"[Chat history] clean-up failed: {exc}")

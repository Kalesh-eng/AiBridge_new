"""AI call tracing: every model call is logged (agent, purpose, time, size, tokens, cost, error) and linked to
what it served, so any answer can be traced step by step.

- A department-assistant question sets trace_id (gatekeeper and document steps run in that context).
- The agent runtime sets workflow_id / task_id while an agent (Sarah, Quinn, Maya…) works on a task.
- llm.complete() calls log_call() after every call; prompts and replies are NOT stored (only their sizes),
  so the log can't leak data. Guardrail events (blocked SQL…) go to guard().
Writing is best effort and never slows or breaks answering.
"""
from __future__ import annotations

import contextvars
import json
import threading
from typing import Any, Dict, Optional

_ctx: contextvars.ContextVar[Dict[str, Any]] = contextvars.ContextVar("aibridge_trace", default={})

DDL = """
CREATE TABLE IF NOT EXISTS public.ai_calls (
    id bigserial PRIMARY KEY, at timestamptz NOT NULL DEFAULT now(), trace_id varchar, workflow_id varchar,
    task_id varchar, workspace_id varchar, agent varchar, purpose varchar, provider varchar, model varchar,
    ms integer, prompt_chars integer, reply_chars integer, input_tokens integer, output_tokens integer,
    cost_usd numeric(14, 8), ok boolean NOT NULL DEFAULT true, error text);
CREATE INDEX IF NOT EXISTS ai_calls_at ON public.ai_calls (at DESC);
CREATE INDEX IF NOT EXISTS ai_calls_trace ON public.ai_calls (trace_id);
CREATE INDEX IF NOT EXISTS ai_calls_workflow ON public.ai_calls (workflow_id);
CREATE TABLE IF NOT EXISTS public.ai_guard_events (
    id bigserial PRIMARY KEY, at timestamptz NOT NULL DEFAULT now(), workspace_id varchar, department varchar,
    kind varchar NOT NULL, detail text, trace_id varchar, workflow_id varchar);
CREATE INDEX IF NOT EXISTS ai_guard_events_at ON public.ai_guard_events (at DESC);
"""

_ready = False
_lock = threading.Lock()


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


# ------------------------------------------------------------------ context
def current() -> Dict[str, Any]:
    return dict(_ctx.get() or {})


def bind(**values: Any) -> contextvars.Token:
    """Add values (trace_id, workflow_id, task_id, workspace_id, department) to the current context."""
    merged = {**(_ctx.get() or {}), **{k: v for k, v in values.items() if v is not None}}
    return _ctx.set(merged)


def reset(token: contextvars.Token) -> None:
    try:
        _ctx.reset(token)
    except (ValueError, RuntimeError):
        pass


# ------------------------------------------------------------------ write
def log_call(agent: str, purpose: str, ms: int, prompt_chars: int, reply_chars: int, ok: bool = True,
             error: Optional[str] = None, usage: Optional[Dict[str, Any]] = None) -> None:
    ctx = current()
    usage = usage or {}
    try:
        ensure_tables()
        with _store().cursor() as cur:
            cur.execute(
                "INSERT INTO public.ai_calls (trace_id, workflow_id, task_id, workspace_id, agent, purpose, provider, "
                "model, ms, prompt_chars, reply_chars, input_tokens, output_tokens, cost_usd, ok, error) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (ctx.get("trace_id"), ctx.get("workflow_id"), ctx.get("task_id"), ctx.get("workspace_id"),
                 (agent or "?")[:80], (purpose or "")[:80], usage.get("provider"), usage.get("model"), int(ms),
                 int(prompt_chars), int(reply_chars), usage.get("input_tokens"), usage.get("output_tokens"),
                 usage.get("cost_usd"), bool(ok), (error or None) and str(error)[:500]))
    except Exception as exc:
        print(f"[Observability] couldn't log AI call: {exc}")


def guard(kind: str, detail: str = "", department: Optional[str] = None) -> None:
    """A guardrail did its job: scope_blocked, unsafe_sql, pii_masked… (detail is masked)."""
    ctx = current()
    try:
        from privacy.mask import redact_text
        detail = redact_text(str(detail or ""))[:1000]
    except Exception:
        detail = ""
    try:
        ensure_tables()
        with _store().cursor() as cur:
            cur.execute("INSERT INTO public.ai_guard_events (workspace_id, department, kind, detail, trace_id, "
                        "workflow_id) VALUES (%s,%s,%s,%s,%s,%s)",
                        (ctx.get("workspace_id"), department or ctx.get("department"), kind[:40], detail,
                         ctx.get("trace_id"), ctx.get("workflow_id")))
    except Exception as exc:
        print(f"[Observability] couldn't log guard event: {exc}")


def to_json(value: Any) -> str:
    return json.dumps(value, default=str)

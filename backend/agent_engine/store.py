"""Durable state on AIBridge's EXISTING tables (no new tables).

  public.ai_agents    live status per agent (status, current_task, tasks_today ...)
  public.agent_tasks  the work queue; engine rows carry metadata.engine = 'aibridge-agents'
  public.hil_queue    approvals — the same table Mission Control's HIL tab shows
  public.agent_comms  activity feed — Mission Control's Comms tab

Timestamps use the database's NOW(), exactly like the existing code, so
Mission Control shows them consistently.
"""
from __future__ import annotations

import datetime as dt
import decimal
import json
import os
import threading
import uuid
from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Optional

import psycopg2
import psycopg2.extras
import psycopg2.pool

from .config import DEFAULT_AGENT_NAMES, settings

ENGINE_TAG = "aibridge-agents"
TERMINAL = ("done", "failed", "rejected", "cancelled")
OPEN = ("queued", "running", "waiting_approval")


def _jsonable(value: Any) -> Any:
    if isinstance(value, (dt.datetime, dt.date)):
        return value.isoformat()
    if isinstance(value, decimal.Decimal):
        return float(value)
    if isinstance(value, uuid.UUID):
        return str(value)
    return value


def _row(row: Optional[dict]) -> Optional[dict]:
    if row is None:
        return None
    return {k: _jsonable(v) for k, v in dict(row).items()}


def _dumps(obj: Any) -> str:
    return json.dumps(obj, default=_jsonable)


class Store:
    def __init__(self) -> None:
        self._pool: Optional[psycopg2.pool.ThreadedConnectionPool] = None
        self._lock = threading.Lock()
        # psycopg2's pool raises "connection pool exhausted" instead of waiting,
        # so a semaphore makes callers queue for a free connection.
        self._slots: Optional[threading.BoundedSemaphore] = None
        self.agent_ids: Dict[str, str] = {}     # engine key -> ai_agents.id
        self.agent_names: Dict[str, str] = {}   # engine key -> ai_agents.name

    # ------------------------------------------------------------- plumbing
    def open(self) -> None:
        with self._lock:
            if self._pool is None:
                size = max(2, int(os.getenv("AGENT_PG_POOL_MAX", "12")))
                self._slots = threading.BoundedSemaphore(size)
                self._pool = psycopg2.pool.ThreadedConnectionPool(
                    1, size,
                    host=settings.pg_host, port=settings.pg_port, dbname=settings.pg_db,
                    user=settings.pg_user, password=settings.pg_password,
                    connect_timeout=10,
                )

    def close(self) -> None:
        with self._lock:
            if self._pool is not None:
                self._pool.closeall()
                self._pool = None

    @contextmanager
    def cursor(self) -> Iterator[psycopg2.extras.RealDictCursor]:
        self.open()
        if not self._slots.acquire(timeout=60):
            raise RuntimeError("timed out waiting for a database connection")
        try:
            conn = self._pool.getconn()
            try:
                with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                    yield cur
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                # a connection broken by a restarted database is dropped, not reused
                self._pool.putconn(conn, close=bool(conn.closed))
        finally:
            self._slots.release()

    @contextmanager
    def app_cursor(self) -> Iterator[psycopg2.extras.RealDictCursor]:
        """The app database (DATABASE_URL: users, connectors, pipelines). Often the
        same database as the agent tables, but not necessarily."""
        url = os.getenv("DATABASE_URL", "")
        if not url:
            with self.cursor() as cur:
                yield cur
            return
        for driver in ("+psycopg2", "+asyncpg", "+pg8000"):
            url = url.replace(driver, "")
        conn = psycopg2.connect(url, connect_timeout=10)
        try:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                yield cur
            conn.commit()
        finally:
            conn.close()

    def ping(self) -> bool:
        with self.cursor() as cur:
            cur.execute("SELECT 1")
        return True

    # --------------------------------------------------------------- agents
    def load_agents(self, keys: List[str]) -> List[str]:
        """Map engine keys to ai_agents rows by name. Returns keys with no row."""
        with self.cursor() as cur:
            cur.execute("SELECT id, name FROM public.ai_agents")
            rows = cur.fetchall()
        by_name = {str(r["name"]).strip().lower(): (str(r["id"]), r["name"]) for r in rows}
        missing = []
        for key in keys:
            for candidate in settings.agent_names.get(key, DEFAULT_AGENT_NAMES.get(key, [key])):
                hit = by_name.get(candidate.lower())
                if hit:
                    self.agent_ids[key], self.agent_names[key] = hit
                    break
            else:
                missing.append(key)
        return missing

    def display(self, key: str) -> str:
        return self.agent_names.get(key) or key

    def set_agent_status(self, key: str, status: str, current_task: Optional[str],
                         finished: bool = False) -> Optional[dict]:
        agent_id = self.agent_ids.get(key)
        if not agent_id:
            return None
        bump = ", tasks_today = COALESCE(tasks_today,0)+1, tasks_total = COALESCE(tasks_total,0)+1" if finished else ""
        with self.cursor() as cur:
            cur.execute(
                f"UPDATE public.ai_agents SET status=%s, current_task=%s, last_active=NOW(){bump} "
                "WHERE id=%s RETURNING id, name, role, emoji, status, layer, current_task, "
                "tasks_today, tasks_total, last_active",
                (status, (current_task or None) and current_task[:500], agent_id),
            )
            return _row(cur.fetchone())

    def reset_daily_counts(self) -> None:
        with self.cursor() as cur:
            cur.execute("UPDATE public.ai_agents SET tasks_today = 0")

    def reset_stale_status(self) -> None:
        """On startup no task is running, so nobody should still look busy."""
        ids = list(self.agent_ids.values())
        if not ids:
            return
        with self.cursor() as cur:
            cur.execute(
                "UPDATE public.ai_agents SET status='online', current_task=NULL "
                "WHERE id = ANY(%s::uuid[]) AND status IN ('busy','error','waiting')",
                (ids,),
            )

    # ---------------------------------------------------------------- tasks
    def _task_view(self, row: Optional[dict]) -> Optional[dict]:
        """Flatten an agent_tasks row into the engine's task shape."""
        row = _row(row)
        if row is None:
            return None
        meta = row.get("metadata") or {}
        if isinstance(meta, str):
            meta = json.loads(meta)
        result = row.get("result")
        if isinstance(result, str):
            try:
                result = json.loads(result)
            except ValueError:
                result = {"text": result}
        return {
            "id": row["id"],
            "agent": meta.get("agent_key"),
            "agent_name": row.get("agent_name"),
            "kind": row.get("task_type"),
            "title": row.get("description") or "",
            "status": row.get("status"),
            "stage": meta.get("stage", "start"),
            "workflow_id": meta.get("workflow_id") or row["id"],
            "parent_id": meta.get("parent_id"),
            "payload": meta.get("payload") or {},
            "created_by": meta.get("created_by") or {},
            "org_id": meta.get("org_id"),
            "attempts": meta.get("attempts", 0),
            "result": result,
            "error": row.get("error"),
            "hil_required": row.get("hil_required"),
            "hil_approved": row.get("hil_approved"),
            "created_at": row.get("created_at"),
            "started_at": row.get("started_at"),
            "completed_at": row.get("completed_at"),
        }

    def ui_task(self, task: dict) -> dict:
        """The shape Mission Control's timeline expects (task_update events)."""
        return {
            "id": task["id"],
            "agent_name": task.get("agent_name"),
            "task_type": task.get("kind"),
            "description": task.get("title"),
            "status": task.get("status"),
            "hil_required": task.get("hil_required"),
            "hil_approved": task.get("hil_approved"),
            "created_at": task.get("created_at"),
        }

    def create_task(self, agent: str, kind: str, payload: Dict[str, Any], title: str,
                    workflow_id: Optional[str] = None, parent_id: Optional[str] = None,
                    created_by: Optional[dict] = None, org_id: Optional[str] = None,
                    stage: str = "start") -> dict:
        task_id = str(uuid.uuid4())
        meta = {
            "engine": ENGINE_TAG, "agent_key": agent, "workflow_id": workflow_id or task_id,
            "parent_id": parent_id, "stage": stage, "payload": payload or {},
            "created_by": created_by or {}, "org_id": org_id, "attempts": 0,
        }
        with self.cursor() as cur:
            cur.execute(
                "INSERT INTO public.agent_tasks (id, agent_id, agent_name, task_type, description, status, "
                "hil_required, hil_approved, metadata, created_at) "
                "VALUES (%s, %s, %s, %s, %s, 'queued', false, false, %s::jsonb, NOW()) RETURNING *",
                (task_id, self.agent_ids.get(agent), self.display(agent), kind[:100],
                 (title or kind)[:1000], _dumps(meta)),
            )
            return self._task_view(cur.fetchone())

    def get_task(self, task_id: str) -> Optional[dict]:
        with self.cursor() as cur:
            cur.execute("SELECT * FROM public.agent_tasks WHERE id=%s", (task_id,))
            return self._task_view(cur.fetchone())

    def claim_next(self, agent: str) -> Optional[dict]:
        """Atomically take the oldest queued engine task for this agent."""
        with self.cursor() as cur:
            cur.execute(
                """
                UPDATE public.agent_tasks t
                   SET status='running', started_at=COALESCE(t.started_at, NOW()),
                       metadata = jsonb_set(t.metadata, '{attempts}',
                                  to_jsonb(COALESCE((t.metadata->>'attempts')::int,0)+1))
                 WHERE t.id = (
                     SELECT id FROM public.agent_tasks
                      WHERE status='queued'
                        AND metadata->>'engine' = %s
                        AND metadata->>'agent_key' = %s
                      ORDER BY created_at
                      FOR UPDATE SKIP LOCKED
                      LIMIT 1)
                RETURNING t.*
                """,
                (ENGINE_TAG, agent),
            )
            return self._task_view(cur.fetchone())

    def update_task(self, task_id: str, status: Optional[str] = None, result: Any = None,
                    error: Optional[str] = None, stage: Optional[str] = None,
                    payload: Optional[dict] = None, hil_required: Optional[bool] = None,
                    hil_approved: Optional[bool] = None, approved_by: Optional[str] = None) -> Optional[dict]:
        sets, args = [], []
        if status is not None:
            sets.append("status=%s"); args.append(status)
            if status in TERMINAL:
                sets.append("completed_at=NOW()")
        if result is not None:
            sets.append("result=%s"); args.append(_dumps(result))
        if error is not None:
            sets.append("error=%s"); args.append(error[:4000])
        meta_expr, meta_args = "metadata", []
        if stage is not None:
            meta_expr = f"jsonb_set({meta_expr}, '{{stage}}', to_jsonb(%s::text))"; meta_args.append(stage)
        if payload is not None:
            meta_expr = f"jsonb_set({meta_expr}, '{{payload}}', %s::jsonb)"; meta_args.append(_dumps(payload))
        if meta_args:
            sets.append(f"metadata = {meta_expr}"); args.extend(meta_args)
        if hil_required is not None:
            sets.append("hil_required=%s"); args.append(hil_required)
        if hil_approved is not None:
            sets.append("hil_approved=%s"); args.append(hil_approved)
            if approved_by is not None:
                sets.append("hil_approved_by=%s"); args.append(approved_by[:100])
                sets.append("hil_approved_at=NOW()")
        if not sets:
            return self.get_task(task_id)
        args.append(task_id)
        with self.cursor() as cur:
            cur.execute(f"UPDATE public.agent_tasks SET {', '.join(sets)} WHERE id=%s RETURNING *", args)
            return self._task_view(cur.fetchone())

    def list_tasks(self, workflow_id: Optional[str] = None, agent: Optional[str] = None,
                   status: Optional[str] = None, limit: int = 50, org: Optional[str] = None) -> List[dict]:
        where, args = ["metadata->>'engine' = %s"], [ENGINE_TAG]
        if org:  # one business's work, plus install-wide system work (no business)
            where.append("(metadata->>'org_id' = %s OR metadata->>'org_id' IS NULL)"); args.append(org)
        if workflow_id:
            where.append("metadata->>'workflow_id' = %s"); args.append(workflow_id)
        if agent:
            where.append("metadata->>'agent_key' = %s"); args.append(agent)
        if status:
            where.append("status = ANY(%s)"); args.append(status.split(","))
        order = "created_at ASC" if workflow_id else "created_at DESC"
        args.append(max(1, min(limit, 500)))
        with self.cursor() as cur:
            cur.execute(f"SELECT * FROM public.agent_tasks WHERE {' AND '.join(where)} "
                        f"ORDER BY {order} LIMIT %s", args)
            return [self._task_view(r) for r in cur.fetchall()]

    def open_counts(self) -> Dict[str, Dict[str, int]]:
        with self.cursor() as cur:
            cur.execute(
                "SELECT metadata->>'agent_key' AS agent, status, COUNT(*) AS n FROM public.agent_tasks "
                "WHERE metadata->>'engine' = %s AND status = ANY(%s) GROUP BY 1, 2",
                (ENGINE_TAG, list(OPEN)),
            )
            out: Dict[str, Dict[str, int]] = {}
            for r in cur.fetchall():
                out.setdefault(r["agent"], {})[r["status"]] = int(r["n"])
            return out

    def has_open_task(self, agent: str, kind: str) -> bool:
        with self.cursor() as cur:
            cur.execute(
                "SELECT 1 FROM public.agent_tasks WHERE metadata->>'engine'=%s AND metadata->>'agent_key'=%s "
                "AND task_type=%s AND status IN ('queued','running') LIMIT 1",
                (ENGINE_TAG, agent, kind),
            )
            return cur.fetchone() is not None

    def stats_since_hours(self, hours: int = 24) -> Dict[str, int]:
        with self.cursor() as cur:
            cur.execute(
                "SELECT status, COUNT(*) AS n FROM public.agent_tasks WHERE metadata->>'engine'=%s "
                "AND created_at >= NOW() - (%s || ' hours')::interval GROUP BY status",
                (ENGINE_TAG, str(hours)),
            )
            return {r["status"]: int(r["n"]) for r in cur.fetchall()}

    def requeue_interrupted(self) -> int:
        with self.cursor() as cur:
            cur.execute(
                "UPDATE public.agent_tasks SET status='queued' WHERE status='running' AND metadata->>'engine'=%s",
                (ENGINE_TAG,),
            )
            return cur.rowcount or 0

    # ------------------------------------------------------------ approvals
    def ui_hil(self, row: dict) -> dict:
        row = dict(row)
        payload = row.get("payload") or {}
        if isinstance(payload, str):
            payload = json.loads(payload)
        row["payload"] = payload
        row["details"] = payload.get("details")
        return row

    def create_approval(self, task: dict, title: str, summary: str, details: dict,
                        next_stage: str, reject_stage: Optional[str], risk: str) -> dict:
        hil_id = str(uuid.uuid4())
        payload = {"engine": ENGINE_TAG, "details": details, "next_stage": next_stage,
                   "reject_stage": reject_stage, "workflow_id": task["workflow_id"],
                   "agent_key": task["agent"], "org_id": task.get("org_id")}
        with self.cursor() as cur:
            cur.execute(
                "INSERT INTO public.hil_queue (id, agent_id, agent_name, task_id, title, description, "
                "risk_level, action_type, payload, status, created_at) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,'pending',NOW()) RETURNING *",
                (hil_id, self.agent_ids.get(task["agent"]), self.display(task["agent"]), task["id"],
                 title[:250], summary, risk, next_stage[:50], _dumps(payload)),
            )
            return self.ui_hil(_row(cur.fetchone()))

    def get_approval(self, hil_id: str) -> Optional[dict]:
        with self.cursor() as cur:
            cur.execute("SELECT * FROM public.hil_queue WHERE id=%s", (hil_id,))
            row = _row(cur.fetchone())
        return self.ui_hil(row) if row else None

    def decide_approval(self, hil_id: str, approved: bool, note: Optional[str] = None) -> Optional[dict]:
        """Mark pending -> approved/rejected. None if it wasn't pending."""
        status = "approved" if approved else "rejected"
        with self.cursor() as cur:
            cur.execute(
                "UPDATE public.hil_queue SET status=%s, response=%s, responded_at=NOW() "
                "WHERE id=%s AND status='pending' RETURNING *",
                (status, (note or status)[:250], hil_id),
            )
            row = _row(cur.fetchone())
        return self.ui_hil(row) if row else None

    def decided_unapplied(self) -> List[dict]:
        """Engine approvals decided outside the engine (e.g. Mission Control's
        existing respond endpoint) whose task is still waiting."""
        with self.cursor() as cur:
            cur.execute(
                """
                SELECT h.* FROM public.hil_queue h
                  JOIN public.agent_tasks t ON t.id = h.task_id
                 WHERE h.payload->>'engine' = %s
                   AND h.status IN ('approved','rejected')
                   AND t.status = 'waiting_approval'
                """,
                (ENGINE_TAG,),
            )
            return [self.ui_hil(_row(r)) for r in cur.fetchall()]

    def list_approvals(self, status: Optional[str] = "pending", limit: int = 50,
                       org: Optional[str] = None) -> List[dict]:
        where, args = ["payload->>'engine' = %s"], [ENGINE_TAG]
        if org:
            where.append("(payload->>'org_id' = %s OR payload->>'org_id' IS NULL)"); args.append(org)
        if status:
            where.append("status = ANY(%s)"); args.append(status.split(","))
        args.append(max(1, min(limit, 500)))
        with self.cursor() as cur:
            cur.execute(f"SELECT * FROM public.hil_queue WHERE {' AND '.join(where)} "
                        "ORDER BY created_at DESC LIMIT %s", args)
            return [self.ui_hil(_row(r)) for r in cur.fetchall()]

    # ---------------------------------------------------------------- comms
    def add_comm(self, from_agent: str, to_agent: str, message: str,
                 message_type: str = "update", priority: str = "normal") -> dict:
        try:
            from privacy import redact_line
            message = redact_line(message)
        except Exception:
            pass
        with self.cursor() as cur:
            cur.execute(
                "INSERT INTO public.agent_comms (id, from_agent, to_agent, message, message_type, priority, "
                "read, created_at) VALUES (%s,%s,%s,%s,%s,%s,false,NOW()) "
                "RETURNING from_agent, to_agent, message, message_type, priority, created_at",
                (str(uuid.uuid4()), from_agent[:100], to_agent[:100], message[:4000],
                 message_type[:50], priority[:20]),
            )
            return _row(cur.fetchone())


store = Store()

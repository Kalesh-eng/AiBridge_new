"""The engine: one worker per agent, the approval gate, live status, schedules."""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Type

from . import broadcast, hooks
from .base import AgentError, BaseAgent, Done, NeedApproval, TaskContext
from .config import settings
from .store import store

log = logging.getLogger("agent_engine")


class AgentRuntime:
    def __init__(self) -> None:
        self.agents: Dict[str, BaseAgent] = {}
        self._classes: List[Type[BaseAgent]] = []
        self._wake: Dict[str, asyncio.Event] = {}
        self._tasks: List[asyncio.Task] = []
        self._running = False
        self._last_monitor = 0.0
        self._last_dev_cycle_day: Optional[str] = None
        self._last_reset_day: Optional[str] = None
        self.missing_agents: List[str] = []
        self.client_rows: Dict[str, Dict[str, Any]] = {}

    # ------------------------------------------------------------ lifecycle
    def register(self, cls: Type[BaseAgent]) -> None:
        if cls not in self._classes:
            self._classes.append(cls)

    @property
    def running(self) -> bool:
        return self._running

    async def start(self) -> None:
        if self._running or not settings.enabled:
            return
        if not self._classes:
            from .agents import ALL_AGENTS

            for cls in ALL_AGENTS:
                self.register(cls)
        for cls in self._classes:
            agent = cls(self)
            self.agents[agent.id] = agent
            self._wake[agent.id] = asyncio.Event()

        await asyncio.to_thread(store.open)
        self.missing_agents = await asyncio.to_thread(store.load_agents, list(self.agents))
        if self.missing_agents:
            log.warning("[agents] no ai_agents row for: %s — their status won't show in Mission Control",
                        ", ".join(self.missing_agents))
        await self._load_client_agents()
        requeued = await asyncio.to_thread(store.requeue_interrupted)
        await asyncio.to_thread(store.reset_stale_status)

        self._running = True
        for key in self.agents:
            self._tasks.append(asyncio.create_task(self._worker(key), name=f"agent:{key}"))
        self._tasks.append(asyncio.create_task(self._scheduler(), name="agent:scheduler"))
        print(f"[Agents] engine online — {len(self.agents)} agents, {requeued} task(s) resumed")

    # ------------------------------------------------------ client agents
    async def _load_client_agents(self) -> None:
        """Specialists approved for client workspaces (knowledge.client_agents, status active)."""
        try:
            from knowledge import store as kb

            rows = await asyncio.to_thread(kb.list_client_agents, None, "active")
        except Exception as exc:
            log.warning("[agents] client specialists not loaded: %s", exc)
            return
        for row in rows:
            self._register_client_agent(row)

    def _register_client_agent(self, row: Dict[str, Any]) -> Optional[str]:
        from knowledge.agents import ClientAgent

        agent = ClientAgent(self, row)
        if agent.id in self.agents:
            return agent.id
        self.agents[agent.id] = agent
        self._wake[agent.id] = asyncio.Event()
        if row.get("ai_agent_id"):
            store.agent_ids[agent.id] = row["ai_agent_id"]
        store.agent_names[agent.id] = row["name"]
        self.client_rows[agent.id] = row
        return agent.id

    async def add_client_agent(self, row: Dict[str, Any]) -> None:
        """Bring a newly approved specialist online without a restart."""
        key = self._register_client_agent(row)
        if key and self._running and not any(t.get_name() == f"agent:{key}" for t in self._tasks):
            self._tasks.append(asyncio.create_task(self._worker(key), name=f"agent:{key}"))
            await self._status(key, "online", None)

    async def retire_client_agent(self, key: str) -> None:
        for t in self._tasks:
            if t.get_name() == f"agent:{key}":
                t.cancel()
        self.agents.pop(key, None)
        self.client_rows.pop(key, None)

    async def stop(self) -> None:
        self._running = False
        for t in self._tasks:
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()
        await asyncio.to_thread(store.close)

    # --------------------------------------------------------------- submit
    async def submit(self, agent: str, kind: str, payload: Optional[Dict[str, Any]] = None,
                     title: str = "", workflow_id: Optional[str] = None, parent_id: Optional[str] = None,
                     created_by: Optional[dict] = None, org_id: Optional[str] = None,
                     stage: str = "start") -> Dict[str, Any]:
        if agent not in self.agents:
            raise ValueError(f"unknown agent '{agent}'. Known: {', '.join(self.agents)}")
        if not org_id:  # which business this work belongs to: the asker's (so one business never sees another's)
            org_id = await asyncio.to_thread(_business_of, created_by) or (payload or {}).get("workspace_id")
        task = await asyncio.to_thread(store.create_task, agent, kind, payload or {}, title,
                                       workflow_id, parent_id, created_by, org_id, stage)
        await broadcast.send({"type": "task_update", "task": store.ui_task(task)})
        self._wake[agent].set()
        return task

    # --------------------------------------------------------------- worker
    async def _worker(self, key: str) -> None:
        agent, wake = self.agents[key], self._wake[key]
        while self._running:
            try:
                task = await asyncio.to_thread(store.claim_next, key)
            except Exception as exc:
                log.error("[agents] %s could not read its queue: %s", key, exc)
                await asyncio.sleep(5)
                continue
            if task is None:
                wake.clear()
                try:
                    await asyncio.wait_for(wake.wait(), timeout=5)
                except asyncio.TimeoutError:
                    pass
                continue
            await self._run(agent, task)

    async def _run(self, agent: BaseAgent, task: Dict[str, Any]) -> None:
        await self._status(agent.id, "busy", task["title"])
        await broadcast.send({"type": "task_update", "task": store.ui_task(task)})
        ctx = TaskContext(self, agent, task)
        failed = False
        try:
            from observability import trace as _trace
            _tok = _trace.bind(workflow_id=task.get("workflow_id"), task_id=task.get("id"))
        except Exception:
            _trace, _tok = None, None
        try:
            result = await asyncio.wait_for(agent.handle(ctx), timeout=agent.timeout_s)
            await self._apply(agent, task, result)
        except asyncio.CancelledError:
            raise
        except asyncio.TimeoutError:
            failed = True
            await self._fail(agent, task, f"timed out after {agent.timeout_s}s")
        except AgentError as exc:
            failed = True
            await self._fail(agent, task, str(exc))
        except Exception as exc:
            failed = True
            log.exception("[agents] %s crashed on %s", agent.id, task["id"])
            await self._fail(agent, task, f"{type(exc).__name__}: {exc}")
        finally:
            if _trace is not None and _tok is not None:
                _trace.reset(_tok)
            if not failed:
                await self._settle(agent.id, finished=True)

    async def _settle(self, key: str, finished: bool = False) -> None:
        """After a task: idle, or 'waiting' if something of theirs awaits approval."""
        counts = (await asyncio.to_thread(store.open_counts)).get(key, {})
        if counts.get("waiting_approval"):
            waiting = await asyncio.to_thread(store.list_tasks, None, key, "waiting_approval", 1)
            title = waiting[0]["title"] if waiting else ""
            await self._status(key, "waiting", f"Waiting for your approval: {title}", finished)
        else:
            await self._status(key, "online", None, finished)

    async def _apply(self, agent: BaseAgent, task: Dict[str, Any], result: Any) -> None:
        if isinstance(result, NeedApproval):
            partial = dict(task.get("result") or {})
            partial.update(result.output or {})
            updated = await asyncio.to_thread(store.update_task, task["id"], "waiting_approval", partial,
                                              None, None, None, True)
            item = await asyncio.to_thread(store.create_approval, updated or task, result.title, result.summary,
                                           result.details, result.next_stage, result.reject_stage, result.risk)
            await broadcast.send({"type": "hil_new", "item": item})
            await broadcast.send({"type": "task_update", "task": store.ui_task(updated or task)})
            await self.comm(agent.id, "Kalesh", f"Needs your approval: {result.title}", "approval",
                            "high" if result.risk == "high" else "normal")
            notifier = hooks.get_hook("AGENT_HIL_NOTIFIER")
            if notifier is not None:
                try:
                    await hooks.call(notifier, item)
                except Exception as exc:
                    log.warning("[agents] HIL notifier failed: %s", exc)
            return

        if not isinstance(result, Done):
            raise AgentError(f"{agent.name} returned {type(result).__name__}, expected Done or NeedApproval")

        output = dict(result.output or {})
        if result.summary:
            output.setdefault("summary", result.summary)
        if result.final:
            output["final"] = True
        updated = await asyncio.to_thread(store.update_task, task["id"], "done", output)
        await broadcast.send({"type": "task_update", "task": store.ui_task(updated or task)})
        if result.summary:
            await self.comm(agent.id, "Kalesh", result.summary, "result")
        for h in result.handoffs:
            await self.comm(agent.id, store.display(h.to), h.title or h.kind, "handoff")
            await self.submit(h.to, h.kind, h.payload, h.title or h.kind, workflow_id=task["workflow_id"],
                              parent_id=task["id"], created_by=task.get("created_by"),
                              org_id=task.get("org_id"), stage=h.stage)
        if result.final:
            await broadcast.send({"type": "workflow_done", "workflow_id": task["workflow_id"], "result": output})

    async def _fail(self, agent: BaseAgent, task: Dict[str, Any], message: str) -> None:
        updated = await asyncio.to_thread(store.update_task, task["id"], "failed", None, message)
        await self._status(agent.id, "error", f"Failed: {message[:200]}", finished=False)
        await broadcast.send({"type": "task_update", "task": store.ui_task(updated or task)})
        await self.comm(agent.id, "Kalesh", f"Failed: {task['title']} — {message[:300]}", "error", "high")
        await broadcast.send({"type": "workflow_failed", "workflow_id": task["workflow_id"],
                              "agent": agent.id, "error": message})

    # ------------------------------------------------------------ approvals
    async def decide(self, hil_id: str, approved: bool, by: str, note: Optional[str] = None) -> Dict[str, Any]:
        item = await asyncio.to_thread(store.decide_approval, hil_id, approved, note)
        if item is None:
            existing = await asyncio.to_thread(store.get_approval, hil_id)
            if existing is None:
                raise KeyError("approval not found")
            raise ValueError(f"approval already {existing['status']}")
        await self._apply_decision(item, by)
        return item

    async def notify_decided(self, hil_id: str, by: str = "Mission Control") -> None:
        """Called after something else (the existing respond endpoint) decided an approval."""
        item = await asyncio.to_thread(store.get_approval, hil_id)
        if item and (item.get("payload") or {}).get("engine") and item["status"] in ("approved", "rejected"):
            await self._apply_decision(item, by)

    async def _apply_decision(self, item: Dict[str, Any], by: str) -> None:
        task = await asyncio.to_thread(store.get_task, item["task_id"])
        if task is None or task["status"] != "waiting_approval":
            return
        approved = item["status"] == "approved"
        meta = item.get("payload") or {}
        payload = dict(task["payload"] or {})
        payload["_approval"] = {"id": item["id"], "approved": approved, "by": by, "note": item.get("response")}
        if approved:
            updated = await asyncio.to_thread(store.update_task, task["id"], "queued", None, None,
                                              meta.get("next_stage"), payload, None, True, by)
        elif meta.get("reject_stage"):
            updated = await asyncio.to_thread(store.update_task, task["id"], "queued", None, None,
                                              meta.get("reject_stage"), payload, None, False, by)
        else:
            updated = await asyncio.to_thread(store.update_task, task["id"], "rejected", None,
                                              f"rejected by {by}", None, payload, None, False, by)
        await broadcast.send({"type": "hil_resolved", "id": item["id"], "resolution": item["status"]})
        await broadcast.send({"type": "task_update", "task": store.ui_task(updated or task)})
        await self.comm("system", store.display(task["agent"]),
                        f"{by} {'approved' if approved else 'rejected'}: {item['title']}", "approval")
        if task["agent"] in self._wake:
            self._wake[task["agent"]].set()
            if not approved and not meta.get("reject_stage"):
                await self._settle(task["agent"])

    async def cancel(self, task_id: str, by: str) -> Dict[str, Any]:
        task = await asyncio.to_thread(store.get_task, task_id)
        if task is None:
            raise KeyError("task not found")
        if task["status"] not in ("queued", "waiting_approval"):
            raise ValueError(f"can't cancel a task that is {task['status']}")
        updated = await asyncio.to_thread(store.update_task, task_id, "cancelled", None, f"cancelled by {by}")
        for item in await asyncio.to_thread(store.list_approvals, "pending", 500):
            if item["task_id"] == task_id:
                await asyncio.to_thread(store.decide_approval, item["id"], False, "task cancelled")
                await broadcast.send({"type": "hil_resolved", "id": item["id"], "resolution": "rejected"})
        await broadcast.send({"type": "task_update", "task": store.ui_task(updated)})
        await self._settle(task["agent"])
        return updated

    # --------------------------------------------------------------- status
    async def _status(self, key: str, status: str, text: Optional[str], finished: bool = False) -> None:
        try:
            row = await asyncio.to_thread(store.set_agent_status, key, status, text, finished)
        except Exception as exc:
            log.warning("[agents] status update failed for %s: %s", key, exc)
            return
        if row:
            await broadcast.send({"type": "agent_update", "agent": broadcast.agent_payload(row, key)})

    async def set_activity(self, key: str, text: str) -> None:
        await self._status(key, "busy", text)

    async def save_payload(self, task_id: str, payload: Dict[str, Any]) -> None:
        await asyncio.to_thread(store.update_task, task_id, None, None, None, None, payload)

    async def comm(self, from_key: str, to: str, message: str, message_type: str = "update",
                   priority: str = "normal") -> None:
        sender = "AIBridge" if from_key == "system" else store.display(from_key)
        try:
            await asyncio.to_thread(store.add_comm, sender, to, message, message_type, priority)
        except Exception as exc:
            log.warning("[agents] could not log comm: %s", exc)
        await broadcast.send({"type": "comm", "from_agent": sender, "to_agent": to, "message": message})

    def roster(self, workspace_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """Built-in agents plus the specialists of this workspace."""
        out = []
        for a in self.agents.values():
            row = self.client_rows.get(a.id)
            if row and workspace_id and row.get("workspace_id") != workspace_id:
                continue
            out.append({"key": a.id, "name": store.display(a.id), "team": a.team,
                        "agent_id": store.agent_ids.get(a.id), "skills": getattr(a, "skills", ""),
                        "client_agent_id": row.get("id") if row else None})
        return out

    # ------------------------------------------------------------ schedules
    async def _scheduler(self) -> None:
        tz = timezone(timedelta(minutes=settings.tz_offset_min))
        now = datetime.now(tz)
        self._last_reset_day = now.strftime("%Y-%m-%d")
        if settings.dev_cycle_at and now.strftime("%H:%M") >= settings.dev_cycle_at:
            self._last_dev_cycle_day = now.strftime("%Y-%m-%d")  # no surprise run on boot
        while self._running:
            try:
                # approvals decided anywhere (Mission Control, Telegram, API)
                for item in await asyncio.to_thread(store.decided_unapplied):
                    await self._apply_decision(item, item.get("response") or "Mission Control")

                now = datetime.now(tz)
                today = now.strftime("%Y-%m-%d")
                if today != self._last_reset_day:
                    self._last_reset_day = today
                    await asyncio.to_thread(store.reset_daily_counts)

                if settings.monitor_interval_min > 0 and "monitor" in self.agents:
                    if time.monotonic() - self._last_monitor >= settings.monitor_interval_min * 60:
                        self._last_monitor = time.monotonic()
                        if not await asyncio.to_thread(store.has_open_task, "monitor", "health_check"):
                            await self.submit("monitor", "health_check", {}, "Scheduled health check")

                if settings.dev_cycle_at and "monitor" in self.agents:
                    if now.strftime("%H:%M") >= settings.dev_cycle_at and self._last_dev_cycle_day != today:
                        self._last_dev_cycle_day = today
                        await self.submit("monitor", "dev_cycle", {"run_tests": True},
                                          "Daily dev cycle: health check + tests")
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("[agents] scheduler tick failed: %s", exc)
            await asyncio.sleep(5)


runtime = AgentRuntime()


def _business_of(created_by: Optional[dict]) -> Optional[str]:
    """The business of the person who asked, or None for system work (scheduled checks, bots without a login)."""
    uid = (created_by or {}).get("id")
    if not uid:
        return None
    try:
        from knowledge.store import workspace_of
        return workspace_of({"id": uid})  # the same key the API filters by
    except Exception:
        return None

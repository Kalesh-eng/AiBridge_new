"""What an agent is, and what a stage can return.

An agent handles a task in named stages (stage_start, stage_commit, ...).
A stage returns one of:

  Done(output, handoffs=[Handoff(...)])  finished; optionally pass work to another agent
  NeedApproval(title, ..., next_stage)   pause until a human approves in Mission Control

Approvals live in public.hil_queue, so they survive restarts. Approving
re-queues the task at `next_stage`; rejecting goes to `reject_stage`
(or ends the task when there is none).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Dict, List, Optional

from . import llm
from .config import settings

if TYPE_CHECKING:  # pragma: no cover
    from .runtime import AgentRuntime


class AgentError(Exception):
    """Raise to fail a task with a clean, user-facing message."""


@dataclass
class Handoff:
    to: str
    kind: str
    payload: Dict[str, Any]
    title: str = ""
    stage: str = "start"


@dataclass
class Done:
    output: Dict[str, Any] = field(default_factory=dict)
    summary: str = ""
    handoffs: List[Handoff] = field(default_factory=list)
    final: bool = False


@dataclass
class NeedApproval:
    title: str
    summary: str
    details: Dict[str, Any]
    next_stage: str
    reject_stage: Optional[str] = None
    risk: str = "medium"
    output: Optional[Dict[str, Any]] = None


class TaskContext:
    def __init__(self, runtime: "AgentRuntime", agent: "BaseAgent", task: Dict[str, Any]):
        self.rt = runtime
        self.agent = agent
        self.task = task
        self.payload: Dict[str, Any] = task.get("payload") or {}
        self.llm_calls = 0

    @property
    def user(self) -> Dict[str, Any]:
        return self.task.get("created_by") or {}

    async def say(self, message: str, to: str = "Kalesh", priority: str = "normal") -> None:
        await self.rt.comm(self.agent.id, to, message, priority=priority)

    async def activity(self, text: str) -> None:
        """Updates the agent's current task in Mission Control and the Virtual Office."""
        await self.rt.set_activity(self.agent.id, text)

    async def save_payload(self, **values: Any) -> None:
        """Persist values on the task so a later stage (after approval) sees them."""
        self.payload.update(values)
        await self.rt.save_payload(self.task["id"], self.payload)

    async def llm(self, system: str, prompt: str, purpose: str, expect_json: bool = False,
                  max_tokens: Optional[int] = None) -> Any:
        # max_tokens is accepted for compatibility; ai_provider.ask_ai_text sets its own limit
        if self.llm_calls >= settings.llm_max_calls_per_task:
            raise AgentError(f"AI budget for this task used up ({settings.llm_max_calls_per_task} calls)")
        self.llm_calls += 1
        text = await llm.complete(system, prompt, purpose=purpose, agent=self.agent.name)
        if not expect_json:
            return text
        try:
            return llm.extract_json(text)
        except ValueError as exc:
            raise AgentError(f"{self.agent.name} got an unreadable reply from the AI ({purpose})") from exc


class BaseAgent:
    id: str = ""
    name: str = ""
    team: str = "data"
    timeout_s: int = 300

    def __init__(self, runtime: "AgentRuntime"):
        self.rt = runtime

    async def handle(self, ctx: TaskContext):
        stage = ctx.task.get("stage") or "start"
        method = getattr(self, f"stage_{stage}", None)
        if method is None:
            raise AgentError(f"{self.name} has no stage '{stage}'")
        return await method(ctx)


def carry(payload: Dict[str, Any], *keys: str) -> Dict[str, Any]:
    return {k: payload[k] for k in keys if k in payload}

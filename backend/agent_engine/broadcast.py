"""Push live events to every socket connected to /ws/agents.

main.py's /ws/agents handler already calls agent_bus.register(websocket), and
Mission Control already understands these event types:

  {"type": "agent_update", "agent": {...}}          agent card status / current task
  {"type": "hil_new", "item": {...}}                new approval in the HIL tab
  {"type": "hil_resolved", "id": ..., "resolution"} approval decided
  {"type": "task_update", "task": {...}}            timeline entry
  {"type": "comm", "from_agent", "to_agent", "message"}

Extra types the engine adds (ignored by older pages):
  {"type": "workflow_done" | "workflow_failed", "workflow_id": ..., ...}
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Dict, List, Optional

log = logging.getLogger("agent_engine.broadcast")

_listeners: List[Callable[[Dict[str, Any]], Any]] = []


def add_listener(fn: Callable[[Dict[str, Any]], Any]) -> None:
    """Extra in-process listener (tests, SSE, ...)."""
    _listeners.append(fn)


def remove_listener(fn: Callable[[Dict[str, Any]], Any]) -> None:
    if fn in _listeners:
        _listeners.remove(fn)


async def send(event: Dict[str, Any]) -> None:
    for fn in list(_listeners):
        try:
            fn(event)
        except Exception as exc:  # a broken listener must never stop an agent
            log.debug("listener failed: %s", exc)
    try:
        import agent_bus  # backend/agent_bus.py

        await agent_bus.broadcast_to_all(event)
    except ImportError:
        pass
    except Exception as exc:
        log.warning("broadcast failed: %s", exc)


def agent_payload(row: Optional[dict], key: str) -> Optional[dict]:
    if not row:
        return None
    row = dict(row)
    row["key"] = key
    return row

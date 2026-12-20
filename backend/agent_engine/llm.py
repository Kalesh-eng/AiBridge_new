"""One LLM entry point for every agent: AIBridge's own ai_provider.ask_ai_text,
so the provider switch in .env (DeepSeek / Claude / OpenAI / Gemini / Ollama)
applies to the agents too.
"""
from __future__ import annotations

import asyncio
import json
import re
import threading
import time
from typing import Any, Awaitable, Callable, Dict, Optional

LLMFn = Callable[..., Awaitable[str]]
_override: Optional[LLMFn] = None

usage: Dict[str, Any] = {"calls": 0, "errors": 0, "by_agent": {}}


class LLMError(RuntimeError):
    pass


def set_llm(fn: Optional[LLMFn]) -> None:
    """Tests: fn(system, prompt, purpose=..., agent=...) -> str"""
    global _override
    _override = fn


def _call_provider(system: str, prompt: str, agent: str) -> str:
    from ai_provider import ask_ai_text  # backend/ai_provider.py
    try:
        from ai_provider import last_usage
        last_usage()  # clear anything left on this thread
    except ImportError:
        last_usage = None
    text = ask_ai_text(prompt, system_prompt=system, agent_name=agent)
    _usage_out.value = last_usage() if last_usage else {}
    if not isinstance(text, str):
        text = str(text)
    if text.startswith("Error:") or text == "AI provider not configured.":
        raise LLMError(text[:300])
    return text


_usage_out = threading.local()


async def complete(system: str, prompt: str, purpose: str = "", agent: str = "") -> str:
    usage["calls"] += 1
    usage["by_agent"][agent or "?"] = usage["by_agent"].get(agent or "?", 0) + 1
    t0 = time.monotonic()
    call_usage: Dict[str, Any] = {}
    try:
        if _override is not None:
            text = await _override(system, prompt, purpose=purpose, agent=agent)
            call_usage = {"provider": "test"}
        else:
            def run() -> Any:
                _usage_out.value = {}
                out = _call_provider(system, prompt, f"{agent}Agent" if agent else None)
                return out, dict(getattr(_usage_out, "value", None) or {})
            text, call_usage = await asyncio.to_thread(run)
    except Exception as exc:
        usage["errors"] += 1
        _observe(agent, purpose, t0, system, prompt, "", False, str(exc), call_usage)
        raise
    _observe(agent, purpose, t0, system, prompt, text, True, None, call_usage)
    return text


def _observe(agent: str, purpose: str, t0: float, system: str, prompt: str, text: Any, ok: bool,
             error: Optional[str], call_usage: Dict[str, Any]) -> None:
    """AI observability: one row per call (sizes only, never the text). Never breaks the call."""
    try:
        from observability import trace
        trace.log_call(agent, purpose, int((time.monotonic() - t0) * 1000), len(system or "") + len(prompt or ""),
                       len(str(text or "")), ok, error, call_usage)
    except Exception:
        pass


_FENCE = re.compile(r"```(?:[a-zA-Z0-9_+-]*)\s*\n(.*?)```", re.DOTALL)


def extract_json(text: str) -> Any:
    if not text:
        raise ValueError("empty LLM reply")
    for chunk in [m.group(1) for m in _FENCE.finditer(text)] + [text]:
        chunk = chunk.strip()
        try:
            return json.loads(chunk)
        except ValueError:
            pass
        for opener, closer in (("{", "}"), ("[", "]")):
            start, end = chunk.find(opener), chunk.rfind(closer)
            if start != -1 and end > start:
                try:
                    return json.loads(chunk[start:end + 1])
                except ValueError:
                    continue
    raise ValueError(f"no JSON in LLM reply: {text[:200]!r}")

"""One LLM entry point for every agent: AIBridge's own ai_provider.ask_ai_text,
so the provider switch in .env (DeepSeek / Claude / OpenAI / Gemini / Ollama)
applies to the agents too.
"""
from __future__ import annotations

import asyncio
import json
import re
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

    text = ask_ai_text(prompt, system_prompt=system, agent_name=agent)
    if not isinstance(text, str):
        text = str(text)
    if text.startswith("Error:") or text == "AI provider not configured.":
        raise LLMError(text[:300])
    return text


async def complete(system: str, prompt: str, purpose: str = "", agent: str = "") -> str:
    usage["calls"] += 1
    usage["by_agent"][agent or "?"] = usage["by_agent"].get(agent or "?", 0) + 1
    try:
        if _override is not None:
            return await _override(system, prompt, purpose=purpose, agent=agent)
        return await asyncio.to_thread(_call_provider, system, prompt, f"{agent}Agent" if agent else None)
    except Exception:
        usage["errors"] += 1
        raise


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

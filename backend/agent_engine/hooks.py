"""Adapters that plug the runtime into existing AIBridge code.

Each hook is an env var holding "module:function". When set, the runtime
calls your function; when not set, it uses its built-in fallback.

    AGENT_LLM_CALLABLE       (system: str, prompt: str) -> str
    AGENT_SCHEMA_PROVIDER    (schema: str | None) -> str          # schema text for NL->SQL
    AGENT_SQL_EXECUTOR       (sql: str, schema: str | None) -> {"columns": [...], "rows": [[...]]}
    AGENT_PIPELINE_RUNNER    (pipeline_id: str) -> dict
    AGENT_TRANSLATOR         (text: str, language: str) -> str
    AGENT_WHATSAPP_SENDER    (to: str, text: str) -> any
    AGENT_HIL_NOTIFIER       (approval: dict) -> any              # e.g. ping your HIL bot

Functions may be sync or async.
"""
from __future__ import annotations

import asyncio
import importlib
import inspect
import logging
import os
from typing import Any, Callable, Dict, Optional

log = logging.getLogger("agent_runtime.hooks")

_cache: Dict[str, Optional[Callable]] = {}
_overrides: Dict[str, Callable] = {}


def load_callable(spec: str) -> Callable:
    if ":" not in spec:
        raise ValueError(f"hook spec must look like 'module:function', got {spec!r}")
    module_name, attr_path = spec.split(":", 1)
    obj: Any = importlib.import_module(module_name)
    for part in attr_path.split("."):
        obj = getattr(obj, part)
    if not callable(obj):
        raise TypeError(f"{spec} is not callable")
    return obj


def get_hook(env_name: str) -> Optional[Callable]:
    """Return the hook for env_name, or None if it isn't configured."""
    if env_name in _overrides:
        return _overrides[env_name]
    if env_name in _cache:
        return _cache[env_name]
    spec = os.getenv(env_name)
    fn: Optional[Callable] = None
    if spec:
        try:
            fn = load_callable(spec)
            log.info("hook %s -> %s", env_name, spec)
        except Exception as exc:  # misconfigured hook should not crash the app
            log.error("could not load hook %s=%s: %s", env_name, spec, exc)
    _cache[env_name] = fn
    return fn


def set_hook(env_name: str, fn: Optional[Callable]) -> None:
    """Programmatic override (tests, or wiring from main.py)."""
    if fn is None:
        _overrides.pop(env_name, None)
    else:
        _overrides[env_name] = fn


async def call(fn: Callable, *args, **kwargs) -> Any:
    """Await async callables; run sync ones in a thread so the loop stays free."""
    if inspect.iscoroutinefunction(fn):
        return await fn(*args, **kwargs)
    result = await asyncio.to_thread(fn, *args, **kwargs)
    if inspect.isawaitable(result):
        return await result
    return result

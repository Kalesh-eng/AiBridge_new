"""Calls AIBridge's own API on behalf of the person who gave the agent a task.

Dev ETL drives the real ETL Agent endpoints (run-phase-1 → approve-model →
approve-sql → save → execute-async) instead of a copy of that logic, so
everything it builds shows up in Pipelines exactly like a pipeline built by hand.
A short-lived token is minted for the requesting user with auth.create_token.
"""
from __future__ import annotations

import asyncio
from typing import Any, Dict, Optional

import httpx

from .base import AgentError
from .config import settings


class AppError(AgentError):
    """Shown to the user as the task's failure reason."""


def _token(user: Dict[str, Any]) -> str:
    if not user.get("id"):
        raise AppError("this task has no requesting user, so it can't act inside AIBridge")
    from auth import create_token  # backend/auth.py

    return create_token(str(user["id"]), user.get("email") or "")


def _request(method: str, path: str, user: Dict[str, Any], json: Optional[dict] = None,
             timeout: Optional[int] = None) -> Any:
    url = f"{settings.self_url}{path}"
    headers = {"Authorization": f"Bearer {_token(user)}"}
    try:
        with httpx.Client(timeout=timeout or settings.http_timeout_s) as client:
            resp = client.request(method, url, json=json, headers=headers)
    except httpx.HTTPError as exc:
        raise AppError(f"could not reach AIBridge API at {settings.self_url}: {exc}") from exc
    if resp.status_code >= 400:
        try:
            detail = resp.json().get("detail")
        except ValueError:
            detail = resp.text[:300]
        raise AppError(f"{method} {path} failed ({resp.status_code}): {detail}")
    try:
        return resp.json()
    except ValueError:
        return {"text": resp.text}


async def get(path: str, user: Dict[str, Any], timeout: Optional[int] = None) -> Any:
    return await asyncio.to_thread(_request, "GET", path, user, None, timeout)


async def post(path: str, user: Dict[str, Any], json: Optional[dict] = None,
               timeout: Optional[int] = None) -> Any:
    return await asyncio.to_thread(_request, "POST", path, user, json, timeout)

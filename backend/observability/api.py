"""📡 AI Observability API (admins). Data for the page; nothing here changes how the assistants answer."""
from __future__ import annotations

import asyncio
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from auth import get_current_user  # backend/auth.py

from . import alerts, insights

router = APIRouter(prefix="/observability", tags=["AI observability"])


def _ws(user: Any) -> str:
    from knowledge.store import workspace_of
    return workspace_of(user)


def _admin(user: Any) -> str:
    from departments import assistant
    if assistant.role_of(user) != "admin":
        raise HTTPException(403, "Only an admin can see AI observability.")
    return _ws(user)


def _days(days: int) -> int:
    return max(1, min(int(days), 3650))


@router.get("/overview")
async def overview(days: int = 30, user=Depends(get_current_user)):
    ws = await asyncio.to_thread(_admin, user)
    return await asyncio.to_thread(insights.overview, ws, _days(days))


@router.get("/questions")
async def questions(days: int = 30, limit: int = 30, user=Depends(get_current_user)):
    ws = await asyncio.to_thread(_admin, user)
    return await asyncio.to_thread(insights.questions, ws, _days(days), min(int(limit), 200))


@router.get("/quality")
async def quality(days: int = 30, user=Depends(get_current_user)):
    ws = await asyncio.to_thread(_admin, user)
    return await asyncio.to_thread(insights.quality, ws, _days(days))


@router.get("/trace/{history_id}")
async def trace(history_id: int, user=Depends(get_current_user)):
    ws = await asyncio.to_thread(_admin, user)
    out = await asyncio.to_thread(insights.trace, ws, history_id)
    if not out:
        raise HTTPException(404, "No such chat in your workspace.")
    return out


@router.get("/cost")
async def cost(days: int = 30, user=Depends(get_current_user)):
    ws = await asyncio.to_thread(_admin, user)
    return await asyncio.to_thread(insights.cost, ws, _days(days))


@router.get("/guardrails")
async def guardrails(days: int = 30, user=Depends(get_current_user)):
    ws = await asyncio.to_thread(_admin, user)
    return await asyncio.to_thread(insights.guardrails, ws, _days(days))


class AlertSettingsIn(BaseModel):
    rules: Dict[str, Dict[str, Any]] = {}
    chat_id: Optional[str] = None


@router.get("/alerts")
async def get_alerts(user=Depends(get_current_user)):
    ws = await asyncio.to_thread(_admin, user)
    cfg = await asyncio.to_thread(alerts.settings, ws)
    return {**cfg, "recent": await asyncio.to_thread(alerts.recent, ws)}


@router.put("/alerts")
async def put_alerts(body: AlertSettingsIn, user=Depends(get_current_user)):
    ws = await asyncio.to_thread(_admin, user)
    try:
        return await asyncio.to_thread(alerts.save_settings, ws, body.rules, body.chat_id,
                                       str(getattr(user, "email", "")))
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.post("/alerts/check")
async def check_alerts(user=Depends(get_current_user)):
    ws = await asyncio.to_thread(_admin, user)
    return await asyncio.to_thread(alerts.check, ws)


@router.post("/alerts/test")
async def test_alert(user=Depends(get_current_user)):
    """Send a test message to the alert chat."""
    ws = await asyncio.to_thread(_admin, user)
    cfg = await asyncio.to_thread(alerts.settings, ws)
    if not cfg["sends_to"]:
        raise HTTPException(400, "Set a Telegram chat id first (or AI_ALERT_CHAT_ID in backend/.env).")
    ok = await asyncio.to_thread(alerts._send, cfg["sends_to"], "✅ AIBridge AI alerts are connected.")
    if not ok:
        raise HTTPException(502, "Couldn't send. Check TELEGRAM_BOT_TOKEN and the chat id.")
    return {"sent": True}


def start_background(app) -> None:
    """Check alert rules every few minutes while the backend runs."""
    @app.on_event("startup")
    async def _ai_alerts() -> None:
        asyncio.get_running_loop().create_task(alerts.loop())

"""
AIBridge Messaging Webhook Routes
Add these to your existing FastAPI app (main.py or routers/)
"""
import asyncio
from collections import deque

from fastapi import APIRouter, Request, Response
from .message_router import MessageRouter

router = APIRouter(prefix="/messaging", tags=["messaging"])
message_router = MessageRouter()

# Answers can take a while (the Data Team checks its SQL). Reply to the webhook at once and work in the
# background, so Telegram/WhatsApp don't time out and resend the same message.
_tasks: set = set()
_seen: deque = deque(maxlen=500)


def _process(channel: str, payload: dict, key=None) -> None:
    if key is not None:
        if key in _seen:
            return
        _seen.append(key)

    async def run():
        try:
            await message_router.handle(channel, payload)
        except Exception as exc:
            print(f"[Router] [{channel}] message failed: {exc}")

    task = asyncio.create_task(run())
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


@router.post("/telegram/webhook")
async def telegram_webhook(request: Request):
    payload = await request.json()
    _process("telegram", payload, ("telegram", payload.get("update_id")) if payload.get("update_id") else None)
    return {"ok": True}


@router.post("/whatsapp/webhook")
async def whatsapp_webhook(request: Request):
    payload = await request.json()
    key = None
    try:
        key = ("whatsapp", payload["entry"][0]["changes"][0]["value"]["messages"][0]["id"])
    except (KeyError, IndexError, TypeError):
        pass  # status updates etc. carry no message id
    _process("whatsapp", payload, key)
    return {"ok": True}


@router.get("/whatsapp/webhook")
async def whatsapp_verify(request: Request):
    """WhatsApp webhook verification."""
    params = dict(request.query_params)
    if params.get("hub.verify_token") == "aibridge_webhook_token":
        return Response(content=params["hub.challenge"])
    return Response(status_code=403)


@router.post("/alexa/webhook")
async def alexa_webhook(request: Request):
    """Alexa skill handler — routes to AIBridge query."""
    payload = await request.json()
    await message_router.handle("alexa", payload)
    return {"version": "1.0", "response": {"outputSpeech": {"type": "PlainText", "text": "Done."}}}

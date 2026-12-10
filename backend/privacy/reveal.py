"""Revealing an encrypted value: one value at a time, by allowed roles, with a reason and the user's password,
rate-limited, and written to a hash-chained log that shows any later edit or deletion.

  REVEAL_ROLES             roles allowed to reveal (default "admin,compliance")
  REVEAL_LIMIT_PER_HOUR    successful reveals per user per hour (default 20)
  REVEAL_FAILS_PER_HOUR    wrong passwords per user per hour before reveal is locked (default 5)
  SECURITY_ALERT_CHAT_ID   Telegram chat id that gets an alert on every reveal and every refusal (optional)
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
from typing import Any, Dict, List, Optional

from . import crypto

DDL = """
CREATE TABLE IF NOT EXISTS public.privacy_reveal_log (
    id bigserial PRIMARY KEY, at timestamp NOT NULL DEFAULT NOW(), workspace_id varchar, user_id varchar,
    email varchar, role varchar, category varchar, value_ref varchar, reason text, outcome varchar NOT NULL,
    client varchar, prev_hash varchar NOT NULL, hash varchar NOT NULL);
CREATE INDEX IF NOT EXISTS privacy_reveal_log_user ON public.privacy_reveal_log (user_id, at);
"""
GENESIS = "0" * 64
_ready = False
_lock = threading.Lock()


class RevealDenied(Exception):
    def __init__(self, message: str, status: int = 403):
        super().__init__(message)
        self.status = status


def roles() -> List[str]:
    return [r.strip() for r in os.getenv("REVEAL_ROLES", "admin,compliance").split(",") if r.strip()]


def _store():
    from agent_engine.store import store
    return store


def _ensure() -> None:
    global _ready
    if not _ready:
        with _lock:
            if not _ready:
                with _store().cursor() as cur:
                    cur.execute(DDL)
                _ready = True


def _entry_hash(prev: str, e: Dict[str, Any]) -> str:
    body = json.dumps({k: e.get(k) for k in ("at", "workspace_id", "user_id", "email", "role", "category",
                                             "value_ref", "reason", "outcome", "client")},
                      sort_keys=True, default=str)
    return hashlib.sha256((prev + body).encode()).hexdigest()


def log(entry: Dict[str, Any]) -> Dict[str, Any]:
    """Append to the chain (serialised with an advisory lock so two reveals can't fork it)."""
    _ensure()
    with _store().cursor() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(724100)")
        cur.execute("SELECT hash FROM public.privacy_reveal_log ORDER BY id DESC LIMIT 1")
        row = cur.fetchone()
        prev = row["hash"] if row else GENESIS
        cur.execute("SELECT date_trunc('milliseconds', NOW()::timestamp) AS at")
        e = {**entry, "at": cur.fetchone()["at"].isoformat()}
        h = _entry_hash(prev, e)
        cur.execute("INSERT INTO public.privacy_reveal_log (at, workspace_id, user_id, email, role, category, "
                    "value_ref, reason, outcome, client, prev_hash, hash) "
                    "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id",
                    (e["at"], e.get("workspace_id"), e.get("user_id"), e.get("email"), e.get("role"),
                     e.get("category"), e.get("value_ref"), e.get("reason"), e["outcome"], e.get("client"), prev, h))
        e["id"] = cur.fetchone()["id"]
    return e


def verify_chain() -> Dict[str, Any]:
    """Recompute every hash; report the first entry that was changed, removed or inserted."""
    _ensure()
    with _store().cursor() as cur:
        cur.execute("SELECT * FROM public.privacy_reveal_log ORDER BY id")
        rows = cur.fetchall()
    prev = GENESIS
    for r in rows:
        e = dict(r)
        e["at"] = r["at"].isoformat()
        if r["prev_hash"] != prev or _entry_hash(prev, e) != r["hash"]:
            return {"ok": False, "entries": len(rows), "broken_at": r["id"]}
        prev = r["hash"]
    return {"ok": True, "entries": len(rows), "broken_at": None}


def recent(limit: int = 100) -> List[Dict[str, Any]]:
    _ensure()
    with _store().cursor() as cur:
        cur.execute("SELECT id, at, email, role, category, value_ref, reason, outcome FROM public.privacy_reveal_log "
                    "ORDER BY id DESC LIMIT %s", (limit,))
        return [{**dict(r), "at": r["at"].isoformat()} for r in cur.fetchall()]


def _count(user_id: str, outcomes: List[str]) -> int:
    _ensure()
    with _store().cursor() as cur:
        cur.execute("SELECT COUNT(*) AS n FROM public.privacy_reveal_log WHERE user_id=%s AND outcome = ANY(%s) "
                    "AND at > NOW() - interval '1 hour'", (user_id, outcomes))
        return int(cur.fetchone()["n"])


def value_ref(stored: str) -> str:
    """A reference to the value for the log that reveals nothing about it."""
    return hashlib.sha256(stored.encode()).hexdigest()[:16]


def reveal(user: Any, role: str, workspaces: List[str], stored: str, reason: str, password: str,
           client: Optional[str] = None) -> Dict[str, Any]:
    uid = str(getattr(user, "id", "") or "")
    email = str(getattr(user, "email", "") or "")
    stored = (stored or "").strip()
    category = stored.split(":")[2] if crypto.is_encrypted(stored) else None
    base = {"workspace_id": workspaces[0] if workspaces else None, "user_id": uid, "email": email, "role": role,
            "category": category, "value_ref": value_ref(stored) if stored else None,
            "reason": (reason or "").strip()[:500], "client": client}

    def deny(outcome: str, message: str, status: int = 403):
        log({**base, "outcome": outcome})
        _alert(f"⛔ Reveal refused ({outcome}) for {email or uid}: {message}")
        raise RevealDenied(message, status)

    if role not in roles():
        deny("denied_role", f"Your role ({role}) can't reveal encrypted values.")
    if len(base["reason"]) < 10:
        raise RevealDenied("Give a reason (at least 10 characters), e.g. the case or ticket number.", 400)
    if not crypto.is_encrypted(stored):
        raise RevealDenied("Paste an encrypted value (it starts with enc:).", 400)
    if _count(uid, ["bad_password"]) >= int(os.getenv("REVEAL_FAILS_PER_HOUR", "5")):
        deny("locked", "Too many wrong passwords. Reveal is locked for an hour.", 429)
    from auth import verify_password
    hashed = getattr(user, "password", None) or getattr(user, "password_hash", None)
    if not hashed or not password or not verify_password(password, hashed):
        deny("bad_password", "Password doesn't match.", 401)
    if _count(uid, ["revealed"]) >= int(os.getenv("REVEAL_LIMIT_PER_HOUR", "20")):
        deny("rate_limited", "Reveal limit for this hour reached.", 429)

    last_error = "this value doesn't belong to your workspace"
    for ws in workspaces:
        try:
            plain = crypto.decrypt(ws, stored)
        except crypto.CryptoError as exc:
            last_error = str(exc)
            continue
        e = log({**base, "workspace_id": ws, "outcome": "revealed"})
        _alert(f"🔓 {email or uid} ({role}) revealed a {category} value. Reason: {base['reason']}")
        return {"value": plain, "category": category, "log_id": e["id"], "show_seconds": 30}
    deny("failed", last_error, 400)


def _alert(text: str) -> None:
    print(f"[Privacy] {text}")
    chat = os.getenv("SECURITY_ALERT_CHAT_ID", "").strip()
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not (chat and token):
        return

    def send():
        try:
            import httpx
            httpx.post(f"https://api.telegram.org/bot{token}/sendMessage",
                       json={"chat_id": chat, "text": f"AIBridge security: {text}"}, timeout=10)
        except Exception:
            pass
    threading.Thread(target=send, daemon=True).start()

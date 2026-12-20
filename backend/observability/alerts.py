"""Alerts: watch the assistants and tell someone on Telegram when a number crosses a line.

Rules (per workspace, editable on the page; each can be switched off):
  refusal_rate     refused share of questions in the window          (default > 40% of ≥10 questions, 60 min)
  unanswered       questions that couldn't be answered               (≥ 5 in 60 min)
  slow_answers     average answer time                               (> 90 s over ≥5 questions, 60 min)
  thumbs_down      👎 share of rated answers                          (> 30% of ≥10 ratings, 24 h)
  blocked          SQL blocked by department limits or safety checks  (≥ 3 in 60 min)
  ai_errors        failed AI calls                                    (≥ 5 in 60 min)
  question_spike   one question asked many times                     (≥ 20 in 60 min)
A fired alert is recorded and sent once; the same rule fires again only after 6 hours (ALERT_REPEAT_HOURS).
Sent to the chat set on the page, else AI_ALERT_CHAT_ID, else SECURITY_ALERT_CHAT_ID (needs TELEGRAM_BOT_TOKEN).
Checked every 10 minutes while the backend runs (AI_ALERT_INTERVAL_MINUTES; 0 = off) and from the page.
"""
from __future__ import annotations

import asyncio
import json
import os
import threading
from copy import deepcopy
from typing import Any, Callable, Dict, List, Optional

DEFAULT_RULES: Dict[str, Dict[str, Any]] = {
    "refusal_rate": {"on": True, "above_pct": 40, "min_questions": 10, "window_min": 60,
                     "label": "Refusal rate"},
    "unanswered": {"on": True, "at_least": 5, "window_min": 60, "label": "Couldn't answer"},
    "slow_answers": {"on": True, "above_seconds": 90, "min_questions": 5, "window_min": 60,
                     "label": "Slow answers"},
    "thumbs_down": {"on": True, "above_pct": 30, "min_ratings": 10, "window_min": 1440, "label": "👎 rate"},
    "blocked": {"on": True, "at_least": 3, "window_min": 60, "label": "Blocked SQL"},
    "ai_errors": {"on": True, "at_least": 5, "window_min": 60, "label": "AI errors"},
    "question_spike": {"on": True, "at_least": 20, "window_min": 60, "label": "Question spike"},
}

DDL = """
CREATE TABLE IF NOT EXISTS public.ai_alert_settings (
    workspace_id varchar PRIMARY KEY, rules jsonb NOT NULL, chat_id varchar, updated_by varchar,
    updated_at timestamptz DEFAULT now());
CREATE TABLE IF NOT EXISTS public.ai_alerts (
    id bigserial PRIMARY KEY, at timestamptz NOT NULL DEFAULT now(), workspace_id varchar NOT NULL,
    rule varchar NOT NULL, message text NOT NULL, value numeric, sent boolean NOT NULL DEFAULT false);
CREATE INDEX IF NOT EXISTS ai_alerts_ws_at ON public.ai_alerts (workspace_id, at DESC);
"""

_ready = False
_lock = threading.Lock()
sender: Optional[Callable[[str, str], bool]] = None  # tests replace this


def _store():
    from agent_engine.store import store
    return store


def ensure_tables() -> None:
    global _ready
    if _ready:
        return
    with _lock:
        if not _ready:
            with _store().cursor() as cur:
                cur.execute(DDL)
            _ready = True


def _one(sql: str, args: tuple) -> Dict[str, Any]:
    with _store().cursor() as cur:
        cur.execute(sql, args)
        r = cur.fetchone()
    return dict(r) if r else {}


# ------------------------------------------------------------------ settings
def settings(ws: str) -> Dict[str, Any]:
    ensure_tables()
    row = _one("SELECT rules, chat_id FROM public.ai_alert_settings WHERE workspace_id=%s", (ws,))
    rules = deepcopy(DEFAULT_RULES)
    for k, v in (row.get("rules") or {}).items():
        if k in rules and isinstance(v, dict):
            rules[k].update({kk: vv for kk, vv in v.items() if kk in rules[k] and kk != "label"})
    chat = row.get("chat_id") or os.getenv("AI_ALERT_CHAT_ID") or os.getenv("SECURITY_ALERT_CHAT_ID") or ""
    return {"rules": rules, "chat_id": row.get("chat_id") or "", "sends_to": chat,
            "telegram_ready": bool(chat and os.getenv("TELEGRAM_BOT_TOKEN"))}


def save_settings(ws: str, rules: Dict[str, Any], chat_id: Optional[str], by: str) -> Dict[str, Any]:
    ensure_tables()
    clean: Dict[str, Dict[str, Any]] = {}
    for k, v in (rules or {}).items():
        if k not in DEFAULT_RULES or not isinstance(v, dict):
            continue
        clean[k] = {}
        for kk, vv in v.items():
            if kk == "on":
                clean[k]["on"] = bool(vv)
            elif kk in DEFAULT_RULES[k] and kk != "label":
                try:
                    num = float(vv)
                except (TypeError, ValueError):
                    raise ValueError(f"{DEFAULT_RULES[k]['label']}: '{kk}' must be a number")
                if num < 0 or (kk.endswith("_pct") and num > 100):
                    raise ValueError(f"{DEFAULT_RULES[k]['label']}: '{kk}' is out of range")
                clean[k][kk] = num
    with _store().cursor() as cur:
        cur.execute("INSERT INTO public.ai_alert_settings (workspace_id, rules, chat_id, updated_by) "
                    "VALUES (%s,%s,%s,%s) ON CONFLICT (workspace_id) DO UPDATE SET rules=EXCLUDED.rules, "
                    "chat_id=EXCLUDED.chat_id, updated_by=EXCLUDED.updated_by, updated_at=now()",
                    (ws, json.dumps(clean), (chat_id or "").strip() or None, by))
    return settings(ws)


# ------------------------------------------------------------------ evaluate
def _window(minutes: Any) -> str:
    return str(int(float(minutes)))


def measure(ws: str, rules: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Check every rule that's on; return the ones over their line, with a message."""
    from departments import history
    from . import insights, trace
    history.ensure_tables()
    trace.ensure_tables()
    fired: List[Dict[str, Any]] = []
    R = rules

    def chats(win: Any) -> Dict[str, Any]:
        return _one("""SELECT COUNT(*) AS n, COUNT(*) FILTER (WHERE outcome='refused') AS refused,
            COUNT(*) FILTER (WHERE outcome IN ('error','no_documents')) AS unanswered, AVG(seconds) AS avg_s,
            COUNT(*) FILTER (WHERE feedback=1) AS up, COUNT(*) FILTER (WHERE feedback=-1) AS down
            FROM public.chat_history WHERE workspace_id=%s AND at > now() - (%s || ' minutes')::interval""",
                    (ws, _window(win)))

    r = R["refusal_rate"]
    if r["on"]:
        c = chats(r["window_min"])
        if c["n"] >= r["min_questions"] and c["n"] and 100 * c["refused"] / c["n"] > r["above_pct"]:
            pct = round(100 * c["refused"] / c["n"])
            fired.append({"rule": "refusal_rate", "value": pct,
                          "message": f"{pct}% of questions were refused in the last {int(r['window_min'])} min "
                                     f"({c['refused']} of {c['n']}). People may be in the wrong department, "
                                     "or a department is missing data or documents."})
    r = R["unanswered"]
    if r["on"]:
        c = chats(r["window_min"])
        if c["unanswered"] >= r["at_least"]:
            fired.append({"rule": "unanswered", "value": c["unanswered"],
                          "message": f"{c['unanswered']} questions couldn't be answered in the last "
                                     f"{int(r['window_min'])} min."})
    r = R["slow_answers"]
    if r["on"]:
        c = chats(r["window_min"])
        if c["n"] >= r["min_questions"] and c["avg_s"] is not None and float(c["avg_s"]) > r["above_seconds"]:
            fired.append({"rule": "slow_answers", "value": round(float(c["avg_s"])),
                          "message": f"Answers took {round(float(c['avg_s']))} s on average in the last "
                                     f"{int(r['window_min'])} min (line: {int(r['above_seconds'])} s)."})
    r = R["thumbs_down"]
    if r["on"]:
        c = chats(r["window_min"])
        rated = c["up"] + c["down"]
        if rated >= r["min_ratings"] and 100 * c["down"] / rated > r["above_pct"]:
            pct = round(100 * c["down"] / rated)
            fired.append({"rule": "thumbs_down", "value": pct,
                          "message": f"{pct}% of rated answers got 👎 ({c['down']} of {rated})."})
    r = R["blocked"]
    if r["on"]:
        n = _one("""SELECT COUNT(*) AS n FROM public.ai_guard_events WHERE (workspace_id=%s OR workspace_id IS NULL)
            AND kind IN ('scope_blocked','unsafe_sql') AND at > now() - (%s || ' minutes')::interval""",
                 (ws, _window(r["window_min"])))["n"]
        if n >= r["at_least"]:
            fired.append({"rule": "blocked", "value": n,
                          "message": f"{n} SQL queries were blocked by department limits or safety checks in the "
                                     f"last {int(r['window_min'])} min. Check the Guardrails tab."})
    r = R["ai_errors"]
    if r["on"]:
        n = _one(f"""SELECT COUNT(*) AS n FROM public.ai_calls c WHERE NOT ok
            AND c.at > now() - (%s || ' minutes')::interval AND {insights._chat_ids_clause()}""",
                 (_window(r["window_min"]), ws, ws))["n"]
        if n >= r["at_least"]:
            fired.append({"rule": "ai_errors", "value": n,
                          "message": f"{n} AI calls failed in the last {int(r['window_min'])} min. "
                                     "Is the model running (Ollama) and reachable?"})
    r = R["question_spike"]
    if r["on"]:
        rows = insights._rows("""SELECT id, question, rewritten FROM public.chat_history WHERE workspace_id=%s
            AND NOT superseded AND at > now() - (%s || ' minutes')::interval""", (ws, _window(r["window_min"])))
        for g in insights.group_questions(rows):
            if len(g["rows"]) >= r["at_least"]:
                q = g["phrasings"].most_common(1)[0][0]
                fired.append({"rule": "question_spike", "value": len(g["rows"]),
                              "message": f"“{q[:120]}” was asked {len(g['rows'])} times in the last "
                                         f"{int(r['window_min'])} min."})
                break
    return fired


def check(ws: str, send: bool = True) -> Dict[str, Any]:
    """Measure, record what's new (not fired for this rule in the last few hours) and send it."""
    ensure_tables()
    cfg = settings(ws)
    repeat_h = float(os.getenv("ALERT_REPEAT_HOURS", "6"))
    new = []
    for a in measure(ws, cfg["rules"]):
        recent = _one("SELECT id FROM public.ai_alerts WHERE workspace_id=%s AND rule=%s "
                      "AND at > now() - (%s || ' hours')::interval LIMIT 1", (ws, a["rule"], str(repeat_h)))
        if recent:
            continue
        sent = _send(cfg["sends_to"], f"⚠️ AIBridge AI alert: {DEFAULT_RULES[a['rule']]['label']}\n{a['message']}") \
            if send else False
        with _store().cursor() as cur:
            cur.execute("INSERT INTO public.ai_alerts (workspace_id, rule, message, value, sent) VALUES (%s,%s,%s,%s,%s)",
                        (ws, a["rule"], a["message"], a["value"], bool(sent)))
        new.append({**a, "sent": bool(sent)})
    return {"fired": new, "checked_rules": sum(1 for r in cfg["rules"].values() if r["on"])}


def recent(ws: str, limit: int = 50) -> List[Dict[str, Any]]:
    ensure_tables()
    from . import insights
    return insights._rows("SELECT id, at, rule, message, value, sent FROM public.ai_alerts WHERE workspace_id=%s "
                          "ORDER BY at DESC LIMIT %s", (ws, int(limit)))


def _send(chat_id: str, text: str) -> bool:
    if sender is not None:
        return bool(sender(chat_id, text))
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not (chat_id and token):
        print(f"[AI alert] {text}")
        return False
    try:
        import httpx
        r = httpx.post(f"https://api.telegram.org/bot{token}/sendMessage", json={"chat_id": chat_id, "text": text},
                       timeout=10)
        return r.status_code == 200
    except Exception as exc:
        print(f"[AI alert] couldn't send to Telegram: {exc}")
        return False


# ------------------------------------------------------------------ background check
def workspaces_with_chats() -> List[str]:
    from departments import history
    history.ensure_tables()
    with _store().cursor() as cur:
        cur.execute("SELECT DISTINCT workspace_id FROM public.chat_history WHERE at > now() - interval '2 days'")
        return [r["workspace_id"] for r in cur.fetchall()]


async def loop() -> None:
    minutes = float(os.getenv("AI_ALERT_INTERVAL_MINUTES", "10"))
    if minutes <= 0:
        return
    await asyncio.sleep(60)
    while True:
        try:
            for ws in await asyncio.to_thread(workspaces_with_chats):
                await asyncio.to_thread(check, ws)
        except Exception as exc:
            print(f"[AI alert] check failed: {exc}")
        await asyncio.sleep(minutes * 60)

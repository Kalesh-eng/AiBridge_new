"""What the chat bots (Telegram, WhatsApp) do with a message that isn't a command.

  greeting / thanks / help   answered directly, no SQL
  platform                   questions about AIBridge itself (jobs, pipeline runs, failures, approvals,
                             agents), answered from AIBridge's own run history
  data                       questions about the client's data, answered by the agent engine
                             (Sarah -> Quinn -> Maya): schema-aware, SQL checked before it runs,
                             reviewed, masked, and using the data dictionary

Classification is by word scores, not a domain list, so "sales pipeline value" stays a data question
while "did the pipeline fail today" is a platform question.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import os
import re
from typing import Any, Dict, List, Optional, Tuple

GREETING = re.compile(r"^\s*(hi+|hello+|hey+|hiya|hola|namaste|namaskar|vanakkam|good\s+(morning|afternoon|evening|night)|"
                      r"yo|gm)\b[\s!.,🙂😊👋]*$", re.I)
THANKS = re.compile(r"^\s*(thanks|thank\s+you|thx|ty|ok+|okay|cool|great|nice|perfect|got\s+it|👍|🙏)[\s!.🙂🙏👍]*$", re.I)
HELP = re.compile(r"^\s*(/?help|/start|what\s+can\s+you\s+do|how\s+(do|can)\s+i\s+use\s+(you|this)|commands)\b", re.I)

# Words that point at AIBridge itself. A message needs a score of 2+ to count as a platform question.
PLATFORM_WORDS = {
    "job": 2, "jobs": 2, "etl": 2, "agent": 2, "agents": 2, "approval": 2, "approvals": 2, "hil": 2,
    "pipeline": 1, "pipelines": 1, "run": 1, "runs": 1, "ran": 1, "running": 1, "fail": 1, "failed": 1,
    "failure": 1, "failures": 1, "load": 1, "loads": 1, "loaded": 1, "status": 1, "health": 1, "pending": 1,
    "errors": 1, "error": 1, "succeeded": 1, "success": 1, "scheduled": 1, "schedule": 1,
}
PLATFORM_COMMANDS = ("/status", "/jobs", "/runs", "/approvals", "/agents")

HELP_TEXT = (
    "🤖 *AIBridge assistant*\n\n"
    "Ask about your data in any language, e.g.\n"
    "_how many claims by status_  ·  _top 5 brands by average price_\n\n"
    "Ask about AIBridge itself:\n"
    "_how many jobs ran today_  ·  _did any pipeline fail yesterday_  ·  _pending approvals_\n\n"
    "/pipelines — list pipelines\n"
    "/setpipeline <name> — answer from that pipeline's warehouse\n"
    "/current — show the active pipeline\n"
    "/timezone <city or country> — your time zone for run times (e.g. /timezone Kolkata)\n"
    "/department — pick or switch your department (when departments are set up)\n"
    "/history — your last 10 questions (/history delete clears them)\n"
    "/status — today's runs, failures and approvals\n"
    "/help — this message"
)


def classify(text: str) -> str:
    t = (text or "").strip()
    low = t.lower()
    if HELP.match(t):
        return "help"
    if GREETING.match(t):
        return "greeting"
    if THANKS.match(t):
        return "thanks"
    if low.split(" ")[0] in PLATFORM_COMMANDS:
        return "platform"
    words = re.findall(r"[a-z]+", low)
    score = sum(PLATFORM_WORDS.get(w, 0) for w in set(words))
    return "platform" if score >= 2 else "data"


def small_talk(kind: str, name: str = "") -> str:
    first = (name or "").split(" ")[0]
    if kind == "greeting":
        return (f"Hi{(' ' + first) if first else ''} 👋 Ask me about your data, or about AIBridge "
                "(e.g. _how many jobs ran today_). Send /help for examples.")
    if kind == "thanks":
        return "You're welcome 🙂"
    return HELP_TEXT


# ------------------------------------------------------------ platform
def _window(text: str, tz: dt.tzinfo) -> Tuple[str, dt.datetime, dt.datetime]:
    """The user's local-day window from the question, as naive UTC (how pipeline_runs stores times)."""
    now = dt.datetime.now(tz)
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    low = text.lower()
    if "yesterday" in low:
        label, start, end = "yesterday", today - dt.timedelta(days=1), today
    elif re.search(r"\b(week|7 days|seven days)\b", low):
        label, start, end = "the last 7 days", today - dt.timedelta(days=6), now + dt.timedelta(minutes=1)
    elif re.search(r"\b(month|30 days)\b", low):
        label, start, end = "the last 30 days", today - dt.timedelta(days=29), now + dt.timedelta(minutes=1)
    else:
        label, start, end = "today", today, now + dt.timedelta(minutes=1)
    utc = dt.timezone.utc
    return label, start.astimezone(utc).replace(tzinfo=None), end.astimezone(utc).replace(tzinfo=None)


def _local(ts: Optional[dt.datetime], tz: dt.tzinfo) -> str:
    if not ts:
        return "?"
    return ts.replace(tzinfo=dt.timezone.utc).astimezone(tz).strftime("%d %b %H:%M")


def _redact(text: str) -> str:
    try:
        from privacy import redact_line
        return redact_line(text)
    except Exception:
        return text


def _last_error(log: Optional[str]) -> str:
    for line in reversed((log or "").splitlines()):
        if re.search(r"error|failed|✗|exception", line, re.I):
            return _redact(line.strip())[:180]
    return ""


def platform_status_sync(text: str, tz: Optional[dt.tzinfo] = None, tz_label: str = "UTC",
                         tz_chosen: bool = True) -> str:
    from agent_engine.store import store

    tz = tz or dt.timezone.utc
    label, start, end = _window(text, tz)
    low = text.lower()
    lines: List[str] = []
    with store.app_cursor() as cur:
        cur.execute(
            "SELECT r.status, r.started_at, r.rows_loaded, r.log, COALESCE(p.name, r.pipeline_id) AS pipeline "
            "FROM pipeline_runs r LEFT JOIN pipelines p ON p.id = r.pipeline_id "
            "WHERE r.started_at >= %s AND r.started_at < %s ORDER BY r.started_at DESC LIMIT 200",
            (start, end))
        runs = cur.fetchall()
    ok = [r for r in runs if str(r["status"]).lower() in ("success", "succeeded", "completed", "done")]
    failed = [r for r in runs if str(r["status"]).lower() in ("failed", "error", "aborted")]
    other = len(runs) - len(ok) - len(failed)
    if runs:
        rows = sum(int(r["rows_loaded"] or 0) for r in ok)
        lines.append(f"⚙️ *{len(runs)} pipeline run(s) {label}*: ✅ {len(ok)} succeeded · ❌ {len(failed)} failed"
                     + (f" · {other} other" if other else "") + (f" · {rows:,} rows loaded" if rows else ""))
        show = failed[:5] if (failed and re.search(r"fail|error", low)) else runs[:5]
        for r in show:
            mark = "✅" if r in ok else ("❌" if r in failed else "•")
            line = f"{mark} {r['pipeline']} — {_local(r['started_at'], tz)}"
            if r in ok and r["rows_loaded"]:
                line += f" — {int(r['rows_loaded']):,} rows"
            err = _last_error(r["log"]) if r in failed else ""
            if err:
                line += f"\n    {err}"
            lines.append(line)
        if len(runs) > len(show):
            lines.append(f"…and {len(runs) - len(show)} more")
    else:
        lines.append(f"⚙️ No pipeline runs {label}.")

    try:
        pending = store.list_approvals("pending", 20)
    except Exception:
        pending = []
    if pending:
        lines.append(f"\n⏳ *{len(pending)} approval(s) waiting* (Mission Control → HIL Queue):")
        for a in pending[:5]:
            lines.append(f"• {a.get('title') or a.get('summary') or 'approval'}")
    elif re.search(r"approv|pending|hil", low):
        lines.append("\n✅ No approvals waiting.")

    if re.search(r"\bagents?\b", low):
        try:
            with store.app_cursor() as cur:
                cur.execute("SELECT name, status, current_task FROM ai_agents WHERE COALESCE(layer, '') <> 'retired' "
                            "ORDER BY name")
                agents = cur.fetchall()
            busy = [a for a in agents if str(a["status"]).lower() in ("busy", "waiting")]
            lines.append(f"\n🤖 *{len(agents)} agents*, {len(busy)} working now"
                         + "".join(f"\n• {a['name']}: {a['current_task'] or a['status']}" for a in busy[:6]))
        except Exception:
            pass
    lines.append(f"\n🕒 Times in {tz_label}"
                 + ("" if tz_chosen else ". Send /timezone <your city or country> to use your own time."))
    return "\n".join(lines)


async def platform_status(text: str, tz: Optional[dt.tzinfo] = None, tz_label: str = "UTC",
                          tz_chosen: bool = True) -> str:
    try:
        return await asyncio.to_thread(platform_status_sync, text, tz, tz_label, tz_chosen)
    except Exception as exc:
        print(f"[Assistant] platform status failed: {exc}")
        return "I couldn't read AIBridge's run history just now. Check the backend log."


# ---------------------------------------------------------------- data
def engine_ready() -> bool:
    try:
        from agent_engine import runtime
        return bool(runtime.running and "sarah" in runtime.agents)
    except Exception:
        return False


async def ask_data_team(question: str, *, connector_id: str = "", pipeline_id: str = "",
                        who: Optional[Dict[str, str]] = None, title: str = "",
                        timeout_s: float = float(os.getenv("MESSAGING_ANSWER_TIMEOUT", "240"))) -> Optional[Dict[str, Any]]:
    """Ask the Data Team and wait for the final answer. None if the engine isn't available."""
    if not engine_ready() or not (connector_id or pipeline_id):
        return None
    from agent_engine import runtime
    from agent_engine.store import store

    payload: Dict[str, Any] = {"question": question}
    if pipeline_id:
        payload["pipeline_id"] = pipeline_id
    else:
        payload["connector_id"] = connector_id
    task = await runtime.submit("sarah", "answer_question", payload, (title or question)[:300], created_by=who or {})
    wf = task["workflow_id"]
    deadline = asyncio.get_running_loop().time() + timeout_s
    while asyncio.get_running_loop().time() < deadline:
        await asyncio.sleep(1.5)
        steps = await asyncio.to_thread(store.list_tasks, wf, None, None, 100)
        final = next((t["result"]["final"] if isinstance(t["result"].get("final"), dict) else t["result"]
                      for t in steps if t["status"] == "done" and (t.get("result") or {}).get("final")), None)
        if final:
            return _masked(final)
        open_ = [t for t in steps if t["status"] in ("queued", "running", "waiting_approval")]
        failed = [t for t in steps if t["status"] == "failed"]
        if failed and not open_:
            return {"error": failed[0].get("error") or "the Data Team couldn't answer", "workflow_id": wf}
        if open_ and all(t["status"] == "waiting_approval" for t in open_):
            return {"answer": "This answer needs an approval first — see Mission Control → HIL Queue.",
                    "workflow_id": wf}
    return {"error": "That's taking longer than expected. The answer will be in Mission Control → Communications.",
            "workflow_id": wf}


def _masked(final: Dict[str, Any]) -> Dict[str, Any]:
    """Chat users get the analyst view: masked rows, and no personal data in the written answer."""
    out = dict(final)
    role = os.getenv("MESSAGING_ROLE", "analyst")
    try:
        from privacy import mask_rows
        if out.get("rows"):
            out["rows"] = mask_rows(out.get("columns") or [], out["rows"], audience="user", role=role)
    except Exception:
        out["rows"] = []
    if role != "admin" and out.get("answer"):
        out["answer"] = _redact(str(out["answer"]))
    return out


def rows_as_dicts(final: Dict[str, Any], limit: int = 15) -> List[Dict[str, Any]]:
    cols = final.get("columns") or []
    rows = final.get("rows") or []
    out = []
    for r in rows[:limit]:
        out.append(dict(r) if isinstance(r, dict) else dict(zip(cols, r)))
    return out


def allowed(user_id: str) -> bool:
    """MESSAGING_ALLOWED_USERS=comma-separated chat ids / phone numbers. Empty = everyone."""
    raw = os.getenv("MESSAGING_ALLOWED_USERS", "").strip()
    if not raw:
        return True
    return str(user_id) in {x.strip() for x in raw.split(",") if x.strip()}

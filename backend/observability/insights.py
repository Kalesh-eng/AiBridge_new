"""Numbers for the 📡 AI Observability page. All read-only; all scoped to the admin's workspace for chats.

overview()   KPI tiles + one row per day (questions, answered/refused/couldn't, speed, 👍/👎, AI calls, cost)
questions()  most-asked questions, similar wordings grouped (follow-ups by what they were understood as),
             with count, people, departments, answer rate, 👍/👎, speed, last asked and trend vs previous period
quality()    👍/👎 rates by department, recent 👎 with notes, rephrased questions, last Department Test score
trace()      one answer, step by step: gatekeeper, documents, each agent task and every AI call with timings
cost()       tokens and cost by department, agent and day; cost per question; speed per agent
guardrails() refusals, blocked SQL, masked sensitive values, reveal refusals
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from typing import Any, Dict, List, Optional


def _store():
    from agent_engine.store import store
    return store


def _ready() -> None:
    from departments import history
    from . import trace
    history.ensure_tables()
    trace.ensure_tables()


def _rows(sql: str, args: tuple = ()) -> List[Dict[str, Any]]:
    with _store().cursor() as cur:
        cur.execute(sql, args)
        out = []
        for r in cur.fetchall():
            d = dict(r)
            for k, v in d.items():
                if hasattr(v, "isoformat"):
                    d[k] = v.isoformat()
                elif v is not None and type(v).__name__ == "Decimal":
                    d[k] = float(v)
            out.append(d)
        return out


def _f(v: Any, nd: int = 1) -> Optional[float]:
    return None if v is None else round(float(v), nd)


CHAT_PERIOD = "workspace_id=%s AND at > now() - (%s || ' days')::interval"


def _chat_ids_clause() -> str:
    """AI calls that served this workspace's chats: by trace (gatekeeper, documents) or by workflow (agents)."""
    return ("(c.trace_id IN (SELECT trace_id FROM public.chat_history WHERE workspace_id=%s AND trace_id IS NOT NULL) "
            "OR c.workflow_id IN (SELECT workflow_id FROM public.chat_history WHERE workspace_id=%s "
            "AND workflow_id IS NOT NULL))")


# ------------------------------------------------------------------ overview
def overview(ws: str, days: int = 30) -> Dict[str, Any]:
    _ready()
    d = (ws, str(int(days)))
    tiles = _rows(f"""SELECT COUNT(*) AS questions, COUNT(DISTINCT COALESCE(user_email, user_key)) AS people,
        COUNT(*) FILTER (WHERE outcome='answered') AS answered, COUNT(*) FILTER (WHERE outcome='refused') AS refused,
        COUNT(*) FILTER (WHERE outcome IN ('error','no_documents')) AS unanswered,
        ROUND(AVG(seconds)::numeric, 1) AS avg_seconds,
        ROUND((percentile_cont(0.9) WITHIN GROUP (ORDER BY seconds))::numeric, 1) AS p90_seconds,
        COUNT(*) FILTER (WHERE feedback=1) AS thumbs_up, COUNT(*) FILTER (WHERE feedback=-1) AS thumbs_down
        FROM public.chat_history WHERE {CHAT_PERIOD}""", d)[0]
    calls = _rows(f"""SELECT COUNT(*) AS ai_calls, COUNT(*) FILTER (WHERE NOT ok) AS ai_errors,
        COALESCE(SUM(cost_usd), 0) AS cost_usd, COALESCE(SUM(COALESCE(input_tokens,0)+COALESCE(output_tokens,0)), 0) AS tokens
        FROM public.ai_calls c WHERE c.at > now() - (%s || ' days')::interval AND {_chat_ids_clause()}""",
                  (str(int(days)), ws, ws))[0]
    guards = _rows("""SELECT COUNT(*) AS n FROM public.ai_guard_events WHERE (workspace_id=%s OR workspace_id IS NULL)
        AND kind IN ('scope_blocked','unsafe_sql') AND at > now() - (%s || ' days')::interval""", d)[0]["n"]
    daily = _rows(f"""SELECT to_char(date_trunc('day', at), 'YYYY-MM-DD') AS day, COUNT(*) AS questions,
        COUNT(*) FILTER (WHERE outcome='answered') AS answered, COUNT(*) FILTER (WHERE outcome='refused') AS refused,
        COUNT(*) FILTER (WHERE outcome IN ('error','no_documents')) AS unanswered,
        ROUND(AVG(seconds)::numeric, 1) AS avg_seconds,
        COUNT(*) FILTER (WHERE feedback=1) AS thumbs_up, COUNT(*) FILTER (WHERE feedback=-1) AS thumbs_down
        FROM public.chat_history WHERE {CHAT_PERIOD} GROUP BY 1 ORDER BY 1""", d)
    daily_calls = {r["day"]: r for r in _rows(f"""SELECT to_char(date_trunc('day', c.at), 'YYYY-MM-DD') AS day,
        COUNT(*) AS ai_calls, COUNT(*) FILTER (WHERE NOT ok) AS ai_errors, COALESCE(SUM(cost_usd), 0) AS cost_usd
        FROM public.ai_calls c WHERE c.at > now() - (%s || ' days')::interval AND {_chat_ids_clause()}
        GROUP BY 1""", (str(int(days)), ws, ws))}
    for r in daily:
        c = daily_calls.get(r["day"], {})
        r.update(ai_calls=c.get("ai_calls", 0), ai_errors=c.get("ai_errors", 0), cost_usd=_f(c.get("cost_usd"), 6) or 0)
        r["answer_rate"] = round(100 * r["answered"] / r["questions"], 1) if r["questions"] else None
    q = tiles["questions"] or 0
    rated = (tiles["thumbs_up"] or 0) + (tiles["thumbs_down"] or 0)
    tiles.update(calls)
    tiles.update(blocked=guards, cost_usd=_f(tiles["cost_usd"], 6),
                 answer_rate=round(100 * tiles["answered"] / q, 1) if q else None,
                 satisfaction=round(100 * tiles["thumbs_up"] / rated, 1) if rated else None,
                 avg_seconds=_f(tiles["avg_seconds"]), p90_seconds=_f(tiles["p90_seconds"]))
    by_dept = _rows(f"""SELECT department_name, COUNT(*) AS questions,
        ROUND(100.0 * COUNT(*) FILTER (WHERE outcome='answered') / COUNT(*), 1) AS answer_rate,
        COUNT(*) FILTER (WHERE outcome='refused') AS refused,
        COUNT(*) FILTER (WHERE outcome IN ('error','no_documents')) AS unanswered,
        ROUND(AVG(seconds)::numeric, 1) AS avg_seconds,
        COUNT(*) FILTER (WHERE feedback=1) AS thumbs_up, COUNT(*) FILTER (WHERE feedback=-1) AS thumbs_down
        FROM public.chat_history WHERE {CHAT_PERIOD} GROUP BY department_name ORDER BY questions DESC""", d)
    return {"days": int(days), "tiles": tiles, "daily": daily, "departments": by_dept}


# ------------------------------------------------------------------ most-asked questions
STOP = set("""a an the is are was were be been do does did of for on in to at by with from and or our we us you your
i me my it its this that these those what whats what's which who whom how much many can could would should will
please tell show give list about there their them any some all get got have has had let lets let's know want need
like than then so just also more most per each every""".split())


def _tokens(text: str) -> List[str]:
    words = re.findall(r"[a-z0-9%]+", (text or "").lower())
    out = []
    for w in words:
        if w in STOP or len(w) < 2:
            continue
        if len(w) > 3 and w.endswith("ies"):
            w = w[:-3] + "y"
        elif len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        out.append(w)
    return out


def _jaccard(a: set, b: set) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def group_questions(rows: List[Dict[str, Any]], threshold: float = 0.6) -> List[Dict[str, Any]]:
    """Group similar questions. Follow-ups count as what they were understood as (rewritten)."""
    groups: List[Dict[str, Any]] = []
    index: Dict[frozenset, Dict[str, Any]] = {}
    for r in rows:
        text = r.get("rewritten") or r["question"]
        sig = frozenset(_tokens(text))
        if not sig:
            continue
        g = index.get(sig)
        if g is None:
            best, score = None, 0.0
            for cand in groups:
                s = _jaccard(sig, cand["sig"])
                if s > score:
                    best, score = cand, s
            if best is not None and score >= threshold:
                g = best
            else:
                g = {"sig": sig, "rows": [], "phrasings": Counter()}
                groups.append(g)
            index[sig] = g
        g["rows"].append(r)
        g["phrasings"][r["question"].strip()] += 1
    return groups


def questions(ws: str, days: int = 30, limit: int = 30) -> Dict[str, Any]:
    _ready()
    rows = _rows("""SELECT id, at, question, rewritten, department_name, outcome, seconds, feedback,
        COALESCE(user_email, user_key) AS person,
        (at > now() - (%s || ' days')::interval) AS current
        FROM public.chat_history WHERE workspace_id=%s AND NOT superseded
        AND at > now() - (%s || ' days')::interval ORDER BY at DESC LIMIT 20000""",
                 (str(int(days)), ws, str(int(days) * 2)))
    out = []
    for g in group_questions(rows):
        cur = [r for r in g["rows"] if r["current"]]
        if not cur:
            continue
        prev = len(g["rows"]) - len(cur)
        n = len(cur)
        secs = [r["seconds"] for r in cur if r["seconds"] is not None]
        rated = [r["feedback"] for r in cur if r["feedback"]]
        depts = Counter(r["department_name"] or "—" for r in cur)
        understood = Counter(r["rewritten"] for r in cur if r.get("rewritten"))
        out.append({
            "question": g["phrasings"].most_common(1)[0][0],
            "understood_as": understood.most_common(1)[0][0] if understood else None,
            "asked": n, "people": len({r["person"] for r in cur}),
            "departments": dict(depts.most_common()),
            "answered": sum(r["outcome"] == "answered" for r in cur),
            "refused": sum(r["outcome"] == "refused" for r in cur),
            "unanswered": sum(r["outcome"] in ("error", "no_documents") for r in cur),
            "answer_rate": round(100 * sum(r["outcome"] == "answered" for r in cur) / n, 1),
            "thumbs_up": sum(1 for f in rated if f > 0), "thumbs_down": sum(1 for f in rated if f < 0),
            "avg_seconds": round(sum(secs) / len(secs), 1) if secs else None,
            "last_asked": max(r["at"] for r in cur),
            "previous": prev, "trend": (None if not prev else round(100 * (n - prev) / prev, 0)),
            "phrasings": [p for p, _ in g["phrasings"].most_common(4)],
            "ids": [r["id"] for r in cur][:200],
        })
    out.sort(key=lambda x: (-x["asked"], -x["people"]))
    rising = sorted([q for q in out if q["asked"] >= 3 and (q["trend"] is None or q["trend"] >= 50)],
                    key=lambda x: -(x["asked"] - x["previous"]))[:5]
    return {"days": int(days), "questions": out[:limit], "distinct": len(out), "rising": rising}


# ------------------------------------------------------------------ quality
def quality(ws: str, days: int = 30) -> Dict[str, Any]:
    _ready()
    d = (ws, str(int(days)))
    by_dept = _rows(f"""SELECT department_name, COUNT(*) FILTER (WHERE feedback=1) AS thumbs_up,
        COUNT(*) FILTER (WHERE feedback=-1) AS thumbs_down, COUNT(*) AS questions
        FROM public.chat_history WHERE {CHAT_PERIOD} GROUP BY department_name ORDER BY questions DESC""", d)
    for r in by_dept:
        rated = r["thumbs_up"] + r["thumbs_down"]
        r["satisfaction"] = round(100 * r["thumbs_up"] / rated, 1) if rated else None
    down = _rows(f"""SELECT id, at, department_name, question, answer, feedback_note, sql, outcome,
        COALESCE(user_email, user_key) AS person FROM public.chat_history
        WHERE {CHAT_PERIOD} AND feedback=-1 ORDER BY at DESC LIMIT 30""", d)
    from departments import history
    rephrased = history.insights(ws, days).get("rephrased", [])
    test = _rows("SELECT id, started_at, finished_at, businesses, score FROM public.dept_eval_runs "
                 "WHERE status='done' ORDER BY started_at DESC LIMIT 1") if _has_table("dept_eval_runs") else []
    return {"days": int(days), "departments": by_dept, "thumbs_down": down, "rephrased": rephrased,
            "last_test": test[0] if test else None}


def _has_table(name: str) -> bool:
    return bool(_rows("SELECT 1 AS x FROM information_schema.tables WHERE table_schema='public' AND table_name=%s",
                      (name,)))


# ------------------------------------------------------------------ trace
def trace(ws: str, history_id: int) -> Optional[Dict[str, Any]]:
    _ready()
    chat = _rows("SELECT * FROM public.chat_history WHERE id=%s AND workspace_id=%s", (int(history_id), ws))
    if not chat:
        return None
    c = chat[0]
    calls = _rows("""SELECT id, at, agent, purpose, provider, model, ms, prompt_chars, reply_chars, input_tokens,
        output_tokens, cost_usd, ok, error, task_id, (trace_id IS NOT NULL) AS chat_step FROM public.ai_calls
        WHERE (trace_id=%s AND %s IS NOT NULL) OR (workflow_id=%s AND %s IS NOT NULL) ORDER BY at, id""",
                  (c.get("trace_id"), c.get("trace_id"), c.get("workflow_id"), c.get("workflow_id")))
    tasks = []
    if c.get("workflow_id"):
        tasks = _rows("""SELECT id::text AS id, agent_name AS agent, task_type AS kind, description AS title, status,
            created_at, started_at, completed_at, error FROM public.agent_tasks
            WHERE metadata->>'workflow_id'=%s ORDER BY created_at""", (c["workflow_id"],))
    guards = _rows("""SELECT at, kind, detail FROM public.ai_guard_events
        WHERE (trace_id=%s AND %s IS NOT NULL) OR (workflow_id=%s AND %s IS NOT NULL) ORDER BY at""",
                   (c.get("trace_id"), c.get("trace_id"), c.get("workflow_id"), c.get("workflow_id")))
    total_ms = sum(x["ms"] or 0 for x in calls)
    return {"chat": c, "calls": calls, "tasks": tasks, "guards": guards,
            "totals": {"ai_calls": len(calls), "ai_ms": total_ms,
                       "tokens": sum((x["input_tokens"] or 0) + (x["output_tokens"] or 0) for x in calls),
                       "cost_usd": round(sum(x["cost_usd"] or 0 for x in calls), 6),
                       "errors": sum(1 for x in calls if not x["ok"])}}


# ------------------------------------------------------------------ cost & speed
def cost(ws: str, days: int = 30) -> Dict[str, Any]:
    _ready()
    p = (str(int(days)), ws, ws)
    by_agent = _rows(f"""SELECT agent, COUNT(*) AS calls, COUNT(*) FILTER (WHERE NOT ok) AS errors,
        ROUND(AVG(ms))::int AS avg_ms, (percentile_cont(0.9) WITHIN GROUP (ORDER BY ms))::int AS p90_ms,
        COALESCE(SUM(COALESCE(input_tokens,0)+COALESCE(output_tokens,0)),0) AS tokens, COALESCE(SUM(cost_usd),0) AS cost_usd
        FROM public.ai_calls c WHERE c.at > now() - (%s || ' days')::interval AND {_chat_ids_clause()}
        GROUP BY agent ORDER BY calls DESC""", p)
    by_purpose = _rows(f"""SELECT purpose, agent, COUNT(*) AS calls, ROUND(AVG(ms))::int AS avg_ms,
        COALESCE(SUM(cost_usd),0) AS cost_usd FROM public.ai_calls c
        WHERE c.at > now() - (%s || ' days')::interval AND {_chat_ids_clause()}
        GROUP BY purpose, agent ORDER BY avg_ms DESC NULLS LAST LIMIT 15""", p)
    by_dept = _rows("""SELECT h.department_name, COUNT(DISTINCT h.id) AS questions, COUNT(c.id) AS ai_calls,
        COALESCE(SUM(COALESCE(c.input_tokens,0)+COALESCE(c.output_tokens,0)),0) AS tokens,
        COALESCE(SUM(c.cost_usd),0) AS cost_usd
        FROM public.chat_history h LEFT JOIN public.ai_calls c
          ON (c.trace_id = h.trace_id) OR (c.workflow_id = h.workflow_id AND h.workflow_id IS NOT NULL)
        WHERE h.workspace_id=%s AND h.at > now() - (%s || ' days')::interval
        GROUP BY h.department_name ORDER BY cost_usd DESC, questions DESC""", (ws, str(int(days))))
    for r in by_dept:
        r["cost_per_question"] = round(r["cost_usd"] / r["questions"], 6) if r["questions"] else None
        r["calls_per_question"] = round(r["ai_calls"] / r["questions"], 1) if r["questions"] else None
    providers = _rows(f"""SELECT COALESCE(provider, '?') AS provider, COALESCE(model, '') AS model, COUNT(*) AS calls
        FROM public.ai_calls c WHERE c.at > now() - (%s || ' days')::interval AND {_chat_ids_clause()}
        GROUP BY 1, 2 ORDER BY calls DESC""", p)
    return {"days": int(days), "agents": by_agent, "steps": by_purpose, "departments": by_dept, "providers": providers}


# ------------------------------------------------------------------ guardrails
def guardrails(ws: str, days: int = 30) -> Dict[str, Any]:
    _ready()
    d = (ws, str(int(days)))
    kinds = _rows("""SELECT kind, COUNT(*) AS n FROM public.ai_guard_events
        WHERE (workspace_id=%s OR workspace_id IS NULL) AND at > now() - (%s || ' days')::interval
        GROUP BY kind ORDER BY n DESC""", d)
    recent = _rows("""SELECT at, kind, department, detail FROM public.ai_guard_events
        WHERE (workspace_id=%s OR workspace_id IS NULL) AND at > now() - (%s || ' days')::interval
        ORDER BY at DESC LIMIT 40""", d)
    refused = _rows(f"""SELECT department_name, belongs_to, COUNT(*) AS n FROM public.chat_history
        WHERE {CHAT_PERIOD} AND outcome='refused' GROUP BY 1, 2 ORDER BY n DESC LIMIT 15""", d)
    reveals = (_rows("""SELECT outcome, COUNT(*) AS n FROM public.privacy_reveal_log
        WHERE at > now() - (%s || ' days')::interval GROUP BY outcome ORDER BY n DESC""", (str(int(days)),))
               if _has_table("privacy_reveal_log") else [])
    return {"days": int(days), "kinds": kinds, "recent": recent, "refused": refused, "reveals": reveals}

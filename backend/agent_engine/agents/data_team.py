"""Data Team — works for clients.

    question ─► Sarah (SQL) ─► Quinn (quality) ─► Marcus (insights) ─► Maya (answer, any language)
                    ▲              │
                    └── revise ────┘   Quinn can send Sarah back once

Sarah queries a connector's database or a saved pipeline's warehouse,
read-only, validating every query with EXPLAIN before running it.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List

from .. import data_access, hooks
from ..base import AgentError, BaseAgent, Done, Handoff, NeedApproval, carry
from ..config import settings
from ..safety import check_select_sql, clean_sql, ensure_limit

CTX = ("question", "connector_id", "pipeline_id", "schema", "language", "deliver",
       "business_context", "persona", "original_question", "department", "department_scope")


def _preview(result: Dict[str, Any], n: int = 15) -> str:
    """Rows as the AI sees them: sensitive values masked by policy and pattern."""
    cols = result.get("columns") or []
    rows = (result.get("rows") or [])[:n]
    try:
        from privacy import mask_rows
        rows = mask_rows(cols, rows, audience="ai")
    except Exception:
        rows = [["[MASKED]" for _ in r] for r in rows]  # fail closed
    return json.dumps({"columns": cols, "rows": rows}, default=str)[:6000]


class Sarah(BaseAgent):
    id, name, team = "sarah", "Sarah", "data"
    skills = "Answers data questions with validated, read-only SQL"
    timeout_s = 300

    SYSTEM = """You are Sarah, a senior data analyst writing PostgreSQL SQL.
Reply with JSON only:
{"sql": "<one query or null>", "explanation": "<one sentence>", "cannot_answer": null}

Rules — follow all of them:
1. Use ONLY tables and columns that appear in SCHEMA. Never invent a name.
   If SCHEMA cannot answer the question, set "sql": null and explain in "cannot_answer".
2. Qualify every table as SCHEMA shows it (schema.table). Quote mixed-case column names ("Model").
3. One read-only SELECT (CTEs allowed). Never INSERT/UPDATE/DELETE/DDL.
4. Money stored as text (samples like '$75,000.00') must be cast before maths or sorting:
   CAST(REPLACE(REPLACE(col, '$', ''), ',', '') AS NUMERIC)
5. Flags stored as 'Y'/'N' text are compared with 'Y'/'N', not true/false.
6. Match literal filters to the sample values (case, spelling, codes).
7. "Top N" questions: ORDER BY ... LIMIT N. Give computed columns clear aliases.
8. Notes after "--" come from the client's data dictionary: follow their meaning, links and values.
   When "stored variants" are listed for a column, filters and GROUP BY must treat each variant as its
   standard value (e.g. CASE col WHEN 'PETROL' THEN 'Petrol' ... ELSE col END)."""

    async def stage_start(self, ctx):
        p = ctx.payload
        question = (p.get("question") or p.get("instruction") or "").strip()
        if not question:
            raise AgentError("no question was given")
        p["question"] = question

        await ctx.activity("Reading the schema…")
        try:
            src = data_access.resolve_source(p.get("connector_id"), p.get("pipeline_id"), p.get("schema"))
            schema_text = await data_access.schema_text(src)
        except data_access.DataSourceError as exc:
            raise AgentError(str(exc))
        dept_scope = p.get("department_scope")
        if dept_scope is not None:  # department assistant: only its tables, only its rows
            from departments.enforce import filter_schema_text
            schema_text = filter_schema_text(schema_text, dept_scope)

        errors: List[str] = []
        result, sql, reply, attempt = None, "", {}, 0
        for attempt in range(1, settings.sql_max_attempts + 1):
            await ctx.activity(f"Writing SQL (attempt {attempt})…")
            prompt = f"SCHEMA ({src['label']}):\n{schema_text}\n\nQUESTION: {question}"
            if p.get("business_context"):
                prompt += ("\n\nBUSINESS CONTEXT — the client's own definitions; follow them exactly:\n"
                           + str(p["business_context"])[:3000])
            if p.get("review_feedback"):
                prompt += (f"\n\nQUINN (quality reviewer) rejected the previous query: {p['review_feedback']}"
                           f"\nPrevious SQL:\n{p.get('previous_sql', '')}\nWrite a corrected query.")
            if errors:
                prompt += "\n\nYOUR EARLIER ATTEMPTS FAILED — don't repeat them:\n" + "\n---\n".join(errors[-2:])
            reply = await ctx.llm(self.SYSTEM, prompt, purpose="nl2sql", expect_json=True)
            if not isinstance(reply, dict):
                errors.append("Reply was not a JSON object.")
                continue
            if not reply.get("sql"):
                reason = reply.get("cannot_answer") or "the connected tables don't hold the data needed"
                return Done(output={"cannot_answer": reason}, summary=f"Can't answer from this data: {reason}",
                            handoffs=[Handoff("maya", "compose_answer", {**carry(p, *CTX), "cannot_answer": reason},
                                              "Explain why we can't answer")])
            sql = clean_sql(str(reply["sql"]))
            if dept_scope is not None:
                from departments.enforce import ScopeError, apply_scope
                try:
                    sql = apply_scope(sql, dept_scope)
                except ScopeError as exc:
                    errors.append(f"SQL:\n{sql}\nBLOCKED: {exc}. Use only the tables in SCHEMA.")
                    _guard("scope_blocked", f"{exc} | {sql}", p.get("department"))
                    continue
            ok, why = check_select_sql(sql)
            if not ok:
                errors.append(f"SQL:\n{sql}\nBLOCKED by safety check: {why}")
                _guard("unsafe_sql", f"{why} | {sql}", p.get("department"))
                continue
            sql = ensure_limit(sql, settings.max_rows)
            await ctx.activity("Checking every column exists…")
            plan_error = await data_access.explain(src, sql)
            if plan_error:
                errors.append(f"SQL:\n{sql}\nDATABASE REJECTED IT: {plan_error}")
                continue
            await ctx.activity("Running the query…")
            try:
                result = await data_access.execute(src, sql)
            except Exception as exc:
                errors.append(f"SQL:\n{sql}\nFAILED: {str(exc)[:400]}")
                continue
            break

        if result is None:
            raise AgentError(f"no valid query after {settings.sql_max_attempts} attempts. "
                             f"Last problem: {(errors[-1] if errors else 'unknown')[-300:]}")
        payload = {**carry(p, *CTX), "sql": sql, "explanation": reply.get("explanation"),
                   "result": result, "attempts": attempt, "revision": p.get("revision", 0)}
        return Done(output={"sql": sql, "row_count": result["row_count"], "attempts": attempt},
                    summary=f"Query returned {result['row_count']} row(s) (attempt {attempt})",
                    handoffs=[Handoff("quinn", "review_result", payload, "Quality-check Sarah's result")])


_CURRENCY_TEXT = re.compile(r"^\s*[$€£₹]\s?-?[\d,]+(\.\d+)?\s*$|^\s*-?\d{1,3}(,\d{3})+(\.\d+)?\s*$")


def quality_checks(result: Dict[str, Any]) -> List[Dict[str, str]]:
    checks: List[Dict[str, str]] = []
    cols, rows = result.get("columns") or [], result.get("rows") or []
    if not rows:
        return [{"level": "warn", "check": "empty", "detail": "the query returned no rows"}]
    if result.get("truncated"):
        checks.append({"level": "info", "check": "truncated", "detail": f"only the first {len(rows)} rows kept"})
    for i, col in enumerate(cols):
        values = [r[i] for r in rows if i < len(r) and r[i] is not None]
        if not values:
            checks.append({"level": "warn", "check": "all_null", "detail": f"column '{col}' is entirely NULL"})
            continue
        texts = [v for v in values if isinstance(v, str)]
        if texts and sum(1 for v in texts if _CURRENCY_TEXT.match(v)) >= max(1, len(texts) // 2):
            checks.append({"level": "warn", "check": "numeric_text",
                           "detail": f"column '{col}' holds numbers as text (e.g. {texts[0]!r})"})
    seen, dupes = set(), 0
    for r in rows:
        key = json.dumps(r, default=str)
        dupes += key in seen
        seen.add(key)
    if dupes:
        checks.append({"level": "warn", "check": "duplicates", "detail": f"{dupes} duplicated row(s)"})
    return checks


class Quinn(BaseAgent):
    id, name, team = "quinn", "Quinn", "data"
    skills = "Checks every result before anyone sees it; scans sources for sensitive data; builds the data dictionary"
    timeout_s = 600

    SYSTEM = """You are Quinn, a strict data-quality reviewer.
Decide whether the SQL and its result correctly answer the question: wrong table or column,
wrong join or aggregation, missing filter, text-number sorting, suspicious empty result.
Reply with JSON only:
{"verdict": "pass" | "revise", "score": 0-100, "issues": ["..."], "fix_hint": "<what to change, or null>"}
Only say "revise" for problems that change the answer."""

    async def stage_start(self, ctx):
        p = ctx.payload
        if ctx.task["kind"] == "privacy_scan":
            return await self._privacy_scan(ctx)
        if ctx.task["kind"] == "build_dictionary":
            from dictionary import agent as dictionary_agent
            return await dictionary_agent.build(ctx)
        if ctx.task["kind"] == "describe_dictionary":
            from dictionary import agent as dictionary_agent
            return await dictionary_agent.describe_step(ctx)
        if ctx.task["kind"] == "instruction":  # a question asked directly to Quinn goes through the team
            return Done(summary="Passing your question to Sarah first",
                        handoffs=[Handoff("sarah", "answer_question", {**carry(p, *CTX), "question": p.get("instruction")},
                                          f"Q: {str(p.get('instruction'))[:120]}")])
        result = p.get("result") or {}
        await ctx.activity("Running data-quality checks…")
        checks = quality_checks(result)
        review = await ctx.llm(
            self.SYSTEM,
            f"QUESTION: {p.get('question')}\n\nSQL:\n{p.get('sql')}\n\nRESULT:\n{_preview(result)}"
            f"\n\nAUTOMATED CHECKS:\n{json.dumps(checks)}", purpose="quality_review", expect_json=True)
        if not isinstance(review, dict):
            review = {"verdict": "pass", "score": 50, "issues": ["review unreadable"]}
        verdict, score = str(review.get("verdict", "pass")).lower(), int(review.get("score") or 0)
        revision = int(p.get("revision", 0))
        if verdict == "revise" and revision < 1:
            feedback = review.get("fix_hint") or "; ".join(review.get("issues") or []) or "result looks wrong"
            return Done(output={"verdict": "revise", "score": score, "checks": checks},
                        summary=f"Sent back to Sarah (score {score}): {feedback[:200]}",
                        handoffs=[Handoff("sarah", "answer_question",
                                          {**carry(p, *CTX), "review_feedback": feedback,
                                           "previous_sql": p.get("sql"), "revision": revision + 1},
                                          "Revise query per Quinn's review")])
        quality = {"verdict": "pass" if verdict == "pass" else "pass_with_warnings", "score": score,
                   "issues": review.get("issues") or [], "checks": checks}
        return Done(output=quality, summary=f"Quality {quality['verdict']} (score {score})",
                    handoffs=[Handoff("marcus", "find_insights",
                                      {**carry(p, *CTX, "sql", "explanation", "result", "attempts"), "quality": quality},
                                      "Find business insights")])


    # ------------------------------------------------------------ privacy scan
    async def _privacy_scan(self, ctx):
        import asyncio as _asyncio
        from privacy import scan_connector

        cid = ctx.payload.get("connector_id")
        if not cid:
            raise AgentError("connector_id is required for a sensitive-data scan")
        await ctx.activity("Scanning columns for sensitive data…")
        try:
            report = await _asyncio.to_thread(scan_connector, cid, ctx.payload.get("tables") or None)
        except Exception as exc:
            raise AgentError(f"couldn't scan the connector: {exc}")
        pending = [f for f in report["found"] if f["status"] == "pending"]
        if not pending:
            return Done(output={"scan": report},
                        summary=(f"Scanned {report['columns']} column(s) in {report['connector']}: "
                                 f"no new sensitive data found"), final=True)
        restricted = sum(1 for f in pending if f["level"] == "restricted")
        await ctx.save_payload(policy_ids=[f["id"] for f in pending])
        return NeedApproval(
            title=f"Mask {len(pending)} sensitive column(s) in {report['connector']}",
            summary=(f"{restricted} restricted, {len(pending) - restricted} confidential: "
                     + ", ".join(f"{f['table_name']}.{f['column_name']} ({f['label']})" for f in pending[:8])
                     + (" …" if len(pending) > 8 else "")),
            details={"privacy": [{k: f.get(k) for k in ("id", "table_name", "column_name", "label", "level",
                                                         "method", "mask_at_load", "detected_by", "match_ratio")}
                                 for f in pending], "connector": report["connector"]},
            next_stage="privacy_apply", reject_stage="privacy_reject", risk="medium")

    async def stage_privacy_apply(self, ctx):
        import asyncio as _asyncio
        from privacy import policy as _policy

        by = (ctx.payload.get("_approval") or {}).get("by") or "reviewer"
        n = await _asyncio.to_thread(_policy.set_status_for_ids, ctx.payload.get("policy_ids") or [], "active", by)
        return Done(output={"activated": n}, summary=f"Masking is now active on {n} column(s)", final=True)

    async def stage_dictionary_apply(self, ctx):
        from dictionary import agent as dictionary_agent
        return await dictionary_agent.apply(ctx)

    async def stage_dictionary_reject(self, ctx):
        from dictionary import agent as dictionary_agent
        return await dictionary_agent.reject(ctx)

    async def stage_privacy_reject(self, ctx):
        import asyncio as _asyncio
        from privacy import policy as _policy

        by = (ctx.payload.get("_approval") or {}).get("by") or "reviewer"
        n = await _asyncio.to_thread(_policy.set_status_for_ids, ctx.payload.get("policy_ids") or [], "rejected", by)
        return Done(output={"rejected": n}, summary=f"Masking suggestions rejected for {n} column(s)", final=True)


class Marcus(BaseAgent):
    id, name, team = "marcus", "Marcus", "data"
    skills = "Turns validated results into insights and actions; proposes client specialist agents and departments"
    timeout_s = 180

    SYSTEM = """You are Marcus, a business strategist. Base every statement on the data given; never invent numbers.
Reply with JSON only:
{"headline": "<one sentence>", "insights": [{"title": "...", "detail": "...", "action": "..."}], "caveats": ["..."]}
3-5 insights when the data supports them, fewer when it doesn't."""

    async def stage_start(self, ctx):
        p = ctx.payload
        if ctx.task["kind"] == "propose_agents":
            from knowledge.agents import propose
            return await propose(ctx)
        if ctx.task["kind"] == "propose_departments":
            from departments.propose import propose as propose_departments
            return await propose_departments(ctx)
        if ctx.task["kind"] == "instruction":
            return Done(summary="Getting the data from Sarah first",
                        handoffs=[Handoff("sarah", "answer_question", {**carry(p, *CTX), "question": p.get("instruction")},
                                          f"Q: {str(p.get('instruction'))[:120]}")])
        result = p.get("result") or {}
        if not result.get("rows"):
            insights = {"headline": "No data matched the question.", "insights": [],
                        "caveats": ["The query returned no rows — the filter may be too narrow."]}
        else:
            await ctx.activity("Looking for patterns and actions…")
            insights = await ctx.llm(
                self.SYSTEM, f"QUESTION: {p.get('question')}\n\nDATA ({result.get('row_count')} rows):\n"
                f"{_preview(result, 50)}\n\nQUALITY NOTES: {json.dumps((p.get('quality') or {}).get('issues', []))}",
                purpose="insights", expect_json=True)
            if not isinstance(insights, dict):
                insights = {"headline": "", "insights": [], "caveats": ["insight generation failed"]}
        return Done(output=insights, summary=f"{len(insights.get('insights') or [])} insight(s) found",
                    handoffs=[Handoff("maya", "compose_answer",
                                      {**carry(p, *CTX, "sql", "explanation", "result", "quality", "attempts"),
                                       "insights": insights}, "Write and deliver the answer")])


    async def stage_activate_agents(self, ctx):
        from knowledge.agents import activate
        return await activate(ctx)

    async def stage_reject_agents(self, ctx):
        from knowledge.agents import reject
        return await reject(ctx)

    async def stage_activate_departments(self, ctx):
        from departments.propose import activate
        return await activate(ctx)

    async def stage_reject_departments(self, ctx):
        from departments.propose import reject
        return await reject(ctx)


class Maya(BaseAgent):
    id, name, team = "maya", "Maya", "data"
    skills = "Writes the final answer in the client's language and delivers it"
    timeout_s = 180

    SYSTEM = """You are Maya, who explains data results to business people.
Write in {language}. Clear and short (under 150 words). Use the numbers given; never invent any.
Reply with JSON only: {{"answer": "<markdown answer>"}}"""

    async def stage_start(self, ctx):
        p = ctx.payload
        if ctx.task["kind"] == "instruction":
            return Done(summary="Getting the answer from the team first",
                        handoffs=[Handoff("sarah", "answer_question", {**carry(p, *CTX), "question": p.get("instruction")},
                                          f"Q: {str(p.get('instruction'))[:120]}")])
        language = p.get("language") or settings.default_language
        result = p.get("result") or {}
        if p.get("cannot_answer"):
            answer = (f"I couldn't answer this from the connected data: {p['cannot_answer']}. "
                      "Try another connector or pipeline, or name the table you mean.")
            if language.lower() != "english":
                answer = await self._translate(ctx, answer, language)
        else:
            await ctx.activity(f"Writing the answer in {language}…")
            system = self.SYSTEM.format(language=language)
            persona = p.get("persona") or {}
            if persona.get("name"):
                system += (f"\nWrite as {persona['name']}, the client's {persona.get('role') or 'specialist'}, "
                           "using the client's own terms.")
            reply = await ctx.llm(
                system,
                f"QUESTION: {p.get('question')}\n\nRESULT ({result.get('row_count')} rows):\n{_preview(result, 20)}"
                f"\n\nINSIGHTS:\n{json.dumps(p.get('insights', {}))[:4000]}", purpose="compose_answer", expect_json=True)
            answer = reply.get("answer", "") if isinstance(reply, dict) else str(reply)

        insights = p.get("insights") or {}
        final = {
            "question": p.get("question"), "answer": answer, "language": language,
            "sql": p.get("sql"), "explanation": p.get("explanation"),
            "columns": result.get("columns", []), "rows": (result.get("rows") or [])[:50],
            "row_count": result.get("row_count", 0), "truncated": result.get("truncated", False),
            "headline": insights.get("headline"), "insights": insights.get("insights", []),
            "caveats": insights.get("caveats", []), "quality": p.get("quality"),
            "attempts": p.get("attempts"), "cannot_answer": p.get("cannot_answer"),
            "agent": (p.get("persona") or {}).get("name"),
        }
        deliver = p.get("deliver") or {}
        if deliver.get("channel") == "whatsapp" and deliver.get("to"):
            if settings.owner_whatsapp and deliver["to"] == settings.owner_whatsapp:
                return await self._send(ctx, final, deliver)
            return NeedApproval(title=f"Send answer by WhatsApp to {deliver['to']}", summary=answer[:600],
                                details={"to": deliver["to"], "message": answer}, next_stage="send",
                                reject_stage="skip_send", risk="medium", output=final)
        return Done(output=final, summary=f"Answer ready: {(insights.get('headline') or answer)[:200]}", final=True)

    async def _translate(self, ctx, text: str, language: str) -> str:
        translator = hooks.get_hook("AGENT_TRANSLATOR")
        if translator is not None:
            return str(await hooks.call(translator, text, language))
        return await ctx.llm(f"Translate into {language}. Keep markdown and numbers. Reply with the translation only.",
                             text, purpose="translate")

    async def _send(self, ctx, final: Dict[str, Any], deliver: Dict[str, Any]):
        sender = hooks.get_hook("AGENT_WHATSAPP_SENDER")
        if sender is None:
            final["delivery"] = "not sent: no WhatsApp sender configured"
        else:
            await hooks.call(sender, deliver["to"], final["answer"])
            final["delivery"] = f"sent by WhatsApp to {deliver['to']}"
        return Done(output=final, summary=final["delivery"], final=True)

    async def stage_send(self, ctx):
        return await self._send(ctx, dict(ctx.task.get("result") or {}), ctx.payload.get("deliver") or {})

    async def stage_skip_send(self, ctx):
        final = dict(ctx.task.get("result") or {})
        final["delivery"] = "not sent: delivery was rejected"
        return Done(output=final, summary="Delivery rejected; answer kept", final=True)


DATA_TEAM = [Sarah, Quinn, Marcus, Maya]


def _guard(kind: str, detail: str, department=None) -> None:
    try:
        from observability import trace
        trace.guard(kind, detail, department)
    except Exception:
        pass

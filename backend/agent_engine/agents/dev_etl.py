"""Dev ETL — builds, runs and diagnoses pipelines through the real ETL Agent.

    "Build a warehouse from used_car_10k_sample.csv, goals: price by fuel type…"
      ─► understand the request (which connector, tables, goals, SCD, schemas)
      ─► /pipeline/run-phase-1          AI designs the model
      ─► ⏸ YOU review the model         (Mission Control approval)
      ─► /pipeline/approve-model        AI writes the SQL
      ─► ⏸ YOU review the SQL
      ─► /pipeline/approve-sql → /pipeline/save → /pipeline/execute-async
      ─► reports rows loaded, quality score and any self-healing fixes

The pipeline is saved under the requesting user's workspace, so it appears in
Pipelines exactly as if it were built by hand. Running an existing pipeline
always needs approval too, because it writes to the warehouse.
"""
from __future__ import annotations

import asyncio
import difflib
import json
from typing import Any, Dict, List, Optional

from .. import appclient
from ..base import AgentError, BaseAgent, Done, NeedApproval

PLAN_SYSTEM = """You are Dev, AIBridge's ETL engineer. Turn the user's request into ONE action.
Reply with JSON only:
{"action": "build_pipeline" | "run_pipeline" | "diagnose" | "unclear",
 "source_connector": "<connector name from the list, or null>",
 "target_connector": "<connector name for the warehouse, or null>",
 "tables": ["<source table names, empty = all>"],
 "pipeline": "<existing pipeline name for run_pipeline, or null>",
 "pipeline_name": "<short name for a new pipeline>",
 "source_description": "<one sentence describing the source data>",
 "analytics_goals": "<what to measure, as the user said it>",
 "scd_type": "1" | "2" | "3",
 "staging_schema": "<schema or null>",
 "warehouse_schema": "<schema or null>",
 "error_log": "<the error text to diagnose, or null>",
 "question": "<what you need to ask when action is unclear, or null>"}
Use only names that appear in the lists. Never invent connectors, pipelines or tables."""

DIAGNOSE_SYSTEM = """You are Dev, a senior ETL engineer. Diagnose the pipeline failure from the log.
Reply with JSON only:
{"likely_cause": "...", "evidence": ["log lines that show it"], "fix_steps": ["..."], "risk": "low|medium|high"}
Be concrete; never guess at names you can't see in the log."""

POLL_S = 3


def _match(name: Optional[str], items: List[Dict[str, Any]], key: str = "name") -> Optional[Dict[str, Any]]:
    if not name:
        return None
    lowered = {str(i.get(key, "")).lower(): i for i in items}
    if name.lower() in lowered:
        return lowered[name.lower()]
    for item_name, item in lowered.items():
        if name.lower() in item_name or item_name in name.lower():
            return item
    close = difflib.get_close_matches(name.lower(), list(lowered), n=1, cutoff=0.6)
    return lowered[close[0]] if close else None


def _model_summary(data_model: Dict[str, Any]) -> Dict[str, Any]:
    def names(key: str) -> List[str]:
        out = []
        for t in data_model.get(key) or []:
            out.append(t.get("table_name") or t.get("name") or str(t)[:60] if isinstance(t, dict) else str(t))
        return out
    return {"facts": names("fact_tables"), "dimensions": names("dimension_tables")}


class DevETL(BaseAgent):
    id, name, team = "dev_etl", "Dev ETL", "data"
    skills = "Builds, runs and diagnoses pipelines through the ETL Agent"
    timeout_s = 3600

    # ---------------------------------------------------------------- entry
    async def stage_start(self, ctx):
        kind = ctx.task["kind"]
        if kind == "instruction":
            return await self._from_instruction(ctx)
        if kind == "build_pipeline":
            return await self._design(ctx)
        if kind == "run_pipeline":
            return self._ask_to_run(ctx.payload)
        if kind == "diagnose":
            return await self._diagnose(ctx, ctx.payload.get("error_log") or "", ctx.payload.get("pipeline_id"))
        raise AgentError(f"Dev ETL doesn't know how to '{kind}'")

    async def _from_instruction(self, ctx):
        p = ctx.payload
        await ctx.activity("Reading your request…")
        connectors = (await appclient.get("/connector/list", ctx.user)).get("connectors", [])
        pipelines = await appclient.get("/pipeline/list", ctx.user)
        pipelines = pipelines.get("pipelines", pipelines if isinstance(pipelines, list) else [])
        plan = await ctx.llm(
            PLAN_SYSTEM,
            f"CONNECTORS: {json.dumps([{'name': c['name'], 'type': c['connector_type'], 'role': c.get('role')} for c in connectors])}\n"
            f"PIPELINES: {json.dumps([pl.get('name') for pl in pipelines][:100])}\n\nREQUEST: {p.get('instruction')}",
            purpose="plan_etl", expect_json=True)
        if not isinstance(plan, dict):
            raise AgentError("couldn't understand the request; try naming the connector and the goals")
        action = plan.get("action")

        if action == "diagnose":
            return await self._diagnose(ctx, plan.get("error_log") or p.get("instruction") or "", None)

        if action == "run_pipeline":
            pl = _match(plan.get("pipeline"), pipelines)
            if not pl:
                raise AgentError(f"no pipeline called '{plan.get('pipeline')}' — check Pipelines for the exact name")
            await ctx.save_payload(pipeline_id=pl["id"], pipeline_name=pl.get("name"),
                                   reason=p.get("instruction"))
            return self._ask_to_run(ctx.payload)

        if action != "build_pipeline":
            raise AgentError(plan.get("question") or
                             "I couldn't tell what to build or run. Name the source connector and what to measure.")

        src = _match(plan.get("source_connector"), connectors) or (connectors[0] if len(connectors) == 1 else None)
        if not src:
            raise AgentError("which source should I use? Name one of: " + ", ".join(c["name"] for c in connectors))
        tgt = _match(plan.get("target_connector"), connectors)
        if not tgt:
            targets = [c for c in connectors if c.get("role") in ("target", "both") and c["id"] != src["id"]]
            tgt = targets[0] if targets else src
        await ctx.save_payload(
            connector_id=src["id"], connector_name=src["name"], target_connector_id=tgt["id"],
            tables=plan.get("tables") or [], pipeline_name=plan.get("pipeline_name") or f"{src['name']} warehouse",
            source_description=plan.get("source_description") or f"Data from {src['name']}",
            analytics_goals=plan.get("analytics_goals") or p.get("instruction"),
            scd_type=str(plan.get("scd_type") or "1"),
            staging_schema=plan.get("staging_schema") or "staging",
            warehouse_schema=plan.get("warehouse_schema") or "warehouse",
        )
        return await self._design(ctx)

    # --------------------------------------------------------- build: design
    async def _design(self, ctx):
        p = ctx.payload
        cid = p.get("connector_id")
        if not cid:
            raise AgentError("connector_id is required")
        await ctx.activity(f"Reading tables from {p.get('connector_name') or 'the source'}…")
        listing = await appclient.get(f"/connector/{cid}/tables", ctx.user)
        schemas = listing.get("schemas") or {}
        available = [t["name"] for t in (schemas.get("raw") or [])] or \
                    [t["name"] for group in schemas.values() for t in (group or []) if isinstance(t, dict)]
        tables = [t for t in (p.get("tables") or []) if t in available] or available
        if not tables:
            raise AgentError("the source connector has no tables — check its source schema")
        cols = (await appclient.post(f"/connector/{cid}/columns", ctx.user, {"table_names": tables})).get("tables", {})
        source_columns = {t: [c["name"] for c in (cols.get(t) or [])] for t in tables}
        raw_schema = "\n".join(f"{t}: {', '.join(c)}" for t, c in source_columns.items() if c)

        await ctx.activity(f"AI is designing the data model ({len(tables)} table(s))…")
        res = await appclient.post("/pipeline/run-phase-1", ctx.user, {
            "source_description": p["source_description"], "raw_schema": raw_schema,
            "business_requirements": p["analytics_goals"], "scd_type": p.get("scd_type", "1"),
            "connector_id": cid, "staging_schema": p.get("staging_schema", "staging"),
            "warehouse_schema": p.get("warehouse_schema", "warehouse"),
        })
        model = (res.get("data") or {}).get("data_model") or {}
        summary = _model_summary(model)
        await ctx.save_payload(tables=tables, source_columns=source_columns, raw_schema=raw_schema,
                               model_approval_id=res.get("approval_id"))
        return NeedApproval(
            title=f"Review data model: {p['pipeline_name']}",
            summary=(f"{len(summary['facts'])} fact(s): {', '.join(summary['facts'][:6])}. "
                     f"{len(summary['dimensions'])} dimension(s): {', '.join(summary['dimensions'][:10])}."
                     f"{' (from cache)' if res.get('cache_hit') else ''}"),
            details={"pipeline_name": p["pipeline_name"], "source": p.get("connector_name"), "tables": tables,
                     "goals": p["analytics_goals"], **summary, "data_model": model},
            next_stage="approve_model", reject_stage="reject_model", risk="medium")

    # ----------------------------------------------------------- build: SQL
    async def stage_approve_model(self, ctx):
        p = ctx.payload
        await ctx.activity("Model approved — AI is writing the SQL…")
        res = await appclient.post("/pipeline/approve-model", ctx.user,
                                   {"approval_id": p["model_approval_id"], "comments": "Approved in Mission Control"})
        scripts = ((res.get("data") or {}).get("sql_scripts") or {}).get("scripts") or []
        await ctx.save_payload(sql_approval_id=res.get("approval_id"))
        listing = [{"name": s.get("name") or s.get("table_name") or f"script {i + 1}",
                    "description": s.get("description", ""), "sql": s.get("sql", "")[:4000]}
                   for i, s in enumerate(scripts)]
        return NeedApproval(
            title=f"Review SQL: {p['pipeline_name']} ({len(scripts)} scripts)",
            summary="Scripts: " + ", ".join(s["name"] for s in listing[:12]),
            details={"pipeline_name": p["pipeline_name"], "scripts": listing},
            next_stage="approve_sql", reject_stage="reject_sql", risk="high")

    # --------------------------------------------------- build: save + run
    async def stage_approve_sql(self, ctx):
        p = ctx.payload
        await ctx.activity("SQL approved — running the safety check…")
        res = await appclient.post("/pipeline/approve-sql", ctx.user,
                                   {"approval_id": p["sql_approval_id"], "comments": "Approved in Mission Control"})
        if res.get("blocked"):
            violations = "; ".join(f"{v.get('name')}: {v.get('message')}" for v in res.get("violations") or [])
            raise AgentError(f"the SQL safety guard blocked these scripts — {violations or res.get('message')}. "
                             "Open the ETL Agent page if you want to review and override.")
        await ctx.activity("Saving the pipeline…")
        saved = await appclient.post("/pipeline/save", ctx.user, {
            "name": p["pipeline_name"], "artifacts": res.get("data") or {}, "schedule": "manual",
            "source_description": p["source_description"], "raw_schema": p.get("raw_schema", ""),
            "business_requirements": p["analytics_goals"], "connector_id": p["connector_id"],
            "source_tables": p.get("tables", []), "source_columns": p.get("source_columns", {}),
            "target_connector_id": p.get("target_connector_id", ""),
            "staging_schema": p.get("staging_schema", "staging"),
            "warehouse_schema": p.get("warehouse_schema", "warehouse"),
        })
        pipeline_id = (saved.get("pipeline") or {}).get("id")
        if not pipeline_id:
            raise AgentError("the pipeline was approved but saving it failed")
        await ctx.save_payload(pipeline_id=pipeline_id)
        outcome = await self._execute(ctx, pipeline_id, p["pipeline_name"])
        return Done(output={**outcome, "pipeline_id": pipeline_id, "pipeline_name": p["pipeline_name"]},
                    summary=f"Built and ran '{p['pipeline_name']}': {outcome.get('message') or outcome['status']}",
                    final=True)

    async def stage_reject_model(self, ctx):
        return await self._stop(ctx, ctx.payload.get("model_approval_id"), "model")

    async def stage_reject_sql(self, ctx):
        return await self._stop(ctx, ctx.payload.get("sql_approval_id"), "SQL")

    async def _stop(self, ctx, approval_id, what: str):
        note = (ctx.payload.get("_approval") or {}).get("note") or "rejected in Mission Control"
        if approval_id:
            try:
                await appclient.post("/pipeline/reject", ctx.user,
                                     {"approval_id": approval_id, "comments": note, "regenerate": False})
            except appclient.AppError:
                pass
        return Done(output={"status": "stopped", "rejected": what},
                    summary=f"Stopped '{ctx.payload.get('pipeline_name')}': the {what} was rejected", final=True)

    # ------------------------------------------------------- run existing
    def _ask_to_run(self, p: Dict[str, Any]) -> NeedApproval:
        if not p.get("pipeline_id"):
            raise AgentError("pipeline_id is required")
        return NeedApproval(
            title=f"Run pipeline {p.get('pipeline_name') or p['pipeline_id']}",
            summary=p.get("reason") or "Dev ETL wants to run this pipeline. It writes to the warehouse.",
            details={"pipeline_id": p["pipeline_id"], "pipeline_name": p.get("pipeline_name")},
            next_stage="execute", risk="high")

    async def stage_execute(self, ctx):
        p = ctx.payload
        outcome = await self._execute(ctx, p["pipeline_id"], p.get("pipeline_name") or p["pipeline_id"])
        return Done(output=outcome, summary=f"Pipeline {p.get('pipeline_name') or ''}: {outcome.get('message') or outcome['status']}",
                    final=True)

    async def _execute(self, ctx, pipeline_id: str, label: str) -> Dict[str, Any]:
        await ctx.activity(f"Running pipeline {label}…")
        run = await appclient.post(f"/pipeline/execute-async/{pipeline_id}", ctx.user)
        run_id = run.get("run_id")
        if not run_id:
            raise AgentError(f"execution didn't start: {run}")
        last_line = ""
        while True:
            await asyncio.sleep(POLL_S)
            status = await appclient.get(f"/pipeline/execute-async/{run_id}/status", ctx.user)
            try:
                import run_registry  # same process: read the live log for the activity bubble

                lines, _ = run_registry.get_logs_since(run_id, max(0, int(status.get("log_count") or 0) - 1))
                if lines and lines[-1] != last_line:
                    last_line = lines[-1]
                    await ctx.activity(f"{label}: {last_line.strip()[-160:]}")
            except Exception:
                pass
            if status.get("status") in ("success", "failed", "stopped"):
                break
        result = status.get("result") or {}
        outcome = {"status": status["status"], "run_id": run_id, "message": result.get("message"),
                   "error": status.get("error")}
        if status["status"] == "failed":
            diag = await self._diagnose_text(ctx, status.get("error") or json.dumps(result)[:4000], pipeline_id)
            outcome["diagnosis"] = diag
            raise AgentError(f"pipeline {label} failed: {status.get('error') or result.get('message')}. "
                             f"Likely cause: {diag.get('likely_cause', 'unknown')}")
        return outcome

    # ----------------------------------------------------------- diagnose
    async def _diagnose_text(self, ctx, log_text: str, pipeline_id) -> Dict[str, Any]:
        await ctx.activity("Diagnosing the failure…")
        diag = await ctx.llm(DIAGNOSE_SYSTEM, f"PIPELINE: {pipeline_id}\n\nLOG:\n{log_text[-8000:]}",
                             purpose="diagnose", expect_json=True)
        return diag if isinstance(diag, dict) else {"likely_cause": str(diag)}

    async def _diagnose(self, ctx, log_text: str, pipeline_id):
        if not log_text.strip():
            raise AgentError("paste the error or log to diagnose")
        diag = await self._diagnose_text(ctx, log_text, pipeline_id)
        return Done(output={"pipeline_id": pipeline_id, "diagnosis": diag},
                    summary=f"Diagnosis: {diag.get('likely_cause', '')[:250]}", final=True)

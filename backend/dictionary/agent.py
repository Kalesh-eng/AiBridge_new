"""Quinn's dictionary work, as engine tasks (visible in Mission Control):

  build_dictionary     profile + classify + link + value fixes         (no AI)
  describe_dictionary  descriptions for a few tables at a time, then synonyms, then one approval
  dictionary_apply / dictionary_reject   after the approval

Long builds are split into several describe tasks so none hits the agent time limit.
"""
from __future__ import annotations

import asyncio
import os
from typing import Any, Dict, List

from . import builder, describe, store

DESCRIBE_BATCH = int(os.getenv("DICT_DESCRIBE_BATCH", "6"))
MAX_AI_CALLS = int(os.getenv("DICT_MAX_AI_CALLS", "150"))
CARRY = ("connector_id", "schema", "workspace_id", "connector")


async def _ai(ctx, system: str, prompt: str, purpose: str) -> Any:
    """Dictionary steps make many small AI calls, so they have their own budget."""
    from agent_engine import llm

    used = int(ctx.payload.get("ai_calls", 0))
    if used >= MAX_AI_CALLS:
        return None
    ctx.payload["ai_calls"] = used + 1
    try:
        return llm.extract_json(await llm.complete(system, prompt, purpose=purpose, agent=ctx.agent.name))
    except Exception as exc:
        print(f"[Dictionary] AI step '{purpose}' skipped: {exc}")
        return None


async def build(ctx):
    from agent_engine.base import AgentError, Done, Handoff

    p = ctx.payload
    if not p.get("connector_id"):
        raise AgentError("connector_id is required to build a data dictionary")
    loop = asyncio.get_running_loop()

    def progress(msg: str) -> None:
        asyncio.run_coroutine_threadsafe(ctx.activity(msg), loop)

    try:
        report = await asyncio.to_thread(builder.build, p["connector_id"], p.get("schema"), p.get("tables") or None,
                                         progress)
    except Exception as exc:
        raise AgentError(f"couldn't read the source: {exc}")
    tables = [t["table"] for t in report["tables"] if not t.get("error")]
    summary = (f"Profiled {len(report['tables'])} table(s) in {report['connector']} / {report['schema']}: "
               f"{len(report['relationships'])} link(s), {len(report['value_maps'])} value fix(es) to review")
    nxt = {"connector_id": report["connector_id"], "schema": report["schema"], "workspace_id": report["workspace_id"],
           "connector": report["connector"], "pending_tables": tables, "ai_candidates": report["ai_candidates"],
           "describe": p.get("describe", True)}
    return Done(output={k: report[k] for k in ("connector", "schema", "tables", "relationships")},
                summary=summary,
                handoffs=[Handoff("quinn", "describe_dictionary", nxt, f"Describe {len(tables)} table(s)")])


async def describe_step(ctx):
    from agent_engine.base import Done, Handoff, NeedApproval

    p = ctx.payload
    pending: List[str] = list(p.get("pending_tables") or [])
    batch, rest = pending[:DESCRIBE_BATCH], pending[DESCRIBE_BATCH:]
    described = 0
    if p.get("describe", True):
        for name in batch:
            tables = await asyncio.to_thread(store.dictionary, p["connector_id"], p["schema"], name)
            if not tables:
                continue
            t = tables[0]
            await ctx.activity(f"Describing {name}…")
            ctx_text = await asyncio.to_thread(describe.knowledge_for, p.get("workspace_id"), t)
            for part in describe.column_batches(t):
                reply = await _ai(ctx, describe.DESCRIBE_SYSTEM,
                                  describe.describe_prompt(part, ctx_text["knowledge"], ctx_text["kpis"]),
                                  "describe_table")
                desc = describe.parse_description(reply, part)
                if desc:
                    await asyncio.to_thread(store.save_descriptions, t["id"], desc)
                    described += 1
    if rest:
        return Done(output={"described": batch}, summary=f"Described {len(batch)} table(s); {len(rest)} to go",
                    handoffs=[Handoff("quinn", "describe_dictionary",
                                      {**{k: p.get(k) for k in CARRY}, "pending_tables": rest,
                                       "ai_candidates": p.get("ai_candidates") or [], "describe": p.get("describe", True),
                                       "ai_calls": p.get("ai_calls", 0)},
                                      f"Describe {len(rest)} more table(s)")])

    for cand in p.get("ai_candidates") or []:
        await ctx.activity(f"Checking values of {cand['table']}.{cand['column']}…")
        reply = await _ai(ctx, describe.SYNONYM_SYSTEM, describe.synonym_prompt(cand), "category_synonyms")
        groups = describe.parse_groups(reply)
        if groups:
            await asyncio.to_thread(builder.add_ai_groups, p["connector_id"], p["schema"], p.get("workspace_id"),
                                    cand, groups)

    maps = await asyncio.to_thread(store.value_maps, p["connector_id"], p["schema"], "proposed")
    source = f"{p.get('connector') or p['connector_id']} / {p['schema']}"
    if not maps:
        return Done(output={"described": batch, "value_fixes": 0},
                    summary=f"Data dictionary ready for {source}: no value fixes needed", final=True)
    await ctx.save_payload(map_ids=[m["id"] for m in maps])
    rows = sum(int(m.get("rows_affected") or 0) for m in maps)
    preview = ", ".join(f"{m['column_name']}: '{m['raw_value']}'→'{m['canonical_value']}'" for m in maps[:6])
    return NeedApproval(
        title=f"Standardise {len(maps)} value(s) in {source}",
        summary=f"{rows:,} row(s) affected. {preview}{' …' if len(maps) > 6 else ''}",
        details={"value_maps": [{k: m.get(k) for k in ("id", "table_name", "column_name", "raw_value",
                                                        "canonical_value", "method", "confidence", "rows_affected")}
                                for m in maps], "connector": p.get("connector"), "schema": p["schema"]},
        next_stage="dictionary_apply", reject_stage="dictionary_reject", risk="low")


async def _decide(ctx, status: str):
    from agent_engine.base import Done

    by = (ctx.payload.get("_approval") or {}).get("by") or "reviewer"
    ids = ctx.payload.get("map_ids") or []
    still = await asyncio.to_thread(store.value_maps, None, None, "proposed", ids) if ids else []
    n =await asyncio.to_thread(store.set_map_status, [m["id"] for m in still], status, by)
    verb = "approved: they're applied on the next pipeline run" if status == "approved" else "rejected"
    return Done(output={status: n}, summary=f"{n} value fix(es) {verb}", final=True)


async def apply(ctx):
    return await _decide(ctx, "approved")


async def reject(ctx):
    return await _decide(ctx, "rejected")

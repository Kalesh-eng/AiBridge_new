"""Client specialist agents, generated from each client's business knowledge.

Marcus proposes them (domain, persona, KPIs they own, questions they answer); you approve
in Mission Control; each becomes a real agent with a row in ai_agents.

A specialist answers in the client's own terms:
  * policy / definition / process questions  -> from the client's documents, with sources
  * data questions -> rewrites the question with the client's KPI formulas and vocabulary,
    then briefs the Data Team (Sarah -> Quinn -> Marcus -> Maya) on the client's data
Everything it sends to the AI goes through the privacy guard like every other call.
"""
from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any, Dict, List

from agent_engine.base import AgentError, BaseAgent, Done, Handoff, NeedApproval

from . import ingest, store as kb

PROPOSE_SYSTEM = """You design AI specialist agents for a client of AIBridge, a data platform.
Read the client's business knowledge, KPIs and data, then propose 2 to 4 specialists who
would each own a clear part of the business. Base everything on the material; never invent KPIs
or tables that aren't there. Reply with JSON only:
{"domain": "<the client's industry in 2-4 words>",
 "agents": [{"name": "<a human first name>", "role": "<job title, e.g. Claims Analyst>", "emoji": "<one emoji>",
   "persona": "<2 sentences: how they think and talk>",
   "responsibilities": ["..."], "kpis": ["<KPI names from the list they own>"],
   "sample_questions": ["<3 questions a manager would ask them>"], "tables": ["<tables they use>"]}]}"""

ROUTE_SYSTEM = """You are {name}, {role} for this client. {persona}
Use ONLY the client's material below. Decide how to answer the question. Reply with JSON only:
{{"mode": "knowledge" | "data",
  "answer": "<knowledge mode: the answer in the client's terms, citing sources like [1] [2]; else null>",
  "data_question": "<data mode: the question rewritten for the data team, spelling out the client's KPI formulas and terms>",
  "definitions_used": ["<KPI or term names you applied>"]}}
Choose "data" when answering needs numbers from their database; "knowledge" for policies, definitions,
processes or anything the documents answer. If neither can answer, use "knowledge" and say what's missing."""


def _excerpt(passages: List[Dict[str, Any]], limit: int = 3500) -> str:
    out, used = [], 0
    for i, p in enumerate(passages, 1):
        block = f"[{i}] {p['title']}:\n{p['text']}"
        if used + len(block) > limit:
            break
        out.append(block)
        used += len(block)
    return "\n\n".join(out)


# ------------------------------------------------------------ proposals
async def propose(ctx) -> NeedApproval:
    """Marcus: read the knowledge base and propose specialists (needs your approval)."""
    p = ctx.payload
    ws = p.get("workspace_id")
    if not ws:
        raise AgentError("no workspace for this request")
    await ctx.activity("Reading the client's documents, KPIs and data…")
    digest = await asyncio.to_thread(kb.overview, ws)
    kpis = await asyncio.to_thread(kb.list_kpis, ws)
    schema = ""
    if p.get("connector_id"):
        try:
            _title, schema = await asyncio.to_thread(ingest.schema_text, p["connector_id"])
        except Exception as exc:
            schema = f"(schema unavailable: {exc})"
    if not digest and not kpis and not schema:
        raise AgentError("add some business knowledge first: documents, a website, KPIs or a connector")
    await ctx.activity("Designing specialist agents…")
    plan = await ctx.llm(
        PROPOSE_SYSTEM,
        f"BUSINESS KNOWLEDGE:\n{digest[:9000]}\n\nKPIs:\n{kb.kpi_text(kpis) or '(none defined)'}"
        f"\n\nDATA:\n{schema[:5000] or '(no connector given)'}",
        purpose="propose_agents", expect_json=True)
    agents = (plan or {}).get("agents") if isinstance(plan, dict) else None
    if not agents:
        raise AgentError("couldn't propose agents from this material")
    agents = [a for a in agents if isinstance(a, dict) and a.get("name") and a.get("role")][:4]
    proposal_id = str(uuid.uuid4())
    saved = await asyncio.to_thread(kb.save_proposals, ws, proposal_id, str(plan.get("domain") or ""), agents,
                                    p.get("connector_id"))
    await ctx.save_payload(proposal_id=proposal_id)
    return NeedApproval(
        title=f"Add {len(saved)} specialist agent(s) for {plan.get('domain') or 'this client'}",
        summary="; ".join(f"{a['emoji']} {a['name']} — {a['role']}" for a in saved),
        details={"domain": plan.get("domain"), "agents": [
            {k: a.get(k) for k in ("name", "role", "emoji", "persona", "responsibilities", "kpis",
                                   "sample_questions", "tables")} for a in saved]},
        next_stage="activate_agents", reject_stage="reject_agents", risk="low")


async def activate(ctx) -> Done:
    rows = await asyncio.to_thread(kb.activate, ctx.payload["proposal_id"])
    for row in rows:
        await ctx.rt.add_client_agent(row)
    return Done(output={"activated": [r["name"] for r in rows]},
                summary="New specialists ready: " + ", ".join(f"{r['emoji']} {r['name']} ({r['role']})" for r in rows),
                final=True)


async def reject(ctx) -> Done:
    n = await asyncio.to_thread(kb.set_status, ctx.payload["proposal_id"], None, "rejected")
    return Done(output={"rejected": n}, summary="Specialist proposal rejected", final=True)


# ---------------------------------------------------------- the specialist
class ClientAgent(BaseAgent):
    team = "client"
    timeout_s = 300

    def __init__(self, runtime, row: Dict[str, Any]):
        super().__init__(runtime)
        self.row = row
        self.id = "ca_" + row["id"].replace("-", "")[:10]
        self.name = row["name"]
        self.skills = row.get("role") or "Client specialist"

    async def stage_start(self, ctx):
        p = ctx.payload
        row = self.row
        question = (p.get("instruction") or p.get("question") or "").strip()
        if not question:
            raise AgentError("ask me something")
        ws = row["workspace_id"]
        await ctx.activity("Looking through the client's knowledge…")
        passages = await asyncio.to_thread(kb.search, ws, question, 6)
        kpis = await asyncio.to_thread(kb.list_kpis, ws)
        mine = set(row.get("kpis") or [])
        kpis_sorted = sorted(kpis, key=lambda k: k["name"] not in mine)
        decision = await ctx.llm(
            ROUTE_SYSTEM.format(name=row["name"], role=row.get("role") or "specialist", persona=row.get("persona") or ""),
            f"CLIENT KPIs:\n{kb.kpi_text(kpis_sorted) or '(none)'}\n\nCLIENT DOCUMENTS:\n{_excerpt(passages) or '(none match)'}"
            f"\n\nQUESTION: {question}", purpose="specialist_route", expect_json=True)
        if not isinstance(decision, dict):
            raise AgentError("couldn't work out how to answer that")
        sources = [{"n": i, "title": s["title"], "uri": s.get("uri")} for i, s in enumerate(passages, 1)]

        if decision.get("mode") == "data":
            connector_id = p.get("connector_id") or row.get("connector_id")
            if not connector_id:
                raise AgentError("this needs data, but no connector is linked to me — pick a schema and ask again")
            context = (f"Client: {row.get('domain') or ''}. Answer as {row['name']} ({row.get('role')}).\n"
                       f"KPI definitions (use these exact formulas):\n{kb.kpi_text(kpis_sorted) or '(none)'}")
            rewritten = decision.get("data_question") or question
            return Done(
                output={"routed_to": "data_team", "data_question": rewritten,
                        "definitions_used": decision.get("definitions_used") or []},
                summary=f"Briefing the Data Team: {rewritten[:200]}",
                handoffs=[Handoff("sarah", "answer_question", {
                    "question": rewritten, "connector_id": connector_id, "language": p.get("language"),
                    "business_context": context, "persona": {"name": row["name"], "role": row.get("role")},
                    "original_question": question}, f"Q for {row['name']}: {rewritten[:100]}")])

        answer = decision.get("answer") or "I couldn't find that in the client's material."
        return Done(output={"answer": answer, "sources": sources,
                            "definitions_used": decision.get("definitions_used") or [], "agent": row["name"]},
                    summary=answer[:250], final=True)

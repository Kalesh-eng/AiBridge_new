"""The department assistant: one flow for web and chat bots.

  ask(workspace, user, question)
    1. no department chosen yet        -> {"type": "need_department", "options": [...]}
    2. read the question in the department's meaning and check its scope (one AI call)
    3. outside the scope               -> {"type": "refused", "text": "Sorry, I'm not trained on that. The
                                            Fixed Deposits team's assistant can help."}
    4. documents question              -> answered from the department's documents only, with sources
    5. data question                   -> Sarah -> Quinn -> Marcus -> Maya with the department's glossary,
                                          its tables only and its row filters built into the SQL
"""
from __future__ import annotations

import asyncio
import time
import os
import re
from typing import Any, Dict, List, Optional

from . import profile as prof
from . import store

CHECK_SYSTEM = """You are the gatekeeper of the assistant for one department of a business.
Decide whether the QUESTION belongs to THIS department, and read it with THIS department's meanings.
Reply with JSON only:
{"in_scope": true | false,
 "kind": "data" | "knowledge",
 "question": "<the question rewritten so every term carries this department's meaning from its GLOSSARY>",
 "terms_used": ["<glossary terms you applied>"],
 "belongs_to": "<exact name of the OTHER department that handles it, from OTHER DEPARTMENTS, or null>",
 "reason": "<one short sentence>"}
Rules:
- in_scope is true when the question is about this department's work, its products or services, its data (DATA)
  or its documents, EVEN IF the data or documents don't contain the thing asked about (e.g. a product it doesn't
  offer): then it stays in_scope and the answer will say so. Set in_scope false only when ANOTHER department owns
  the question (name it in belongs_to) or it isn't about this business at all.
- A term that means different things in different departments ALWAYS takes THIS department's meaning.
- If the question is mainly about something another department owns, in_scope is false and belongs_to names it.
- "kind" is "data" when answering needs numbers from DATA, "knowledge" for policies, rules, limits, fees, charges,
  deadlines, eligibility, processes or definitions (answered from this department's DOCUMENTS).
- A policy or rule question belongs to the department whose DOCUMENTS cover it.
- Greetings or questions about the assistant itself are in_scope with kind "knowledge".
- RECENT CONVERSATION (if given) is this person's last few questions in this same department. Use it ONLY to
  understand a follow-up ("and for car loans?", "what about last year?") and write "question" as a complete,
  standalone question. Judge in_scope on that complete question."""

WHOLE_SYSTEM = """You prepare a question for the assistant that sees the WHOLE business (every department).
Reply with JSON only:
{"kind": "data" | "knowledge",
 "question": "<the question rewritten with the right meaning; if a term means different things in different
              departments and the question doesn't say which, compare them side by side>",
 "terms_used": ["..."]}
RECENT CONVERSATION (if given) is the person's last few questions: use it only to turn a follow-up into a complete,
standalone question."""

KNOWLEDGE_SYSTEM = """You are the {dept} assistant. Answer ONLY from the documents below, in this department's
terms ({glossary_hint}). Cite sources like [1]. If the documents don't answer it, say so in one sentence."""


def _user_keys(user: Any) -> List[str]:
    uid = str(getattr(user, "id", "") or (user.get("id") if isinstance(user, dict) else "") or "")
    email = str(getattr(user, "email", "") or (user.get("email") if isinstance(user, dict) else "") or "")
    return [k for k in (email.lower(), f"user:{uid}" if uid else "") if k]


def user_key(user: Any, channel: Optional[str] = None, chat_id: Optional[str] = None) -> str:
    if channel and chat_id:
        return f"{channel}:{chat_id}"
    keys = _user_keys(user)
    return keys[0] if keys else "anonymous"


def role_of(user: Any) -> str:
    if isinstance(user, dict) and user.get("role"):
        return str(user["role"])
    try:
        from privacy import role_of as _role
        return _role(user)
    except Exception:
        return "analyst"


def options_for(workspace_id: str, user: Any, role: str, extra_keys: Optional[List[str]] = None) -> Dict[str, Any]:
    """Departments this user may pick: their own if any are assigned, else every active one."""
    depts = store.list_departments(workspace_id, include_drafts=False)
    mine = set(store.departments_of(workspace_id, _user_keys(user) + list(extra_keys or [])))
    shown = [d for d in depts if d["id"] in mine] if mine else depts
    whole = role in store.whole_business_roles(workspace_id)
    return {"departments": [{"id": d["id"], "name": d["name"], "description": d.get("description") or ""}
                            for d in shown],
            "whole_business": whole, "assigned": bool(mine)}


def choose(workspace_id: str, key: str, user: Any, role: str, choice: str,
           extra_keys: Optional[List[str]] = None) -> Dict[str, Any]:
    """choice: a department id or name, a number from the list, or 'whole business'."""
    opts = options_for(workspace_id, user, role, extra_keys)
    c = (choice or "").strip()
    if c.lower() in ("whole business", "whole", "all", "everything", "whole bank", "whole company"):
        if not opts["whole_business"]:
            raise PermissionError("Your role can't use the whole-business assistant. Pick your department.")
        store.set_current(key, workspace_id, None, True)
        return {"department": None, "whole_business": True}
    listed = opts["departments"]
    pick = None
    if c.isdigit() and 1 <= int(c) <= len(listed) + (1 if opts["whole_business"] else 0):
        n = int(c)
        if n == len(listed) + 1:
            return choose(workspace_id, key, user, role, "whole business", extra_keys)
        pick = listed[n - 1]
    else:
        pick = next((d for d in listed if d["id"] == c or d["name"].lower() == c.lower()), None) or \
            next((d for d in listed if c.lower() and c.lower() in d["name"].lower()), None)
    if not pick:
        raise KeyError(f"'{choice}' isn't one of your departments")
    store.set_current(key, workspace_id, pick["id"], False)
    return {"department": pick, "whole_business": False}


def options_text(opts: Dict[str, Any]) -> str:
    lines = [f"{i}. {d['name']}" for i, d in enumerate(opts["departments"], 1)]
    if opts["whole_business"]:
        lines.append(f"{len(opts['departments']) + 1}. Whole business")
    return "Which department do you belong to? Reply with the number or the name:\n" + "\n".join(lines)


async def _llm_json(system: str, prompt: str, purpose: str) -> Any:
    from agent_engine import llm
    try:
        return llm.extract_json(await llm.complete(system, prompt, purpose=purpose, agent="Department assistant"))
    except Exception as exc:
        print(f"[Departments] {purpose} failed: {exc}")
        return None


def _scope_text(p: Dict[str, Any]) -> str:
    return "\n".join(f"- {s['schema_name']}.{s['table_name']}" + (f" (only rows where {s['row_filter']})"
                                                                  if s.get("row_filter") else "")
                     for s in p["scope"]) or "(no data connected)"


async def check(p: Dict[str, Any], others: List[Dict[str, Any]], question: str,
                history: str = "") -> Dict[str, Any]:
    recent = f"RECENT CONVERSATION (oldest first):\n{history}\n\n" if history else ""
    if p.get("departments") is not None:  # whole business
        reply = await _llm_json(WHOLE_SYSTEM, f"GLOSSARIES BY DEPARTMENT:\n{prof.glossary_text(p) or '(none)'}"
                                              f"\n\n{recent}QUESTION: {question}", "dept_check")
        reply = reply if isinstance(reply, dict) else {}
        return {"in_scope": True, "kind": reply.get("kind") or "data",
                "question": reply.get("question") or question, "terms_used": reply.get("terms_used") or []}
    prompt = (f"THIS DEPARTMENT: {' > '.join(p['path'])}\n{p['description']}\n\n"
              f"GLOSSARY (this department's meanings):\n{prof.glossary_text(p) or '(none)'}\n\n"
              f"DATA:\n{_scope_text(p)}\n\n"
              f"DOCUMENTS:\n" + ("\n".join(f"- {t}" for t in p.get("document_titles") or []) or "(none)") + "\n\n"
              f"OTHER DEPARTMENTS:\n" + ("\n".join("- " + prof.summary_line(o) for o in others) or "(none)") +
              f"\n\n{recent}QUESTION: {question}")
    reply = await _llm_json(CHECK_SYSTEM, prompt, "dept_check")
    if not isinstance(reply, dict):  # can't check: answer within the department's limits anyway
        return {"in_scope": True, "kind": "data", "question": question, "terms_used": [], "unchecked": True}
    names = {o["name"].lower(): o["name"] for o in others}
    belongs = reply.get("belongs_to")
    reply["belongs_to"] = names.get(str(belongs).lower()) if belongs else None
    reply["in_scope"] = bool(reply.get("in_scope"))
    reply["question"] = reply.get("question") or question
    if not reply["in_scope"] and not reply["belongs_to"]:
        # refused without naming another team, yet the question is about this department's own subject
        # ("bike loans" in Loans): keep it, and let the answer say what the department does or doesn't offer
        last = _last_question(history)
        short = len(re.findall(r"\w+", question)) <= 4
        if _about_department(p, question, reply["question"]):
            reply.update(in_scope=True, kind=reply.get("kind") or "knowledge", kept="names this department")
        elif short and last and _about_department(p, last):
            # a very short follow-up ("bike", "and home?") right after a question about this department
            reply.update(in_scope=True, kind=reply.get("kind") or "data", kept="short follow-up",
                         question=f"{question} (follow-up to: {last})")
    return reply


def _last_question(history: str) -> str:
    """The last question in the RECENT CONVERSATION text ("Q: ..." lines), if any."""
    qs = [line[3:].strip() for line in (history or "").splitlines() if line.startswith("Q: ")]
    return qs[-1] if qs else ""


def _about_department(p: Dict[str, Any], *texts: str) -> bool:
    """Does the question name this department's subject? 'Loans' -> loan, 'Credit Cards' -> credit card."""
    words = [w for w in re.findall(r"[a-z]+", p.get("name", "").lower()) if len(w) > 2]
    if not words:
        return False
    stem = " ".join(words[:-1] + [words[-1][:-1] if words[-1].endswith("s") else words[-1]])
    pattern = r"\b" + r"\s+".join(map(re.escape, stem.split())) + r"(s|es)?\b"
    last = words[-1][:-1] if words[-1].endswith("s") else words[-1]
    text = " ".join(t or "" for t in texts).lower()
    return bool(re.search(pattern, text) or (len(words) > 1 and re.search(rf"\b{re.escape(last)}s?\b", text)))


def refusal(p: Dict[str, Any], belongs_to: Optional[str]) -> str:
    text = "Sorry, I'm not trained on that."
    if belongs_to:
        return f"{text} The {belongs_to} team's assistant can help with it."
    return f"{text} I only answer questions about {p['name']}."


async def ask(workspace_id: str, user: Any, question: str, *, key: Optional[str] = None,
              role: Optional[str] = None, extra_keys: Optional[List[str]] = None,
              timeout_s: float = float(os.getenv("DEPT_ANSWER_TIMEOUT", "240")),
              conversation_id: Optional[str] = None, edit_of: Optional[int] = None,
              route_to: Optional[str] = None) -> Dict[str, Any]:
    """Answer as the person's current department, with follow-up context, and save the exchange (masked).
    conversation_id continues that chat (only the same person's, in the same department); "new" starts afresh.
    edit_of replaces one of the person's earlier questions: it and the turns after it stop counting as context.
    route_to answers this one question as another department the person may use (their own stays as it is)."""
    from . import history
    import uuid
    key = key or user_key(user)
    t0 = time.time()
    trace_id = str(uuid.uuid4())
    try:
        from observability import trace as _trace
        _tok = _trace.bind(trace_id=trace_id, workspace_id=workspace_id)
    except Exception:
        _trace, _tok = None, None
    try:
        return await _ask_traced(workspace_id, user, question, key, role, extra_keys, timeout_s, conversation_id,
                                 edit_of, t0, trace_id, route_to)
    finally:
        if _trace is not None and _tok is not None:
            _trace.reset(_tok)


async def _ask_traced(workspace_id, user, question, key, role, extra_keys, timeout_s, conversation_id, edit_of,
                      t0, trace_id, route_to=None) -> Dict[str, Any]:
    from . import history
    state = await asyncio.to_thread(store.current, key, workspace_id)
    dept = None if state.get("whole_business") else state.get("department_id")
    if route_to:  # one question for another department: only one this person may use; no context carried over
        opts = await asyncio.to_thread(options_for, workspace_id, user, role or role_of(user), extra_keys)
        if route_to not in {d["id"] for d in opts["departments"]}:
            raise PermissionError("You don't have access to that department's assistant.")
        conversation_id = conversation_id if conversation_id and conversation_id != "new" else None
    if edit_of:
        conversation_id = await asyncio.to_thread(history.supersede, edit_of, key, workspace_id)  # PermissionError
    try:
        if conversation_id == "new" or route_to:
            turns = []
        elif conversation_id:
            turns = await asyncio.to_thread(history.conversation_turns, conversation_id, key, workspace_id, dept)
        else:
            turns = await asyncio.to_thread(history.recent_turns, key, workspace_id, dept)
    except Exception:
        turns = []
    reply = await _ask(workspace_id, user, question, key=key, role=role, extra_keys=extra_keys, timeout_s=timeout_s,
                       history_text=history.turns_text(turns), route_to=route_to)
    if route_to and reply.get("type") != "need_department":
        current = await asyncio.to_thread(store.get_department, dept) if dept else None
        reply.update(routed_from=(current or {}).get("name") or "Whole business", routed=reply.get("routed") or "asked",
                     answered_by_id=route_to)
    if turns:
        reply["follow_up_of"] = len(turns)
    reply["trace_id"] = trace_id
    saved = await asyncio.to_thread(history.record, workspace_id, key, user, (question or "").strip(),
                                    reply, reply.get("answered_by_id") or dept, time.time() - t0, conversation_id,
                                    edit_of)
    reply["history_id"], reply["conversation_id"] = (saved or (None, None))
    return reply


async def _ask(workspace_id: str, user: Any, question: str, *, key: str, role: Optional[str],
               extra_keys: Optional[List[str]], timeout_s: float, history_text: str = "",
               route_to: Optional[str] = None) -> Dict[str, Any]:
    role = role or role_of(user)
    question = (question or "").strip()
    state = await asyncio.to_thread(store.current, key, workspace_id)
    if route_to:  # answer as that department (access already checked by the caller)
        state = {"department_id": route_to, "whole_business": False}
    if not state["department_id"] and not state["whole_business"]:
        opts = await asyncio.to_thread(options_for, workspace_id, user, role, extra_keys)
        return {"type": "need_department", "options": opts, "text": options_text(opts)}
    if state["whole_business"]:
        if role not in await asyncio.to_thread(store.whole_business_roles, workspace_id):
            await asyncio.to_thread(store.set_current, key, workspace_id, None, False)
            opts = await asyncio.to_thread(options_for, workspace_id, user, role, extra_keys)
            return {"type": "need_department", "options": opts, "text": options_text(opts)}
        p = await asyncio.to_thread(prof.whole_business, workspace_id)
        others: List[Dict[str, Any]] = []
    else:
        try:
            p = await asyncio.to_thread(prof.profile, state["department_id"])
        except KeyError:  # the department was deleted (or a sample reloaded): forget it and ask again
            await asyncio.to_thread(store.set_current, key, workspace_id, None, False)
            opts = await asyncio.to_thread(options_for, workspace_id, user, role, extra_keys)
            return {"type": "need_department", "options": opts,
                    "text": "That department no longer exists. " + options_text(opts)}
        depts = await asyncio.to_thread(store.list_departments, workspace_id, False)
        others = [await asyncio.to_thread(prof.profile, d["id"]) for d in depts if d["id"] != p["id"]]

    verdict = await check(p, others, question, history_text)
    base = {"department": p["name"], "question": question, "terms_used": verdict.get("terms_used") or [],
            "rewritten": verdict.get("question") if verdict.get("question") != question else None}
    if not verdict.get("in_scope"):
        text = refusal(p, verdict.get("belongs_to"))
        route = None
        target = next((o for o in others if o["name"] == verdict.get("belongs_to")), None)
        if target and not route_to:  # never route twice
            mode = await asyncio.to_thread(store.routing_mode, workspace_id)
            if mode != "off":
                opts = await asyncio.to_thread(options_for, workspace_id, user, role, extra_keys)
                allowed = target["id"] in {d["id"] for d in opts["departments"]}
                if allowed and mode == "auto":
                    routed = await _ask(workspace_id, user, question, key=key, role=role, extra_keys=extra_keys,
                                        timeout_s=timeout_s, route_to=target["id"])
                    if routed.get("type") != "refused":
                        routed.update(routed_from=p["name"], routed="auto", answered_by_id=target["id"])
                        return routed
                route = {"department_id": target["id"], "department": target["name"], "allowed": allowed}
                if not allowed:
                    text += f" (You don't have access to the {target['name']} assistant; ask your admin.)"
        return {**base, "type": "refused", "text": text, "belongs_to": verdict.get("belongs_to"), "route": route}
    rewritten = verdict.get("question") or question

    if verdict.get("kind") == "knowledge" or not p["scope"]:
        answer = await knowledge_answer(p, rewritten)
        if not answer and verdict.get("kind") == "knowledge" and not p["documents"]:
            return {**base, "type": "answer", "no_documents": True,
                    "text": f"I don't have any {p['name']} policy documents yet, so I can't answer policy questions. "
                            f"Ask your admin to upload them and add them to {p['name']}."}
        if answer or not p["scope"]:
            return {**base, "type": "answer", **(answer or {"text": "I don't have documents or data that answer "
                                                                     "this yet. Ask your admin to add them."})}

    answer = await data_answer(workspace_id, p, rewritten, question, key, role, timeout_s)
    if answer.get("type") == "error" and p.get("documents") and verdict.get("kind") != "knowledge":
        from_docs = await knowledge_answer(p, rewritten)  # read as data, but the documents may answer it
        if from_docs:  # keep the data team's workflow so the trace still shows what it tried
            return {**base, "type": "answer", **from_docs, "workflow_id": answer.get("workflow_id")}
    return {**base, **answer}


async def knowledge_answer(p: Dict[str, Any], question: str) -> Optional[Dict[str, Any]]:
    try:
        from knowledge import store as kb
        passages = await asyncio.to_thread(kb.search, p["workspace_id"], question, 6, p["documents"])
    except Exception:
        passages = []
    if not passages:
        return None
    excerpt = "\n\n".join(f"[{i}] {x['title']}:\n{x['text'][:1200]}" for i, x in enumerate(passages, 1))
    hint = "; ".join(f"{t['term']} = {t['meaning']}" for t in p["terms"][:8]) or "no special terms"
    reply = await _llm_json(KNOWLEDGE_SYSTEM.format(dept=p["name"], glossary_hint=hint) +
                            '\nReply with JSON only: {"answer": "..."}',
                            f"DOCUMENTS:\n{excerpt}\n\nQUESTION: {question}", "dept_knowledge")
    text = reply.get("answer") if isinstance(reply, dict) else None
    if not text:
        return None
    return {"text": str(text), "sources": [{"n": i, "title": x["title"], "uri": x.get("uri")}
                                           for i, x in enumerate(passages, 1)]}


async def data_answer(workspace_id: str, p: Dict[str, Any], question: str, original: str, key: str, role: str,
                      timeout_s: float) -> Dict[str, Any]:
    from agent_engine import runtime
    from agent_engine.store import store as es

    if not (runtime.running and "sarah" in runtime.agents):
        return {"type": "error", "text": "The data team isn't running right now; try again shortly."}
    connectors = prof.connectors_of(p)
    if not connectors:
        return {"type": "answer", "text": "No data is connected to this department yet."}
    cid = connectors[0]
    scope = prof.scope_for(p, cid)
    context = f"Department: {' > '.join(p['path'])}. Use this department's meanings:\n{prof.glossary_text(p)}"
    payload = {"question": question, "original_question": original, "connector_id": cid,
               "schema": ",".join(sorted({s["schema_name"] for s in scope})),
               "department": p["name"], "department_scope": scope, "business_context": context[:3000]}
    task = await runtime.submit("sarah", "answer_question", payload, f"{p['name']}: {original[:200]}",
                                created_by={"id": key, "email": key})
    wf = task["workflow_id"]
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    while loop.time() < deadline:
        await asyncio.sleep(1.5)
        steps = await asyncio.to_thread(es.list_tasks, wf, None, None, 100)
        final = next((t["result"] for t in steps if t["status"] == "done" and (t.get("result") or {}).get("final")),
                     None)
        if final:
            rows, cols = final.get("rows") or [], final.get("columns") or []
            try:
                from privacy import mask_rows
                rows = mask_rows(cols, rows, audience="user", role=role)
            except Exception:
                rows = []
            text = final.get("answer") or final.get("headline") or ""
            if role != "admin":
                try:
                    from privacy import redact_line
                    text = redact_line(text)
                except Exception:
                    pass
            return {"type": "answer", "text": text,
                    "columns": cols, "rows": rows, "row_count": final.get("row_count"), "sql": final.get("sql"),
                    "workflow_id": wf}
        open_ = [t for t in steps if t["status"] in ("queued", "running", "waiting_approval")]
        failed = [t for t in steps if t["status"] == "failed"]
        if failed and not open_:
            return {"type": "error", "workflow_id": wf,
                    "text": f"I couldn't answer that from {p['name']}'s data: {failed[0].get('error') or 'unknown'}"}
    return {"type": "error", "workflow_id": wf,
            "text": "That's taking longer than expected; the answer will appear in Mission Control."}

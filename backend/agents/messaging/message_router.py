
def _build_summary(rows, columns, query):
    if len(rows) == 1 and len(rows[0]) == 1:
        val = list(rows[0].values())[0]
        col = (columns[0] if columns else "result").replace("_", " ").title()
        if isinstance(val, (int, float)):
            return f"📊 *{col}*: *{val:,}*"
        return f"📊 *{col}*: {val}"
    return f"📊 Found *{len(rows)}* result(s)"


def _build_summary(rows, columns, query):
    if len(rows) == 1 and len(rows[0]) == 1:
        val = list(rows[0].values())[0]
        col = (columns[0] if columns else "result").replace("_", " ").title()
        if isinstance(val, (int, float)):
            return f"📊 *{col}*: *{val:,}*"
        return f"📊 *{col}*: {val}"
    return f"📊 Found *{len(rows)}* result(s)"


"""
AIBridge Message Router
Receives messages from any channel, processes NL query in any language,
returns report back to the same channel.

Flow:
  Incoming message (any language, text or voice)
    → check the sender is allowed (MESSAGING_ALLOWED_USERS)
    → check for commands (/setpipeline, /pipelines, /current, /help)
    → translate to English
    → what kind of message (assistant.classify):
        greeting / thanks / help  → direct reply
        platform                  → AIBridge run history (jobs, failures, approvals, agents)
        data                      → agent engine: Sarah → Quinn → Maya (checked SQL, masking, dictionary)
                                    falls back to /nl/to-sql + /sql/run if the engine isn't running
    → translate the reply back to the user's language
    → send via same channel

Commands:
  /pipelines          — list all available pipelines
  /setpipeline <id>   — set active pipeline for this user
  /setpipeline <name> — set by name (fuzzy match)
  /current            — show current active pipeline
  /help               — show available commands
"""
import os
import httpx
from typing import Optional
from . import assistant, prefs
from .base_agent import IncomingMessage
from .telegram_agent import TelegramAgent
from .whatsapp_agent import WhatsAppAgent


class MessageRouter:

    def __init__(self):
        self.agents = {}

        if os.getenv("TELEGRAM_BOT_TOKEN"):
            self.agents["telegram"] = TelegramAgent()

        if os.getenv("WHATSAPP_TOKEN"):
            self.agents["whatsapp"] = WhatsAppAgent()

        self.aibridge_api = os.getenv("AIBRIDGE_API_URL", "http://localhost:8888")

        self._service_token: Optional[str] = os.getenv("AIBRIDGE_SERVICE_TOKEN")
        self._service_email = os.getenv("AIBRIDGE_SERVICE_EMAIL", "")
        self._service_password = os.getenv("AIBRIDGE_SERVICE_PASSWORD", "")

        # Per-user pipeline selection: {user_id: pipeline_id} (explicit choices only)
        self._user_pipelines: dict = {}
        self._warned_open = False
        self._picking: set = set()  # chats that were just asked which department they belong to
        self._routes: dict = {}  # chat -> (department id, name, question) offered after a refusal ("go")

        # Global fallback pipeline (from .env)
        self.default_pipeline_id = os.getenv("AIBRIDGE_DEFAULT_PIPELINE_ID", "")
        self.default_connector_id = os.getenv("AIBRIDGE_DEFAULT_CONNECTOR_ID", "")

    # ── Auth ──────────────────────────────────────────────────────────────────

    async def _get_token(self) -> str:
        if self._service_token:
            return self._service_token
        if not self._service_email or not self._service_password:
            raise RuntimeError(
                "No auth configured. Set AIBRIDGE_SERVICE_TOKEN "
                "or AIBRIDGE_SERVICE_EMAIL + AIBRIDGE_SERVICE_PASSWORD in .env"
            )
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.post(
                f"{self.aibridge_api}/auth/login",
                json={"email": self._service_email, "password": self._service_password}
            )
            resp.raise_for_status()
            data = resp.json()
            self._service_token = data.get("access_token") or data.get("token")
            if not self._service_token:
                raise RuntimeError(f"Login response had no token: {data}")
            return self._service_token

    def _auth_headers(self, token: str) -> dict:
        return {"Authorization": f"Bearer {token}"}

    # ── Pipeline helpers ──────────────────────────────────────────────────────

    def _chosen_pipeline(self, channel: str, user_id: str) -> str:
        """The pipeline this user picked with /setpipeline (kept across restarts), or ''."""
        if user_id not in self._user_pipelines:
            saved = prefs.get(channel, user_id).get("pipeline_id")
            if saved:
                self._user_pipelines[user_id] = saved
        return self._user_pipelines.get(user_id, "")

    async def _fetch_pipelines(self) -> list:
        """Fetch all pipelines from AIBridge API."""
        try:
            token = await self._get_token()
            async with httpx.AsyncClient(timeout=10) as client:
                resp = await client.get(
                    f"{self.aibridge_api}/pipeline/list",
                    headers=self._auth_headers(token)
                )
                data = resp.json()
                return data.get("pipelines", [])
        except Exception as e:
            print(f"[Router] _fetch_pipelines error: {e}")
            return []

    # ── Command handlers ──────────────────────────────────────────────────────

    async def _handle_command(self, agent, msg: IncomingMessage) -> bool:
        """
        Handle bot commands. Returns True if command was handled (skip NL query).
        """
        text = msg.text.strip()

        # /help
        if text.lower() in ("/help", "help", "/start"):
            await agent.send_message(msg.user_id, assistant.HELP_TEXT)
            return True

        # /pipelines
        if text.lower() in ("/pipelines", "list pipelines", "show pipelines"):
            pipelines = await self._fetch_pipelines()
            if not pipelines:
                await agent.send_message(msg.user_id, "❌ No pipelines found.")
                return True
            current = self._chosen_pipeline(msg.channel, msg.user_id) or self.default_pipeline_id
            lines = ["📊 *Available Pipelines:*\n"]
            for p in pipelines:
                marker = "✅ " if p["id"] == current else "   "
                lines.append(f"{marker}`{p['name']}` — `/setpipeline {p['name']}`")
            lines.append("\n_✅ = currently active_")
            await agent.send_message(msg.user_id, "\n".join(lines))
            return True

        # /timezone [city | country | Area/City | +05:30]
        low = text.lower()

        # "go" after a refusal that offered another department: ask it there (one question only)
        if msg.user_id in self._routes and low.strip(".! ") in ("go", "/go", "yes", "y", "ok", "sure"):
            dept_id, _name, question = self._routes.pop(msg.user_id)
            ws = self._dept_workspace()
            if ws:
                await self._department_answer(agent, msg, ws, question, "en", route_to=dept_id)
                return True
        if low == "/timezone" or low.startswith("/timezone ") or low.startswith("my timezone is "):
            arg = text.split(" ", 1)[1].strip() if " " in text else ""
            if low.startswith("my timezone is "):
                arg = text[len("my timezone is "):].strip()
            if not arg:
                _tz, label, chosen = prefs.effective(msg.channel, msg.user_id)
                await agent.send_message(msg.user_id,
                    f"🕒 Your time zone: *{label}*" + ("" if chosen else " (default)") +
                    "\nChange it with /timezone <city or country>, e.g. /timezone Kolkata, /timezone London, "
                    "/timezone +05:30")
                return True
            tz_name, suggestions = prefs.resolve(arg)
            if tz_name:
                prefs.set_pref(msg.channel, msg.user_id, msg.user_name, timezone=tz_name)
                now = __import__("datetime").datetime.now(prefs.tzinfo_for(tz_name)).strftime("%d %b %H:%M")
                await agent.send_message(msg.user_id, f"✅ Time zone set to *{tz_name}* (your time now: {now})")
            elif suggestions:
                await agent.send_message(msg.user_id, f"Which one? " + ", ".join(f"/timezone {z}" for z in suggestions))
            else:
                await agent.send_message(msg.user_id,
                    f"I don't know '{arg}'. Try a nearby big city or your country (e.g. /timezone Kolkata, "
                    "/timezone India) or an offset like /timezone +05:30")
            return True

        # /department [name or number]: pick or switch department (department assistants)
        if low == "/department" or low.startswith("/department "):
            ws = self._dept_workspace()
            if not ws:
                await agent.send_message(msg.user_id, "No departments are set up yet.")
                return True
            arg = text.split(" ", 1)[1].strip() if " " in text else ""
            if arg:
                await self._pick_department(agent, msg, ws, arg)
            else:
                await self._ask_department(agent, msg, ws, show_current=True)
            return True

        # /history: my last 10 questions to the department assistants; "/history delete" clears them
        if low == "/history" or low.startswith("/history "):
            ws = self._dept_workspace()
            if not ws:
                await agent.send_message(msg.user_id, "No departments are set up yet.")
                return True
            from departments import history
            key = f"{msg.channel}:{msg.user_id}"
            if low.split(" ", 1)[-1].strip() in ("delete", "clear"):
                n = history.delete_mine([key], ws)
                await agent.send_message(msg.user_id, f"🗑 Deleted {n} saved question(s).")
                return True
            items = history.mine([key], ws, 10)
            if not items:
                await agent.send_message(msg.user_id, "No saved questions yet.")
                return True
            mark = {"answered": "✅", "refused": "🚫", "no_documents": "📄", "error": "⚠️"}
            lines = [f"{mark.get(i['outcome'], '•')} {i['at'][:16].replace('T', ' ')} · {i['department_name'] or '—'}\n"
                     f"   {i['question'][:120]}" for i in reversed(items)]
            await agent.send_message(msg.user_id, "*Your last questions*\n\n" + "\n".join(lines) +
                                     ("\n\nKept " + (f"{history.retention_days(ws)} days" if history.retention_days(ws)
                                                     else "until you delete them") + ". /history delete clears them."))
            return True

        # /current
        if text.lower() in ("/current", "current pipeline", "which pipeline"):
            pid = self._chosen_pipeline(msg.channel, msg.user_id) or self.default_pipeline_id
            if not pid:
                await agent.send_message(msg.user_id,
                    "No pipeline selected. Use /pipelines to see available ones, "
                    "then /setpipeline <name> to select one."
                )
            else:
                pipelines = await self._fetch_pipelines()
                name = next((p["name"] for p in pipelines if p["id"] == pid), pid)
                await agent.send_message(msg.user_id, f"✅ Active pipeline: *{name}*")
            return True

        # /setpipeline <name or id>
        if text.lower().startswith("/setpipeline ") or text.lower().startswith("use "):
            # Extract the pipeline name/id from the command
            if text.lower().startswith("/setpipeline "):
                query = text[13:].strip()
            else:
                # "use insurance pipeline show me claims" → extract pipeline name
                # Remove "use" prefix and common words
                query = text[4:].strip()
                for word in ["pipeline", "schema", "data"]:
                    query = query.replace(word, "").strip()

            pipelines = await self._fetch_pipelines()
            if not pipelines:
                await agent.send_message(msg.user_id, "❌ Could not fetch pipelines.")
                return True

            # Match by ID (exact) or name (fuzzy)
            matched = None
            query_lower = query.lower()
            for p in pipelines:
                if p["id"] == query or p["name"].lower() == query_lower:
                    matched = p
                    break
            if not matched:
                # Partial match
                for p in pipelines:
                    if query_lower in p["name"].lower() or p["name"].lower() in query_lower:
                        matched = p
                        break

            if matched:
                self._user_pipelines[msg.user_id] = matched["id"]
                prefs.set_pref(msg.channel, msg.user_id, msg.user_name, pipeline_id=matched["id"])
                await agent.send_message(msg.user_id,
                    f"✅ Pipeline set to *{matched['name']}*\n"
                    f"Now ask your question!"
                )
            else:
                names = "\n".join([f"• `{p['name']}`" for p in pipelines])
                await agent.send_message(msg.user_id,
                    f"❌ Pipeline '{query}' not found.\n\nAvailable:\n{names}"
                )
            return True

        return False  # not a command

    # ── Main entry point ──────────────────────────────────────────────────────

    async def handle(self, channel: str, payload: dict):
        agent = self.agents.get(channel)
        if not agent:
            print(f"[Router] No agent for channel: {channel}")
            return

        msg: IncomingMessage = await agent.handle_incoming(payload)
        if not msg:
            return

        # Transcribe audio if voice message
        if msg.audio_url and not msg.text:
            msg.text = await agent.transcribe_audio(msg.audio_url)
            if not msg.text:
                await agent.send_error(msg.user_id, "Could not understand audio. Please try again.")
                return

        if not msg.text:
            return

        print(f"[Router] [{channel}] {msg.user_name}: {msg.text}")

        if not assistant.allowed(msg.user_id):
            print(f"[Router] [{channel}] chat {msg.user_id} is not in MESSAGING_ALLOWED_USERS; ignored")
            await agent.send_message(msg.user_id, "Sorry, this assistant is private. Ask the AIBridge admin for access "
                                                  f"(your id: {msg.user_id}).")
            return
        if not os.getenv("MESSAGING_ALLOWED_USERS") and not self._warned_open:
            self._warned_open = True
            print("[Router] ⚠ MESSAGING_ALLOWED_USERS is empty: anyone who finds the bot can ask about your data. "
                  f"Set it to your chat id(s), e.g. MESSAGING_ALLOWED_USERS={msg.user_id}")

        # Check for commands first
        if await self._handle_command(agent, msg):
            return

        english_query, detected_lang = await self._translate_to_english(msg.text)
        kind = assistant.classify(english_query)
        print(f"[Router] [{channel}] message kind: {kind}")

        if kind in ("greeting", "thanks", "help"):
            await self._reply(agent, msg.user_id, assistant.small_talk(kind, msg.user_name), detected_lang)
            return

        if kind == "platform":
            tz, tz_label, chosen = prefs.effective(channel, msg.user_id)
            text = await assistant.platform_status(english_query, tz, tz_label, chosen)
            await self._reply(agent, msg.user_id, text, detected_lang)
            return

        # Department assistants: when departments are set up, every data / knowledge question goes through
        # the user's department (its meanings, its data only, "not trained on that" for other departments).
        ws = self._dept_workspace()
        if ws:
            if msg.user_id in self._picking:
                if await self._pick_department(agent, msg, ws, msg.text.strip(), quiet_fail=True):
                    return
            self._routes.pop(msg.user_id, None)  # any other message ends the offer
            await self._department_answer(agent, msg, ws, english_query, detected_lang)
            return

        # Data question: which data? An explicit /setpipeline choice, else the default connector,
        # else the default pipeline.
        chosen = self._chosen_pipeline(channel, msg.user_id)
        connector_id = "" if chosen else self.default_connector_id
        pipeline_id = chosen or ("" if connector_id else self.default_pipeline_id)

        if assistant.engine_ready() and (connector_id or pipeline_id):
            await agent.send_message(msg.user_id, "🔎 …")
            final = await assistant.ask_data_team(
                english_query, connector_id=connector_id, pipeline_id=pipeline_id,
                who={"id": f"{channel}:{msg.user_id}", "email": self._service_email or channel},
                title=f"{channel} · {msg.user_name}: {english_query}")
            if final is not None:
                await self._send_final(agent, msg.user_id, english_query, final, detected_lang)
                return

        # Check if no pipeline selected
        if not pipeline_id and not connector_id:
            pipelines = await self._fetch_pipelines()
            if pipelines:
                names = "\n".join([f"• `/setpipeline {p['name']}`" for p in pipelines])
                await agent.send_message(msg.user_id,
                    f"Please select a pipeline first:\n\n{names}"
                )
            else:
                await agent.send_error(msg.user_id, "No pipelines available. Please set up a pipeline in AIBridge first.")
            return

        # Fallback when the agent engine isn't running: the direct NL→SQL path
        result = await self._query_aibridge(english_query, msg.user_id, pipeline_id)

        if result.get("error"):
            error_msg = result["error"]
            if detected_lang != "en":
                error_msg = await self._translate_from_english(error_msg, detected_lang)
            await agent.send_error(msg.user_id, error_msg)
            return

        title = result.get("query_description", english_query)
        data = result.get("data", [])
        summary = result.get("summary", "")

        if detected_lang != "en":
            title = await self._translate_from_english(title, detected_lang)
            if summary:
                summary = await self._translate_from_english(summary, detected_lang)

        if summary:
            await agent.send_message(msg.user_id, summary)

        if data:
            await agent.send_report(msg.user_id, title, data)
        elif not summary:
            no_data_msg = "No data found for your query."
            if detected_lang != "en":
                no_data_msg = await self._translate_from_english(no_data_msg, detected_lang)
            await agent.send_message(msg.user_id, no_data_msg)

    async def _reply(self, agent, user_id: str, text: str, lang: str) -> None:
        if lang != "en":
            text = await self._translate_from_english(text, lang)
        await agent.send_message(user_id, text)

    # ── Department assistants ────────────────────────────────────────────────

    def _dept_workspace(self) -> str:
        """MESSAGING_WORKSPACE_ID, else the only workspace with departments; '' when none are set up."""
        explicit = os.getenv("MESSAGING_WORKSPACE_ID", "").strip()
        try:
            from departments import store as dstore
            found = dstore.workspaces_with_departments()
        except Exception:
            return ""
        if explicit:
            return explicit if explicit in found else ""
        return found[0] if len(found) == 1 else ""

    def _dept_user(self, msg: IncomingMessage) -> dict:
        key = f"{msg.channel}:{msg.user_id}"
        return {"id": key, "email": key, "role": os.getenv("MESSAGING_ROLE", "analyst")}

    async def _ask_department(self, agent, msg: IncomingMessage, ws: str, show_current: bool = False) -> None:
        from departments import assistant as dassist, store as dstore
        user = self._dept_user(msg)
        opts = dassist.options_for(ws, user, user["role"], [user["id"]])
        text = dassist.options_text(opts)
        if show_current:
            cur = dstore.current(user["id"], ws)
            name = "Whole business" if cur["whole_business"] else (
                (dstore.get_department(cur["department_id"]) or {}).get("name") if cur["department_id"] else None)
            if name:
                text = f"You're with *{name}*.\n\n" + text
        self._picking.add(msg.user_id)
        await agent.send_message(msg.user_id, text)

    async def _pick_department(self, agent, msg: IncomingMessage, ws: str, choice: str,
                               quiet_fail: bool = False) -> bool:
        from departments import assistant as dassist
        user = self._dept_user(msg)
        try:
            res = dassist.choose(ws, user["id"], user, user["role"], choice, [user["id"]])
        except (KeyError, PermissionError) as exc:
            if quiet_fail:
                return False
            await agent.send_message(msg.user_id, str(exc).strip("'\""))
            return True
        self._picking.discard(msg.user_id)
        name = "the whole business" if res["whole_business"] else res["department"]["name"]
        await agent.send_message(msg.user_id, f"✅ You're with *{name}*. Ask me anything about it. "
                                              "Switch any time with /department")
        return True

    async def _department_answer(self, agent, msg: IncomingMessage, ws: str, question: str, lang: str,
                                 route_to: str = None) -> None:
        from departments import assistant as dassist
        user = self._dept_user(msg)
        await agent.send_message(msg.user_id, "🔎 …")
        try:
            res = await dassist.ask(ws, user, question, key=user["id"], role=user["role"], extra_keys=[user["id"]],
                                    route_to=route_to)
        except PermissionError as exc:
            await agent.send_message(msg.user_id, str(exc))
            return
        if res["type"] == "need_department":
            self._picking.add(msg.user_id)
            await self._reply(agent, msg.user_id, res["text"], lang)
            return
        if res["type"] == "error":
            await agent.send_error(msg.user_id, res["text"])
            return
        text = res.get("text") or "No answer found."
        route = res.get("route") or {}
        if res["type"] == "refused" and route.get("allowed"):
            self._routes[msg.user_id] = (route["department_id"], route["department"], question)
            text += f"\n\nReply *go* to ask the {route['department']} assistant."
        if res.get("routed_from"):
            text = f"↪ _Answered by the {res.get('department')} assistant_\n\n" + text
        if res.get("sources"):
            text += "\n\n" + "\n".join(f"[{s['n']}] {s['title']}" for s in res["sources"][:5])
        await self._reply(agent, msg.user_id, text, lang)
        rows = assistant.rows_as_dicts({"columns": res.get("columns"), "rows": res.get("rows")})
        if len(rows) > 1:
            await agent.send_report(msg.user_id, f"{question} ({res.get('row_count', len(rows))} rows)", rows)

    async def _send_final(self, agent, user_id: str, question: str, final: dict, lang: str) -> None:
        """Send the Data Team's answer: the written answer, then the rows if there are several."""
        if final.get("error"):
            err = final["error"]
            if lang != "en":
                err = await self._translate_from_english(err, lang)
            await agent.send_error(user_id, err)
            return
        answer = final.get("answer") or final.get("headline") or ""
        if not answer and final.get("cannot_answer"):
            answer = f"I couldn't answer this from the connected data: {final['cannot_answer']}"
        if answer:
            await self._reply(agent, user_id, answer, lang)
        rows = assistant.rows_as_dicts(final)
        if len(rows) > 1:
            title = f"{question} ({final.get('row_count', len(rows))} rows)"
            if lang != "en":
                title = await self._translate_from_english(title, lang)
            await agent.send_report(user_id, title, rows)
        elif not answer:
            await self._reply(agent, user_id, "No data found for your question.", lang)

    # ── AIBridge query (NL → SQL → rows) ─────────────────────────────────────

    async def _query_aibridge(self, query: str, user_id: str, pipeline_id: str = "") -> dict:
        try:
            token = await self._get_token()
            headers = self._auth_headers(token)

            async with httpx.AsyncClient(timeout=30) as client:

                # Step 1: NL → SQL
                nl_payload = {
                    "question":     query,
                    "connector_id": self.default_connector_id,
                }
                if pipeline_id and pipeline_id in self._user_pipelines.values():
                    nl_payload["pipeline_id"] = pipeline_id  # an explicit /setpipeline choice
                nl_resp = await client.post(
                    f"{self.aibridge_api}/nl/to-sql",
                    headers=headers,
                    json=nl_payload
                )

                if nl_resp.status_code == 401:
                    self._service_token = None
                    token = await self._get_token()
                    headers = self._auth_headers(token)
                    nl_resp = await client.post(
                        f"{self.aibridge_api}/nl/to-sql",
                        headers=headers,
                        json=nl_payload
                    )

                nl_data = nl_resp.json()
                if not nl_data.get("success") or not nl_data.get("sql"):
                    return {"error": nl_data.get("error", "Could not generate SQL for your query.")}

                sql = nl_data["sql"]
                # Strip any prose prefix — extract just the SQL statement
                import re
                sql_match = re.search(r'(SELECT|INSERT|UPDATE|DELETE|WITH|CREATE)\b.*', sql, re.IGNORECASE | re.DOTALL)
                if sql_match:
                    sql = sql_match.group(0).strip()
                # Strip markdown code fences if present
                sql = re.sub(r'^```sql\s*', '', sql, flags=re.IGNORECASE).strip()
                sql = re.sub(r'^```\s*', '', sql).strip()
                sql = re.sub(r'\s*```$', '', sql).strip()
                print(f"[Router] Generated SQL: {sql[:120]}...")

                # Step 2: Run SQL
                run_resp = await client.post(
                    f"{self.aibridge_api}/sql/run",
                    headers=headers,
                    json={
                        "sql":          sql,
                        "connector_id": self.default_connector_id,
                    }
                )

                print(f"[Router] /sql/run status={run_resp.status_code} body={run_resp.text[:300]}")

                if run_resp.status_code == 404:
                    return {"error": f"SQL execution endpoint not found. Generated SQL was: {sql}"}

                run_data = run_resp.json()

                if not run_data.get("success") and "detail" in run_data:
                    return {"error": run_data["detail"]}

                if not run_data.get("success"):
                    real_error = run_data.get("error") or run_data.get("detail") or run_data.get("message") or str(run_data)
                    return {"error": f"SQL failed: {real_error}\nSQL was: {sql}"}

                rows    = run_data.get("rows", [])
                columns = run_data.get("columns", [])

                if rows and columns and not isinstance(rows[0], dict):
                    rows = [dict(zip(columns, row)) for row in rows]

                return {
                    "data":              rows,
                    "query_description": query,
                    "summary":           _build_summary(rows, columns, query),
                    "sql":               sql,
                }

        except RuntimeError as e:
            return {"error": str(e)}
        except Exception as e:
            print(f"[Router] _query_aibridge error: {e}")
            return {"error": str(e)}

    # ── Translation helpers ───────────────────────────────────────────────────

    async def _translate_to_english(self, text: str) -> tuple[str, str]:
        if text.isascii():
            return text, "en"
        from privacy import guard_prompt, restore
        (text,), _mapping = guard_prompt(text)  # PII stays here; placeholders go to the provider
        try:
            import openai, json
            client = openai.OpenAI(api_key=os.getenv("OPENAI_API_KEY"))
            response = client.chat.completions.create(
                model="gpt-4o-mini",
                messages=[
                    {
                        "role": "system",
                        "content": (
                            "You are a translator. Detect the language of the user's message "
                            "and translate it to English. "
                            "Reply in JSON format: "
                            '{"detected_lang": "te", "english": "translated text"} '
                            "Use ISO 639-1 language codes (en, hi, te, ta, kn, ml, etc.)."
                        )
                    },
                    {"role": "user", "content": text}
                ],
                response_format={"type": "json_object"}
            )
            result = json.loads(response.choices[0].message.content)
            return restore(result.get("english", text), _mapping), result.get("detected_lang", "en")
        except Exception as e:
            print(f"[Router] Translation error: {e}")
            return text, "en"

    async def _translate_from_english(self, text: str, target_lang: str) -> str:
        if target_lang == "en":
            return text
        from privacy import guard_prompt, restore
        original = text
        (text,), _mapping = guard_prompt(text)
        try:
            import openai
            client = openai.OpenAI(api_key=os.getenv("OPENAI_API_KEY"))
            response = client.chat.completions.create(
                model="gpt-4o-mini",
                messages=[
                    {
                        "role": "system",
                        "content": (
                            f"Translate the following text to language code '{target_lang}'. "
                            "Keep numbers, dates, and proper nouns as-is. "
                            "Reply with only the translated text, nothing else."
                        )
                    },
                    {"role": "user", "content": text}
                ]
            )
            return restore(response.choices[0].message.content.strip(), _mapping)
        except Exception as e:
            print(f"[Router] Reverse-translation error: {e}")
            return original

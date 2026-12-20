# 📡 AI Observability

Sidebar → Monitoring → **📡 AI Observability** (admins). How the AI assistants are used, how well they answer,
what they cost, what the guardrails stopped, and alerts when something drifts. Code: `backend/observability/`.

## What's recorded

| What | Where | Notes |
|---|---|---|
| Every AI call: agent, purpose, time, prompt/reply **size**, tokens, cost, ok/error | `public.ai_calls` | Logged in `agent_engine/llm.complete`. **Prompts and answers are never stored**, only their sizes. Tokens/cost come from `ai_provider` (0 for Ollama). |
| Which answer a call served | `trace_id` (gatekeeper, documents) / `workflow_id` (Sarah, Quinn, Maya…) | Set by the department assistant and by the agent runtime; `chat_history` stores both. |
| 👍/👎 and an optional note on each answer | `chat_history.feedback`, `feedback_note` | Only on your own answers; the note is masked like the rest. |
| Guardrail events: SQL blocked by department limits or safety checks, sensitive values masked | `public.ai_guard_events` | Detail is masked. Refusals come from `chat_history`, reveal refusals from `privacy_reveal_log`. |
| Alerts sent | `public.ai_alerts` | Rules per workspace in `public.ai_alert_settings`. |

## The page

- **📊 Overview:** questions, people, answer rate, 👍 satisfaction, average and 90th-percentile answer time,
  AI calls and failures, cost and tokens, blocked attempts; questions per day (answered / refused / couldn't);
  speed, 👍/👎 and AI errors per day; the same per department.
- **❓ Most-asked:** similar wordings grouped ("what is our roi", "ROI?", "whats the roi" = one question);
  follow-ups counted as what they were understood as. Per question: times asked and trend vs the previous
  period, people, departments, answer rate, 👍/👎, average time, last asked, the wordings used. **Rising this
  period** highlights questions growing fast. "See these chats and their traces" opens them.
- **✅ Quality:** 👍 satisfaction per department, answers marked 👎 with the person's note, questions people
  rephrased, last Department Test score.
- **🔍 Traces:** pick any answer to see it step by step: how it was understood, each AI call (gatekeeper,
  Sarah, Quinn, Maya…) on a timeline with its time, tokens and errors, the agent tasks, guardrails that fired
  and the SQL that ran.
- **💰 Cost & speed:** cost, tokens and AI calls per question for each department; calls, failures, average
  and 90th-percentile time and cost per agent; slowest steps; models used.
- **🛡️ Guardrails:** refusals (by department, and the team they pointed to), SQL blocked by department limits,
  SQL blocked by safety checks, sensitive values masked, encrypted-value reveals refused.
- **🔔 Alerts:** rules, where alerts go, recent alerts.

## Alerts

Checked every 10 minutes while the backend runs (`AI_ALERT_INTERVAL_MINUTES`, 0 = off) and with **Check now**.
The same alert is sent at most once every 6 hours (`ALERT_REPEAT_HOURS`).

| Rule | Default |
|---|---|
| Refusal rate | over 40% of at least 10 questions in 60 min |
| Couldn't answer | 5 or more in 60 min |
| Slow answers | average over 90 s across at least 5 questions in 60 min |
| 👎 rate | over 30% of at least 10 ratings in 24 h |
| Blocked SQL | 3 or more in 60 min |
| AI errors | 5 or more failed AI calls in 60 min (is Ollama running?) |
| Question spike | one question asked 20 or more times in 60 min |

Sent to Telegram: the chat id set on the page, else `AI_ALERT_CHAT_ID`, else `SECURITY_ALERT_CHAT_ID` (all need
`TELEGRAM_BOT_TOKEN`). **Send test** checks the connection.

## API (admins)

`GET /observability/overview|questions|quality|cost|guardrails?days=N`, `GET /observability/trace/{chat id}`,
`GET|PUT /observability/alerts`, `POST /observability/alerts/check`, `POST /observability/alerts/test`.
Users: `POST /departments/history/{id}/feedback {"rating": 1 | -1 | 0, "note": "..."}`.

## Limits

- Chats saved before this release have no trace (no AI calls recorded).
- Cost is $0 with Ollama; time per step is the cost that matters then.
- AI calls outside the department assistants (ETL agent, recovery…) are logged in `ai_calls` too, but the page
  shows the assistants' calls.
- Tests: `tests/test_observability.py`.

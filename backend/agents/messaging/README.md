# Chat bots (Telegram, WhatsApp)

Webhooks (behind a public tunnel such as ngrok, pointing at port 8888):

- Telegram: `https://<tunnel>/messaging/telegram/webhook`
  `curl "https://api.telegram.org/bot$TOKEN/setWebhook?url=https://<tunnel>/messaging/telegram/webhook"`
- WhatsApp: `https://<tunnel>/messaging/whatsapp/webhook` (verify token `aibridge_webhook_token`)

What the bot does with a message (`assistant.py`):

| Message | Answer |
|---|---|
| hi / thanks / help | direct reply |
| about AIBridge: jobs, pipeline runs, failures, approvals, agents (`/status`) | from `pipeline_runs`, approvals and agent status |
| about the data | agent engine: Sarah → Quinn → Maya (checked SQL, masking, data dictionary); falls back to `/nl/to-sql` if the engine is off |

Commands: `/help`, `/pipelines`, `/setpipeline <name>`, `/current`, `/status`.

`.env`:

| Setting | Meaning |
|---|---|
| `TELEGRAM_BOT_TOKEN`, `WHATSAPP_TOKEN` | enable the channels |
| `AIBRIDGE_DEFAULT_CONNECTOR_ID` | data source for questions (unless the user picks a pipeline with /setpipeline) |
| `AIBRIDGE_DEFAULT_PIPELINE_ID` | used when no default connector is set |
| `AIBRIDGE_SERVICE_EMAIL` / `_PASSWORD` | login for the fallback path |
| `MESSAGING_ALLOWED_USERS` | comma-separated chat ids / phone numbers allowed to use the bot. **Set this**: empty means anyone who finds the bot can ask about your data (the backend log prints your chat id) |
| `MESSAGING_ROLE` | `analyst` (default: masked) or `admin` |
| `AIBRIDGE_TIMEZONE` | e.g. `Asia/Kolkata`, for "today"/"yesterday" in run questions (default: the server's zone) |
| `MESSAGING_ANSWER_TIMEOUT` | seconds to wait for the Data Team (default 240) |

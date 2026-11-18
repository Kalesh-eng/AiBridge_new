# Agent engine

Makes all ten AIBridge agents actually do work, live in Mission Control and the Virtual Office.

| Agent | Team | Give it a task like… | What it does |
|---|---|---|---|
| Sarah | Data | "Average price by fuel type?" | Writes SQL from the schema, validates it with `EXPLAIN`, runs it read-only, then hands off |
| Quinn | Data | (automatic) | Checks the result; can send Sarah back once |
| Marcus | Data | (automatic) | Turns the result into insights and actions |
| Maya | Data | (automatic) | Writes the answer in the chosen language; WhatsApp delivery needs approval |
| Dev (ETL) | Data | "Build a warehouse from the used car CSV into warehouse_cars, goals: price by fuel type" | Drives the real ETL Agent: design model → **you approve** → SQL → **you approve** → save → run |
| | | "Run the Used cars pipeline" | Runs it after **your approval** |
| | | (paste an error) | Diagnoses a pipeline failure |
| Monitor Agent | Company | "health check" / "morning brief" | DB, disk, git, backlog, approvals waiting |
| Test Agent | Company | "run the tests" | Runs pytest, hands failures to Dev |
| Dev Agent | Company | "fix failing tests" | Fixes in a separate git worktree, re-runs the test, sends to QA |
| QA Agent | Company | "review my changes" | Reviews your uncommitted diff against AIBridge's code rules |
| | | (automatic) | Reviews Dev's fix, then asks **you** before committing to `agent/fix-*` |
| Sales Agent | Company | "Draft outreach for AIAC" | Drafts email + LinkedIn note; **never sends** |

## How to use it

Mission Control → **Communications** → pick an agent → type → **▶ Assign task**.
(Send is still the normal chat.) For Sarah, Quinn, Marcus and Maya, choose a schema/connector first.

Progress shows on the **Team** tab and in the **Virtual Office**; approvals appear in the **HIL Queue**
(click **View Details** to see the SQL, diff, data model or draft); the result comes back in the chat.

## How it works

- Uses the existing tables — no migration: `ai_agents` (live status), `agent_tasks` (queue; engine rows
  have `metadata.engine = 'aibridge-agents'`), `hil_queue` (approvals), `agent_comms` (activity feed).
- Pushes live events over the existing `/ws/agents` socket (`agent_update`, `task_update`, `hil_new`,
  `hil_resolved`, `comm`).
- Calls the LLM through `ai_provider.ask_ai_text`, so the provider switch in `.env` applies.
- Dev ETL calls AIBridge's own API as the user who assigned the task, so pipelines it builds land in
  that user's workspace.
- Approvals and queued work survive a restart; a task interrupted mid-run is resumed.

## Settings (optional, in `backend/.env`)

| Variable | Default | Meaning |
|---|---|---|
| `PG_HOST` `PG_PORT` `PG_DB` `PG_USER` `PG_PASSWORD` | same as `_pg_connect` | where the agent tables live |
| `AGENT_SELF_URL` | `http://127.0.0.1:8888` | AIBridge API address (Dev ETL) |
| `AGENT_MONITOR_INTERVAL_MIN` | `0` (off) | scheduled health checks |
| `AGENT_DEV_CYCLE_AT` | off | daily health + tests + auto-fix, e.g. `08:00` |
| `AGENT_ENGINE_ENABLED` | `1` | set `0` to switch the engine off |

## Safety rules

Read-only SQL in a read-only transaction with a timeout · no edits to tests, `.env`, `.git` or
migrations · no secrets, `eval`/`exec` or destructive SQL in patches · commits only after approval and
only the edited files · nothing pushed or merged · pipeline runs, WhatsApp to others and outreach all
need approval · max 6 AI calls per task.

## Tests

```bash
cd backend
AGENT_TEST_PG="host=localhost port=5433 user=postgres password=YOUR_PG_PASSWORD" \
  python -m pytest tests/test_agent_engine.py -q
```
Creates and drops its own `aibridge_agent_test` database; uses a scripted fake AI (no API cost).

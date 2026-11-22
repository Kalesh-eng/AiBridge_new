# Data Governance: masking + client specialists

Page: **🛡️ Data Governance** (`/governance`) in the AI Team section of the sidebar.

## Data masking (`backend/privacy/`)

**Levels**

| Level | Examples | Admin sees | Analyst sees | AI provider sees | Warehouse |
|---|---|---|---|---|---|
| Restricted | PAN, Aadhaar, card no, bank account, IBAN, passport, passwords | masked | masked | masked | masked at load |
| Confidential | name, email, phone, address, date of birth, IP, vehicle reg, salary | real | masked | masked | real (masked on read) |

**Flow:** Data Governance → Privacy → pick a source → **Scan**. Quinn reads up to 500 rows per table,
flags columns by name and by validated value patterns (Luhn for cards, Verhoeff for Aadhaar), and asks
for approval in Mission Control → HIL Queue. Nothing is masked until approved. Each column's method
(`partial`, `tokenize`, `redact`, `generalize`, `none`) and "mask at load" can be changed by an admin.

**Where it's enforced**

1. **AI boundary:** every call through `ai_provider.ask_ai / ask_ai_text`, `llm_client.chat` and the
   WhatsApp/Telegram translator. Emails, phones, PAN, Aadhaar, cards and IBANs in any prompt become
   `<<EMAIL_1>>`-style placeholders; the real values are put back into the reply (so generated SQL still
   works). Rows sent to the AI (`/chat`, `/recommend`, agent previews, schema samples) are masked by policy.
2. **Results by role:** `/sql/run`, `/chat`, agent answers. Workspace owners are **admin**; set others with
   `POST /privacy/roles {email, role}`.
3. **Logs/audit:** `dq_audit_log` rows, the live pipeline log, the agent feed, and login tokens in the
   uvicorn access log.
4. **Warehouse at load:** restricted columns are rewritten in `staging.stg_<table>` after the quality
   check and before the warehouse scripts. If that fails, the load stops (never loads raw data).

**Settings (`.env`)**: `MASKING_KEY=<long random string>` for tokens (falls back to `SECRET_KEY`;
set it once and keep it, or tokens change). `PRIVACY_ENABLED=0` switches masking off.

## Client specialists (`backend/knowledge/`)

1. Data Governance → Business Knowledge: upload documents (PDF/Word/text/CSV), read the client's website,
   add a schema (sensitive examples masked), define KPIs (name, formula in their words, target, alert).
2. **✨ Propose specialist agents**: Marcus reads it all and proposes 2–4 specialists (name, role, persona,
   KPIs they own, sample questions). Approve in Mission Control → HIL Queue.
3. They appear in Mission Control → Team → *Client Specialists*. Ask them via Communications → **▶ Assign task**:
   - policy/definition questions → answered from the documents, with sources
   - data questions → rewritten with the client's KPI formulas and sent to Sarah → Quinn → Marcus → Maya,
     answered in the specialist's voice

Everything is scoped to the user's workspace. Search uses Postgres full-text search (no new services).
For PDFs and Word files: `pip install pypdf python-docx`.

## Tests

```bash
cd backend
AGENT_TEST_PG="host=localhost port=5433 user=postgres password=..." python -m pytest tests/test_agent_engine.py -q
```
20 tests (agents, masking, specialists). They create and drop their own `aibridge_agent_test` database.

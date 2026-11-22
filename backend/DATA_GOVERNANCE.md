# Data Governance: masking, data dictionary, client specialists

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

## Data dictionary (`backend/dictionary/`)

Data Governance → **📖 Data Dictionary** → pick a source (optionally a schema, e.g. the warehouse schema) → **Build**.
Quinn does it as a task in Mission Control:

1. **Profile** every column straight from the source, read-only: rows, empty %, distinct values, min/max, full value
   list for columns with up to `DICT_MAX_CATEGORY_VALUES` (200) values. PostgreSQL and DuckDB with SQL (first
   `DICT_PROFILE_ROWS` = 200,000 rows); other databases through universal_connector on a sample.
2. **Classify** what each column is (identifier, foreign key, money, count, date, flag, category, geo, email, free
   text…) and each table's role (fact, dimension, bridge…). Links between tables are checked against the data
   (≥95% of values must exist in the parent) before they're kept.
3. **Describe**: the AI writes a business name, description and grain for every table and column, using the
   client's Business Knowledge and KPIs. Sensitive columns send no examples.
4. **Standard values**: for category columns, case/spacing variants (`PETROL` → `Petrol`), rare near-spellings of a
   much more common value (`electrik` → `Electric`) and AI-suggested synonyms (`Gas` → `Petrol`) are proposed.
   Nothing changes until approved (Mission Control → HIL Queue, or per value on the Data Dictionary tab; admin only).

Nothing is tied to a domain: every list of valid values is learned from that column's own data, and table/column
meanings come from structure and values, with name prefixes (`dim_`, `fact_`…) only as a hint.
Edits made by a person (descriptions, types, valid values) are kept on every rebuild.

**Where it's used**
- **Pipeline load:** approved fixes are applied in `staging.stg_<table>` before the quality checks and the warehouse
  load, each logged to `<warehouse>.dq_audit_log` (issue_type `standardised`). New case variants of an approved value
  are fixed automatically; other new values are left alone, logged, and proposed for review. Never stops a load.
- **Sarah (NL2SQL):** the schema prompt carries each column's description, links, valid values and any stored
  variants, so queries group `PETROL`/`petrol` with `Petrol` even before the warehouse is reloaded.
- **Export:** CSV or Markdown from the tab.

**Settings (`.env`, optional)**: `DICT_PROFILE_ROWS`, `DICT_MAX_CATEGORY_VALUES`, `DICT_FUZZY_MIN` (0.80),
`DICT_FUZZY_FREQ_RATIO` (4), `DICT_AI_SYNONYMS` (1), `DICT_AUTO_APPROVE_CASE` (0), `DICT_FIX_NEW_CASE_VARIANTS` (1),
`DICT_DESCRIBE_BATCH` (6 tables per task), `DICT_MAX_AI_CALLS` (150 per build).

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
23 tests (agents, masking, dictionary, specialists). They create and drop their own `aibridge_agent_test` database.

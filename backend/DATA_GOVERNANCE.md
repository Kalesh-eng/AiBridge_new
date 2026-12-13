# Data Governance: masking, data dictionary, client specialists

Page: **🛡️ Data Governance** (`/governance`) in the AI Team section of the sidebar.

## Data masking (`backend/privacy/`)

**Levels**

| Level | Examples | Admin sees | Analyst sees | AI provider sees | Warehouse |
|---|---|---|---|---|---|
| Restricted | PAN, Aadhaar, card no, bank account, IBAN, passport, passwords | masked | masked | masked | **encrypted during extraction** |
| Confidential | name, email, phone, address, date of birth, IP, vehicle reg, salary | real | masked | masked | real (masked on read) |

**Flow:** Data Governance → Privacy → pick a source → **Scan**. Quinn reads up to 500 rows per table,
flags columns by name and by validated value patterns (Luhn for cards, Verhoeff for Aadhaar), and asks
for approval in Mission Control → HIL Queue. Nothing is masked until approved. Each column's method
(`encrypt`, `partial`, `tokenize`, `redact`, `generalize`, `none`) and "mask at load" can be changed by an admin.
Restricted types default to `encrypt`; choosing `encrypt` always turns on "at load".

**Where it's enforced**

1. **AI boundary:** every call through `ai_provider.ask_ai / ask_ai_text`, `llm_client.chat` and the
   WhatsApp/Telegram translator. Emails, phones, PAN, Aadhaar, cards and IBANs in any prompt become
   `<<EMAIL_1>>`-style placeholders; the real values are put back into the reply (so generated SQL still
   works). Rows sent to the AI (`/chat`, `/recommend`, agent previews, schema samples) are masked by policy.
2. **Results by role:** `/sql/run`, `/chat`, agent answers. Workspace owners are **admin**; set others with
   `POST /privacy/roles {email, role}`.
3. **Logs/audit:** `dq_audit_log` rows, the live pipeline log, the agent feed, and login tokens in the
   uvicorn access log.
4. **Extraction (staging + warehouse):** "at load" columns are encrypted or masked *in memory* while the source
   is read, so the real value is never written to staging or the warehouse. If that fails, the extraction
   fails (never loads raw data). Columns not caught there (e.g. a policy added mid-run) are rewritten in
   `staging.stg_<table>` before the warehouse scripts; values already encrypted are left as they are.

**Settings (`.env`)**: `MASKING_KEY=<long random string>` for tokens (falls back to `SECRET_KEY`;
set it once and keep it, or tokens change). `PRIVACY_ENABLED=0` switches masking off.

## Encryption (`privacy/crypto.py`, `protect.py`, `reveal.py`)

**Why:** a stolen database dump, a leaked backup or a SQL-injected query must not expose a single PAN.
The warehouse holds `enc:v1:pan:Lbz…`; the real value can only be recovered with the master key, by a
permitted person, with a reason, and every reveal is logged.

**How it works**

- **AES-256-SIV, deterministic.** The same PAN always encrypts to the same text, so joins, `GROUP BY`
  and `COUNT(DISTINCT)` on encrypted columns still work. (Trade-off: someone with read access can see
  that two rows share a value, not what it is.)
- **Bound to workspace and type.** A ciphertext moved to another client's workspace, relabelled as another
  column type, or changed by one character fails to decrypt.
- **Envelope keys.** Each workspace has its own data key, stored in `public.privacy_keys` only *wrapped*
  (AES-256-GCM) by the master key. The master key is never in the database or the repo.
- **Reveal** (`POST /privacy/reveal`, Privacy tab → 🔓 Reveal): roles `admin` and `compliance` only, a reason
  of at least 10 characters, and the user's password again. 20 reveals per hour per user; 5 wrong passwords
  lock reveal for an hour. The value is shown for 30 seconds and the response is never cached.
- **Audit log** (`public.privacy_reveal_log`): who, when, role, type, a hash reference of the value (never
  the value), reason and outcome, including refusals. Entries are hash-chained: editing or deleting a row
  shows "Log was altered at entry #N" on the Privacy tab.
- **Crypto-shredding** (admin, Privacy tab → Encryption keys): destroys a workspace's keys, which makes
  every value encrypted for it unreadable everywhere, backups included. For a client leaving or an
  erasure request. Irreversible.

**Master key: back it up.** First use creates `~/.aibridge/keys/master.key` (permissions 600). Without
it, no encrypted value can ever be revealed. Keep a copy in a password manager or offline, never in git.

| Setting (`.env`) | Default | Meaning |
|---|---|---|
| `AIBRIDGE_KEY_PROVIDER` | `local` | Where the master key lives: `local` (key file) or `vault` (HashiCorp Vault). `aws` / `azure` / `gcp`: planned |
| `AIBRIDGE_MASTER_KEY_FILE` | `~/.aibridge/keys/master.key` | Key file location |
| `AIBRIDGE_MASTER_KEY` | — | The key itself (base64, 32 bytes) instead of a file, e.g. from a secrets manager |
| `REVEAL_ROLES` | `admin,compliance` | Roles that may reveal |
| `REVEAL_LIMIT_PER_HOUR` | `20` | Reveals per user per hour |
| `REVEAL_FAILS_PER_HOUR` | `5` | Wrong passwords before reveal locks |
| `SECURITY_ALERT_CHAT_ID` | — | Telegram chat that gets an alert on every reveal or refusal |

### Vault: master key in HashiCorp Vault (`AIBRIDGE_KEY_PROVIDER=vault`)

The master key never leaves Vault. AIBridge asks Vault's **Transit** engine to lock (wrap) and unlock (unwrap)
each workspace's data key; Vault keeps the key, its versions and rotation, and audits every unwrap. A stolen
database, backup or Mac holds nothing that can unlock a data key. Code: `privacy/vault.py` (plain HTTPS, no
extra package). The Transit key must be **derived** (one key per workspace) and **not exportable**;
AIBridge refuses anything weaker.

**1. Run Vault.** ⚠ `vault server -dev` keeps everything in memory: a restart loses the master key and every
encrypted value with it. Use it only to try things out, never with keys you've moved. A persistent single
server on the Mac:
```bash
brew tap hashicorp/tap && brew install hashicorp/tap/vault
mkdir -p ~/.aibridge/vault-data
cat > ~/.aibridge/vault.hcl <<'HCL'
storage "file" { path = "/Users/<you>/.aibridge/vault-data" }
listener "tcp" { address = "127.0.0.1:8200"  tls_disable = 1 }
ui = true
HCL
vault server -config ~/.aibridge/vault.hcl          # keep running (or a launchd job)
export VAULT_ADDR=http://127.0.0.1:8200
vault operator init -key-shares=1 -key-threshold=1  # ONCE: save the unseal key and root token offline
vault operator unseal <unseal key>                  # after every Vault restart
```
On a server or for clients use HTTPS (`VAULT_CACERT` for a private CA) or HCP Vault (`VAULT_NAMESPACE`).
`http://` is accepted only for localhost.

**2. Transit key and a least-privilege identity for AIBridge** (with the root token):
```bash
export VAULT_TOKEN=<root token>
vault secrets enable transit
vault write -f transit/keys/aibridge derived=true
vault policy write aibridge - <<'POL'
path "transit/encrypt/aibridge" { capabilities = ["update"] }
path "transit/decrypt/aibridge" { capabilities = ["update"] }
path "transit/rewrap/aibridge"  { capabilities = ["update"] }
path "transit/keys/aibridge"    { capabilities = ["read"] }
POL
vault auth enable approle
vault write auth/approle/role/aibridge token_policies=aibridge token_ttl=1h token_max_ttl=24h
vault read -field=role_id auth/approle/role/aibridge/role-id
vault write -f -field=secret_id auth/approle/role/aibridge/secret-id
```
AIBridge can then encrypt and decrypt data keys, but can't read, export, rotate or delete the master key.

**3. Point AIBridge at it** (`backend/.env`), restart the backend:
```
AIBRIDGE_KEY_PROVIDER=vault
VAULT_ADDR=http://127.0.0.1:8200
VAULT_ROLE_ID=<role id>
VAULT_SECRET_ID=<secret id>          # or VAULT_TOKEN=<token with the aibridge policy>
```
Data Governance → Privacy → Encryption keys shows "🔐 HashiCorp Vault … ✓ connected".

**4. Move existing keys** made with the local key file: **↪ Move N key(s) to Vault** (admin + password) on the
same card. Each key is unlocked with the file, locked by Vault and read back before it's replaced; a key that
can't be read is reported and left alone. Once it shows nothing left to move, keep one offline copy of
`~/.aibridge/keys/master.key` for a while, then delete it.

**Rotation:** `vault write -f transit/keys/aibridge/rotate`, then **🔄 Re-wrap with the newest Vault key**.
Old versions keep working until you raise `min_decryption_version` in Vault.

**If Vault is down or sealed:** data keys already in memory keep working for up to `AIBRIDGE_KEY_CACHE_SECONDS`
(300); after that, pipelines with encrypted columns and reveals stop with a clear error (never a fallback to
raw data). Unseal Vault and they carry on.

Give someone the compliance role: `POST /privacy/roles {"email": "...", "role": "compliance"}`.

**Limits today:** data that was already loaded with irreversible masking stays masked (re-run the
pipeline to load it encrypted). Reveal roles apply to the whole installation (one company per install).
With a source in the same database as the warehouse, the raw source tables are still there. Cloud key
services and MFA for reveal are next.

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
AGENT_TEST_PG="host=localhost port=5432 user=postgres password=..." python -m pytest tests -q
```
`test_encryption.py` attacks the encryption the way an intruder would: a staging dump with no raw values,
a stolen database with the wrong master key, moved or edited ciphertext, reveal without role, reason or
password, bulk reveal, password guessing, a tampered audit log, and shredded keys.
Tests They create and drop their own `aibridge_agent_test` database.

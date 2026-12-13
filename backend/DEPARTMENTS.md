# Department assistants

The same flow for every business (bank, hospital, retailer…); nothing about an industry is in the code.

```
login → "Which department do you belong to?" (asked once, remembered; "Whole business" only for allowed roles)
      → question read in the department's meaning   (Loans: ROI = interest rate charged on loans)
      → inside the department's scope?
           yes → answer from the department's tables (row filters built into the SQL) and documents only
           no  → "Sorry, I'm not trained on that. The Fixed Deposits team's assistant can help with it."
```

## Set up (admin): Data Governance → 🏢 Departments

- **Departments**: a tree (Bank → Retail → Loans → Home Loans). Sub-departments inherit their parent's
  glossary and documents; data scope is the department's own (or the nearest parent's if it has none).
- **Glossary**: what each term means *in this department* (ROI, conversion, claim ratio…).
- **Data**: the only tables the assistant may read, each with an optional row filter for shared tables
  (`product_type = 'LOAN'`). Enforced on the SQL itself: other tables are blocked, the filter is always applied.
- **Documents**: which Business Knowledge documents the assistant may quote.
- **People**: emails (or `telegram:<chat id>`) assigned to the department. People with assignments only see
  their own departments; with none, everyone can pick any department.
- **Whole-business roles**: default `admin, management` (set a person's role with `POST /privacy/roles`).
- **✨ Draft with AI**: Marcus drafts departments, glossaries and scopes from Business Knowledge and the data
  dictionary; approve in Mission Control → HIL Queue (they arrive as drafts you can edit first).

## Use

- Web: **💬 Ask AIBridge** in the sidebar (the department question pops up after login when departments exist).
- Telegram/WhatsApp: the bot asks for the department on the first question; `/department` to switch.
  The bot uses the workspace in `MESSAGING_WORKSPACE_ID` (or the only workspace with departments) and the role
  in `MESSAGING_ROLE` (default analyst: no whole-business access).

Requires `pip install sqlglot` (row filters are refused without it).
## Testing

**Hard limits (no AI needed, run anywhere):**
```bash
cd backend
AGENT_TEST_PG="host=localhost port=5432 user=postgres password=..." python -m pytest tests/test_departments.py tests/test_department_security.py -q
```
`test_departments.py`: the flow for a bank and a retailer. `test_department_security.py`: 26 SQL attacks a
department must not get through (other departments' tables via UNION/subquery/CTE/LATERAL, system catalogs,
functions that run hidden SQL or read files, writes, locks, sleeps, multiple statements), row filters that
can't be talked around, bare table names pinned to the department's schema (a look-alike table planted in
`public` is never read), and a bank, an insurer and a retailer kept apart.

**Context and business, with the real AI (`scripts/department_eval.py`):** with the backend and agent
engine running:
```bash
python scripts/department_eval.py --email you@example.com              # bank, insurance, retail
python scripts/department_eval.py --email you@example.com --business bank --keep bank
python scripts/department_eval.py --email you@example.com --cleanup    # remove demo schemas + connectors
```
It creates `demo_bank`, `demo_insurance` and `demo_retail` in your database, sets up their departments
through the API, asks 25 questions and checks every answer against the number computed straight from SQL:
the same word meaning different things per department (Loans/FD/Cards "ROI"; Motor vs Health "settlement
ratio"; Stores vs E-commerce "conversion"), refusals that name the right team, a prompt-injection attempt,
and an off-topic question. Demo departments are removed afterwards unless `--keep`. Results with the SQL and
replies: `scripts/eval_results/`.

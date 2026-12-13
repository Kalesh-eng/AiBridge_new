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

**Live, by hand: Departments tab → pick a department → 💬 Try it live.** Ask anything as a member of that
department (real AI, real data, its own limits; drafts too) and see the answer or refusal, the team it points
to, the meaning it used, the rows and the SQL that ran. Your own department choice isn't changed. No
departments yet? **Load Bank / Insurance / Retail** puts a sample business into your workspace (marked
"sample", with a "Sample … (demo data)" connector) with suggested questions; **remove** takes it out again. Each sample department also gets its own policy
document (Loans policy manual, Fixed deposit rules, Motor claims SOP, Store operations manual…), so policy
questions ("What is the prepayment charge on a fixed-rate home loan?") are answered from that department's
documents only, with sources, and other departments' policies are refused with the right team named.
Untick **with policy documents** to load the departments and data only, then upload the policies by hand
(🧠 Business Knowledge → upload, then Departments → pick one → Documents): until a department has documents
it says so at once instead of guessing.

**Context and business, with the real AI: Data Governance → 🧪 Department Test.** Pick Bank, Insurance
and/or Retail and press **Run**. Each business is set up in a sealed test workspace (`eval:<business>`, demo
data in `demo_bank` / `demo_insurance` / `demo_retail`), so your own departments and data are never touched.
39 questions are asked with the live AI. Data answers are checked against the number computed straight from
the data; policy answers must state the fact from the department's own document and cite it: the same word meaning different things per department (Loans/FD/Cards "ROI"; Motor vs Health
"settlement ratio"; Stores vs E-commerce "conversion"), refusals that name the right team, a prompt-injection
attempt and an off-topic question. Progress and grades show live; "How it answered" shows the SQL and the
department meaning used. Runs are kept in `public.dept_eval_runs` ("Earlier runs"). Admins only; the agent
engine must be running. Questions and data: `backend/departments/evaluate.py`.

Same test from a terminal: `python scripts/department_eval.py --email you@example.com [--business bank]`.
Harness test (stand-in AI): `tests/test_department_eval.py`.

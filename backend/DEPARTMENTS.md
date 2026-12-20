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

## Chat history

Every question to a department assistant is saved (`departments/history.py`, table `public.chat_history`): web
(💬 Ask AIBridge), Try it live, Telegram and WhatsApp. Department Test runs are not saved.

- **What's kept:** who, channel, department, question, answer, outcome (answered / refused / no documents /
  couldn't answer), the team a refusal pointed to, the meaning used, how a follow-up was understood, SQL,
  document sources, time taken. **Result rows are not kept**, so the history never becomes a copy of the data.
- **Masked before saving:** PAN, Aadhaar, cards, bank accounts, phones, emails… become `[PAN]`, `[EMAIL]`…;
  encrypted values become `[encrypted]`. Masking is one-way.
- **Kept forever** by default, so real questions can be used to measure and improve accuracy. An admin can set
  a limit per workspace on the Conversations tab (6 months … 7 years), or `CHAT_HISTORY_DAYS` for all; then
  older chats are deleted once a day, and at once when the limit is set. Users can still delete their own.
- **Follow-ups:** the assistant gets the last 3 turns (`CHAT_FOLLOW_UP_TURNS`) of the same person in the same
  department from the last 30 minutes (`CHAT_FOLLOW_UP_MINUTES`), so "and for car loans?" is rewritten into a
  full question (shown as "Understood as…"). A reopened chat continues that conversation whatever its age.
  Turns never cross departments: switching department starts afresh, and a conversation from another
  department or another person gives no context. The department's data limits apply to the rewritten
  question as to any other.
- **Your own history:** 💬 Ask AIBridge → Recent (by day), ＋ New chat, reopen and continue a chat, Delete my
  history. Telegram: `/history` (last 10), `/history delete`.
- **Edit a question:** ✏️ Edit on any of your own questions in Ask AIBridge → Save & ask. The new answer
  replaces it and everything after it in that chat. The original is kept (marked superseded, linked from the
  new one by `edited_from`) but no longer used as follow-up context. Only your own questions can be edited.
  Admins see **✏️ Questions people rephrased** on Conversations (original → edited): usually a sign the first
  one was misread, so a glossary term or document can fix it.
- **Admins: Data Governance → 💬 Conversations:** every chat with filters (department, result, channel, person,
  text) and details (SQL, sources, how it was understood); questions, people, refusals, couldn't-answer per
  department; **gap finder**: most-refused questions and where they were sent, unanswered questions (📄 no
  documents / ⚠️ data didn't answer), slowest answers.
- API: `GET/DELETE /departments/history/mine`; admin `GET /departments/history`, `GET
  /departments/history/insights`, `PUT /departments/history/settings`. `POST /departments/ask` takes an
  optional `conversation_id` ("new" starts a fresh chat) and `edit_of` (history id of the question it replaces).
- Tests: `tests/test_chat_history.py`.

## Routing to the right department

When a question belongs to another department (the gatekeeper names it), what happens is set on the
Departments tab, **When a question belongs to another department** (`dept_settings.routing_mode`):

| Setting | What the person sees |
|---|---|
| **Offer a button** (`suggest`, default) | "Sorry… the Fixed Deposits team's assistant can help" + **Ask the Fixed Deposits assistant →** (one click answers it there) and "or switch to Fixed Deposits". Telegram: "Reply *go* to ask the Fixed Deposits assistant." |
| **Answer it there automatically** (`auto`) | The answer, labelled "↪ Answered by the Fixed Deposits assistant. You're still with Loans." |
| **Just say which team can help** (`off`) | The refusal only, as before |

- **Only to departments the person may use** (the same list they can pick from). Otherwise they get the
  refusal plus "(You don't have access to the Fixed Deposits assistant; ask your admin.)", no button, and
  `route_to` for that department is refused (403) even if sent by hand.
- The routed question is answered with **that department's** meanings, data limits and documents, as if asked
  there. Nothing from the person's own conversation is passed across, and the routed answer doesn't become
  context for their own department's follow-ups. Their own department stays selected.
- Routed answers stay in the chat they were asked from, are saved with `routed_from`, and show as
  "↪ from Loans" in Conversations ("Routed in" per department). Routing never happens twice for one question.
- API: `POST /departments/ask {question, route_to}`, `POST /departments/{id}/try {question, route_to}`,
  `PUT /departments/settings {routing_mode: suggest | auto | off}`.
- Whole-business roles now only accept real access levels (admin, management, compliance, analyst); a typo is
  refused instead of locking admins out.
- Tests: `tests/test_routing.py`.


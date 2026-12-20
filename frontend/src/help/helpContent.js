/**
 * helpContent.js — the in-app Help centre: one entry per page, every tab, option and button explained.
 * `path` ties an entry to a page, so the "❓ Help" button opens the right entry. Keep it in step with the pages.
 */

export const GROUPS = ['Getting started', 'ETL', 'AI Team', 'Exchange & Migration', 'Analytics & BI', 'Agents',
  'Monitoring', 'Settings']

export const HELP = [
  // ───────────────────────────────────────────────────────── Getting started
  {
    id: 'overview', group: 'Getting started', title: 'What is AIBridge?', icon: '🚀',
    summary: 'AIBridge turns plain English into data pipelines, answers business questions from your data, and keeps sensitive data protected.',
    sections: [
      { name: 'The three big jobs', items: [
        ['Build pipelines', 'Connectors → ETL Agent → Pipelines. AI designs the warehouse model, writes the SQL and loads the data. You approve each step.'],
        ['Answer questions', 'Ask AIBridge: people ask in plain English and a department assistant answers from the approved data and policy documents only.'],
        ['Govern data', 'Data Governance: masking and encryption of sensitive columns, a data dictionary, departments and the business knowledge the AI uses.'],
      ] },
      { name: 'The AI team (agents)', items: [
        ['Sarah', 'Data analyst: turns a question into SQL and runs it.'],
        ['Quinn', 'Quality checker: reviews Sarah\'s query and the result before anyone sees it.'],
        ['Maya', 'Writer: turns the checked result into a short, plain answer.'],
        ['Marcus, Dev ETL, Monitor, Test, Dev, QA, Sales', 'Other agents for building pipelines, watching runs and testing. See Mission Control.'],
      ] },
      { name: 'Who can do what', items: [
        ['Admin', 'Sets everything up: connectors, pipelines, departments, people. Sees confidential values.'],
        ['Developer', 'Builds the data work: Connectors, ETL Agent, Exchange, Migration (Plug & Play), Pipelines, Scheduler, Logs. Sensitive values stay masked.'],
        ['Management', 'Can ask about the whole business when the Departments tab allows management.'],
        ['Compliance', 'Can audit (reveal log) and ask across the business when allowed.'],
        ['Analyst', 'Asks questions only in the departments they are given.'],
      ] },
    ],
    tips: ['New here? Start with Settings → Team to add your people, then Data Governance → Departments to load the sample bank.'],
  },
  {
    id: 'signin', group: 'Getting started', title: 'Signing in and creating an account', icon: '🔐', path: '/login',
    summary: 'Sign in with your email and password, or create an account.',
    sections: [
      { name: 'Sign-in page', items: [
        ['Sign in', 'Opens your business. A wrong password shows "Invalid email or password".'],
        ['Sign up', 'Switches to Create account (name, email, password of 8+ characters).'],
        ['Invite-only (the default)', 'Only emails an admin invited (Settings → Team → Invite) can sign up. Anyone else is told to ask their company admin. The very first account on a new install is always allowed, to set it up.'],
        ['Invited by your company?', 'Sign up with the exact email your admin invited. You join their business with the access they chose: never more, never admin unless they chose it.'],
        ['Open sign-up (for trials)', 'If the server has AIBRIDGE_SIGNUP=open, anyone can sign up, but people who were not invited get their own empty sandbox (they are admin only there and cannot see any other business). They pick what to try first: the demo bank, building pipelines, loading files, or asking their own database.'],
        ['"Your access has been turned off"', 'An admin turned your access off on the Team page. Ask them to turn it back on.'],
        ['Temporary password', 'If your admin added you, they gave you a one-time password. Sign in with it, then change it on Settings → Team (My account).'],
      ] },
    ],
  },

  // ───────────────────────────────────────────────────────── ETL
  {
    id: 'dashboard', group: 'ETL', title: 'Dashboard', icon: '🏠', path: '/',
    summary: 'A summary of your business data and pipelines, with shortcuts.',
    sections: [
      { name: 'Charts', items: [
        ['Monthly Revenue, Sales by Category, Payment Methods, Top 5 Customers', 'Example charts from your warehouse (or the demo e-commerce data).'],
      ] },
      { name: 'Buttons', items: [
        ['+ Run ETL Agent / Run ETL Agent →', 'Opens the ETL Agent to build a new pipeline.'],
        ['📊 Analytics / Explore →', 'Opens BI / Analytics to ask questions and make charts.'],
        ['Go to Pipelines → / View all runs →', 'Opens your saved pipelines and their run history.'],
      ] },
    ],
  },
  {
    id: 'etl-agent', group: 'ETL', title: 'ETL Agent', icon: '⚙️', path: '/agent',
    summary: 'Build a pipeline: pick source tables, let AI design the warehouse model and SQL, approve, then save and run.',
    sections: [
      { name: 'Step 1: choose source tables', items: [
        ['Source / target connector', 'Where the data comes from and which warehouse it goes to (set up on Connectors).'],
        ['🔄 Refresh', 'Reloads the table list from the source.'],
        ['AI designs model', 'AI picks the tables that matter (✅ Recommended, ⚠️ Optional, ❌ Excluded).'],
        ['Skip — select manually / Select all tables manually', 'Pick the tables yourself instead.'],
        ['Select all / Clear all', 'Tick or untick every table. Inside a table, Select all / Clear picks its columns.'],
        ['Search tables and columns…', 'Filters the list. ✕ clears the search.'],
        ['Re-run AI selection', 'Asks AI to choose again.'],
        ['✓ Use selected tables', 'Moves on with your choice.'],
        ['Load e-commerce demo', 'Fills in a sample shop so you can try everything without your own data.'],
        ['Advanced (staging / warehouse schema)', 'Schema names for the staging and final tables, e.g. staging and warehouse.'],
      ] },
      { name: 'Step 2: approve the model (human in the loop)', items: [
        ['✓ Approve — continue to SQL', 'Accepts the facts and dimensions AI designed.'],
        ['✗ Reject — regenerate', 'Asks AI for a new design.'],
        ['SCD Type 1 / 2 / 3', 'How a dimension keeps history: 1 = overwrite, 2 = keep every version with dates, 3 = keep the previous value in a column.'],
      ] },
      { name: 'Step 3: approve the SQL', items: [
        ['Script list', 'Each generated script (staging, dimension load, fact load). Click one to view; ✎ edits it.'],
        ['🔍 Search scripts…', 'Finds a script by name.'],
        ['✓ Approve all SQL — proceed to save', 'Accepts every script.'],
        ['✗ Reject — regenerate SQL', 'Asks AI to write the SQL again.'],
      ] },
      { name: 'Step 4: save and run', items: [
        ['Save pipeline', 'Saves everything under a name so it appears on Pipelines.'],
        ['Status: ⚙️ Running / ✓ Completed / ✗ Failed / 🛑 Stopping… / ⏹ Stopped', 'Where the run is.'],
        ['Retry', 'Runs the failed step again (the Recovery Agent may already have fixed it).'],
        ['Cancel', 'Stops the run.'],
        ['Run another pipeline', 'Starts again from step 1.'],
        ['View warehouse →', 'Opens Connectors to look at the loaded tables.'],
      ] },
    ],
  },
  {
    id: 'source-target', group: 'ETL', title: 'Source to Target', icon: '↔️', path: '/source-target',
    summary: 'Data lineage: which source tables feed which warehouse tables.',
    sections: [{ name: 'On this page', items: [
      ['Pipeline list', 'Pick a pipeline to see its lineage.'],
      ['Table type labels', 'master, transaction, reference (source side); fact, dimension (warehouse side).'],
    ] }],
  },
  {
    id: 'model', group: 'ETL', title: 'Data Model', icon: '🧩', path: '/model',
    summary: 'The star schema of a pipeline: facts, dimensions and how they join.',
    sections: [{ name: 'On this page', items: [
      ['Pipeline list', 'Pick the pipeline whose model to show.'],
      ['Boxes', 'One per table. Drag to move. Fact tables sit in the middle, dimensions around them.'],
      ['Lines (N : 1)', 'How tables join: many fact rows to one dimension row. Click a line for the join columns; ✕ Close hides it.'],
      ['Primary Key / Foreign Key / Natural Key / Measure / SCD Type', 'Column markers: the row\'s id, a link to another table, the business id, a number to add up, and how history is kept.'],
    ] }],
  },
  {
    id: 'mapping', group: 'ETL', title: 'ETL Mapping', icon: '🗺', path: '/mapping',
    summary: 'Column by column: which source column fills which target column, and how it is transformed.',
    sections: [{ name: 'On this page', items: [
      ['Pipeline list', 'Pick the pipeline.'],
      ['Required', 'Marks a column as must-have, so Data Quality checks it is never empty (NOT NULL).'],
    ] }],
  },
  {
    id: 'sql', group: 'ETL', title: 'SQL Scripts', icon: '📜', path: '/sql',
    summary: 'The generated staging, dimension-load and fact-load scripts.',
    sections: [{ name: 'On this page', items: [
      ['Pipeline list', 'Pick the pipeline.'],
      ['↓ Download all / ↓ Download all scripts', 'Saves every script as files, e.g. to hand to a DBA.'],
    ] }],
  },
  {
    id: 'evolution', group: 'ETL', title: 'Schema Evolution', icon: '🌱', path: '/evolution',
    summary: 'Add a new column to an existing pipeline; AI works out the impact and the backfill SQL.',
    sections: [{ name: 'On this page', items: [
      ['Pipeline list', 'Pick the pipeline to change.'],
      ['New column (e.g. brand)', 'The column to add.'],
      ['Tabs', 'Impact analysis, the change SQL and the backfill SQL.'],
      ['Copy SQL', 'Copies the SQL to run or review.'],
    ] }],
  },
  {
    id: 'pipelines', group: 'ETL', title: 'Pipelines', icon: '🔁', path: '/pipelines',
    summary: 'Every saved pipeline: run it, edit it, keep versions, export it.',
    sections: [{ name: 'Buttons on each pipeline', items: [
      ['▶ Run', 'Runs the pipeline now.'],
      ['🔄 Refresh', 'Reloads selected tables (Select all / Clear all to choose).'],
      ['🤖 Re-run AI', 'Asks AI to redesign the pipeline from the current source.'],
      ['✎ SQL', 'Opens the SQL editor for its scripts.'],
      ['🗺 Mappings', 'Column mappings. Generate an AI transform for a column (e.g. "convert to uppercase and trim spaces"), then ✓ Accept or ✕ Dismiss. Save a mapping version by name, Load an older one, Activate the one to use.'],
      ['🕐 Versions', 'Every saved version with its notes. Compare two versions side by side.'],
      ['📜 Logs', 'Opens this pipeline\'s run history.'],
      ['🗑 Delete', 'Deletes the pipeline after you confirm. Cancel keeps it.'],
      ['📦 Export / Import', 'Moves pipelines between AIBridge installs as a file.'],
      ['Go to ETL Agent →', 'Shown when there are no pipelines yet.'],
    ] }],
  },

  // ───────────────────────────────────────────────────────── AI Team
  {
    id: 'mission-control', group: 'AI Team', title: 'Mission Control', icon: '🏢', path: '/mission-control',
    summary: 'Live status of the AI agents, their approvals and how they talk to each other. Only for this company\'s admins and developers (the business that owns this AIBridge), because the AI team is shared by everything on the machine.',
    sections: [{ name: 'On this page', items: [
      ['🟢 Live / 🟡 Connecting… / 🔴 Offline', 'Whether the live feed from the agent engine is connected.'],
      ['🏢 Team', 'Each agent, its status and tasks today.'],
      ['💬 Communications', 'Messages between agents (e.g. Sarah handing a query to Quinn).'],
      ['📜 Timeline', 'Everything the agents did, newest first.'],
      ['▶ Assign task', 'Give an agent a job in plain English.'],
      ['💬 Chat with', 'Talk to one agent. ← Back returns to the team.'],
      ['↻ Refresh', 'Reloads the status.'],
    ] }],
  },
  {
    id: 'office', group: 'AI Team', title: 'Virtual Office', icon: '🏢', path: '/office',
    summary: 'A visual office where you can watch the agents work. Good for demos.',
    sections: [{ name: 'On this page', items: [
      ['Agents at desks', 'Each agent shows what it is working on as it happens.'],
    ] }],
  },
  {
    id: 'governance', group: 'AI Team', title: 'Data Governance', icon: '🛡️', path: '/governance',
    summary: 'Protect sensitive data, explain your tables, set up departments, test them, review chats, and teach the AI your business.',
    sections: [
      { name: '🔒 Data Privacy tab', items: [
        ['Connector picker', 'Which database to scan.'],
        ['🔍 Scan for sensitive data', 'Finds columns like PAN, Aadhaar, phone, email and account numbers, and suggests a level and masking method.'],
        ['✓ Approve all suggestions', 'Turns masking on for every suggestion.'],
        ['Mask / Not sensitive / Turn off', 'Per column: apply masking, mark it safe, or stop masking it.'],
        ['Level: Restricted / Confidential', 'Restricted is masked for everyone. Confidential is visible to admins, masked for others.'],
        ['🔓 Reveal an encrypted value', 'Admins and compliance: paste a value starting with enc:, give a reason (10+ characters, e.g. a case number) and your password. Every reveal is logged. Hide now clears it from screen.'],
        ['Reveal audit log', 'Who revealed what, when and why.'],
        ['🔑 Encryption keys', 'Where the master key lives (on this computer, or HashiCorp Vault for production).'],
        ['↪ Move key(s) to Vault', 'Moves the business keys under the Vault master key.'],
        ['🔄 Re-wrap with the newest Vault key', 'After rotating the key in Vault, re-protects every business key with the new version.'],
        ['Destroy keys', 'Permanently deletes the keys: encrypted values can never be revealed again. Use only to delete data for good.'],
      ] },
      { name: '📖 Data Dictionary tab', items: [
        ['Filter tables…', 'Find a table.'],
        ['Edit table', 'Business name, what the table is for, and its grain ("one row per …"). Save or Cancel.'],
        ['Column meanings', 'What each column means, its type (money, flag, date…). Edit to change.'],
        ['Approve / Keep as is', 'Accept or turn down an AI-suggested meaning.'],
        ['↻ Refresh', 'Profiles the tables again.'],
        ['Why it matters', 'Sarah reads these meanings, so better descriptions give better answers.'],
      ] },
      { name: '🏢 Departments tab', items: [
        ['Load a sample business', 'Fills in a ready Bank (Loans, Fixed Deposits, Credit Cards) or Retailer to try straight away.'],
        ['+ Add department', 'New department: a name, what it owns, and a parent department (or No parent).'],
        ['✨ Draft with AI', 'Pick a data source; AI drafts departments, their tables and glossaries for you to review.'],
        ['Glossary', 'What words mean in this department, e.g. ROI in Loans = average interest rate. + Add a row, then Save glossary.'],
        ['Data scope', 'The only tables this assistant may read. Anything else is blocked, even if asked. Save data scope.'],
        ['Documents', 'Which policy documents (from Business Knowledge) this assistant may quote. Save documents.'],
        ['People in this department', 'Emails (or telegram:<chat id>) who can ask here. No one assigned means everyone can pick it. Tip: Settings → Team sets this too.'],
        ['💬 Try … live', 'Ask this department a question right here, before rolling it out.'],
        ['Roles that can use the whole business', 'Which access levels may ask across all departments at once (admin, developer, management, compliance, analyst).'],
        ['When a question belongs to another department', 'Offer a button to ask that department (default), Answer it there automatically, or Just say which team can help. Routing only goes to departments the person may use.'],
        ['Ask the assistant →', 'Opens Ask AIBridge.'],
      ] },
      { name: '🧪 Department Test tab', items: [
        ['Sample businesses', 'Ready question sets with the right answers for the bank and retailer.'],
        ['Setup (expand)', 'Shows the departments and glossary meanings the test uses.'],
        ['▶ Run N questions', 'Asks every question through the real assistants (Sarah → Quinn → Maya) and grades each answer. About 1–4 minutes a question with a local model.'],
        ['Result', 'Pass/fail per question, the meaning used, and whether out-of-scope questions were refused.'],
        ['Earlier runs…', 'Past results to compare.'],
      ] },
      { name: '💬 Conversations tab', items: [
        ['Search questions/answers, Person, department, channel', 'Filters the chat history.'],
        ['‹ Newer / Older ›', 'Pages through chats.'],
        ['Keep chats for', '90 days to 7 years, or Forever (to improve accuracy). Save applies it. Personal data in chats is masked one way.'],
        ['By department', 'How many questions each department got.'],
        ['🔎 Gaps: most-refused questions', 'Questions sent away most often. Many refusals mean people are in the wrong department, or it needs that data or document.'],
        ['Couldn\'t answer', '📄 = no policy documents yet; ⚠️ = the data didn\'t answer it.'],
        ['✏️ Questions people rephrased', 'Questions edited after the first answer: a sign the first answer missed.'],
        ['Slowest answers', 'Where to look for speed problems.'],
      ] },
      { name: '🧠 Business Knowledge & Specialists tab', items: [
        ['1 · Sources: 📄 Upload a document', 'PDF, Word, text or CSV policy documents the assistants may quote.'],
        ['🌐 Company website → Read', 'Reads the client\'s website pages as background knowledge.'],
        ['2 · KPI definitions', 'Name (e.g. Loss ratio), formula in your words, unit, target and alert level. Save KPI; ✕ removes one.'],
        ['3 · Specialist agents for this client', 'AI proposes specialists (e.g. a claims analyst) for this business; you approve before they run.'],
      ] },
    ],
  },
  {
    id: 'assistant', group: 'AI Team', title: 'Ask AIBridge', icon: '💬', path: '/assistant',
    summary: 'Ask business questions in plain English. Your department\'s assistant answers from its approved data and documents only.',
    sections: [{ name: 'On this page', items: [
      ['Department picker', 'Choose which department you are asking (only the ones you may use). Whole business appears if your access level allows it.'],
      ['Ask box', 'Type a question, e.g. "What is the ROI?". Short follow-ups like "and for cars?" use your last few questions in the same department.'],
      ['＋ New chat', 'Starts fresh, so earlier questions are not used as context.'],
      ['Answer details', 'The meaning used (from the glossary), and the document quoted, if any.'],
      ['"↪ answered by …" / a button to another department', 'The question belonged to another department. Depending on the setting, it was answered there, or you can click to ask there.'],
      ['✎ Edit question', 'Fix a question and ask again. The old answer is marked as replaced.'],
      ['👍 / 👎', 'Rate the answer. After 👎 you can say what was wrong (optional), then Send or Skip.'],
      ['"Not my department"', 'The assistant refuses questions outside its department instead of guessing.'],
    ] }],
  },

  // ───────────────────────────────────────────────────────── Exchange & Migration
  {
    id: 'exchange', group: 'Exchange & Migration', title: 'Exchange Agent', icon: '🔄', path: '/exchange',
    summary: 'Load files into any database, with column mapping, load order and scheduling.',
    sections: [{ name: 'On this page', items: [
      ['Upload files (CSV / Excel)', 'Add one or more files. ↑ / ↓ set the load order; ✕ removes a file.'],
      ['Preview', 'Shows a file\'s rows (Sample 100 rows or All rows).'],
      ['Requirements', 'Per file or global, in plain English (e.g. "trim names, skip test rows").'],
      ['Template: Clean & Load / Build Warehouse / CRM Analytics / 1:1 Load', 'Ready starting points for common jobs.'],
      ['Load type: Full Load / Incremental / Upsert', 'Replace everything, add only new rows, or update-or-insert by key.'],
      ['Column mapping: Include All / Exclude All / ✎ Edit / Apply / Clear', 'Choose and transform columns.'],
      ['Target schema (e.g. exchange)', 'Where the tables are created.'],
      ['Schedule: Manual / Hourly / Daily 6AM / Weekly Mon / cron', 'When to run again. Leave cron empty for manual.'],
      ['Run', 'Loads now.'],
      ['Saved mappings: ▶ Load & Run / 🗑', 'Run a saved job again, or delete it.'],
      ['📊 Go to Analytics → / 🔌 Explore Data →', 'Next steps after loading.'],
    ] }],
  },
  {
    id: 'plug-and-play', group: 'Exchange & Migration', title: 'Plug & Play', icon: '🔌', path: '/plug-and-play',
    summary: 'Connect any database: schema is discovered automatically and you can ask questions straight away.',
    sections: [{ name: 'Three steps', items: [
      ['Connect', 'Database type (PostgreSQL, MySQL, SQL Server, Snowflake, BigQuery, Redshift), host, database, schemas. 🔌 reuses an existing connection.'],
      ['Discover', 'Tables found, typed as FACT, DIM, LOOKUP, STAGING; rows, columns and relationships.'],
      ['Explore: Ask Questions ✨', 'Ask in plain English; see SQL, a chart and an answer. 🔊 reads the answer aloud. ← Back to schema returns.'],
    ] }],
  },

  // ───────────────────────────────────────────────────────── Analytics
  {
    id: 'analytics', group: 'Analytics & BI', title: 'BI / Analytics', icon: '📊', path: '/analytics',
    summary: 'Ask questions in plain English: AI writes the SQL, you see charts instantly, and save them as reports.',
    sections: [{ name: 'On this page', items: [
      ['Ask box → Generate', 'AI writes SQL for your question and runs it.'],
      ['Edit SQL / Run', 'Change the SQL yourself and run it again.'],
      ['Refine (e.g. only last 30 days / top 10)', 'Adjust the result in words. Each step is kept; ↩ Use this goes back to an earlier step.'],
      ['Chart type (bar, line …)', 'How the result is drawn.'],
      ['⬇ CSV / ⬇ Excel / ⬇ PDF', 'Download the result.'],
      ['Report name → Save', 'Saves it as a report. ✎ Edit reopens, rerun refreshes, ✕ deletes.'],
      ['Schedule (Daily / Weekly / Monthly / Quarterly / Half Yearly / Yearly)', 'Sends the report on a schedule (see Scheduler).'],
      ['⏹ Stop / ✕ Start over', 'Stop a running query, or clear everything.'],
    ] }],
  },
  {
    id: 'neon-bi', group: 'Analytics & BI', title: 'Neon BI', icon: '💡', path: '/neon-bi',
    summary: 'A chat-style BI view: ask your warehouse anything and get an answer with a chart.',
    sections: [{ name: 'On this page', items: [
      ['Ask your warehouse anything…', 'Type a question. Suggested questions fill the box when clicked.'],
    ] }],
  },
  {
    id: 'quality', group: 'Analytics & BI', title: 'Data Quality', icon: '✅', path: '/quality',
    summary: 'Quality scores before loading, check results, and the audit log of quarantined records.',
    sections: [{ name: 'On this page', items: [
      ['Pipeline list', 'Pick a pipeline.'],
      ['Run quality check', 'Runs Null Checks, Duplicate Checks and Business Rules on its data.'],
      ['📊 Overview / 📊 View Report', 'Scores per check and per column.'],
      ['Audit log', 'Records held back (Null Value, Duplicate, Rule Violation, Load Failure). Filter by type; 🔄 Refresh reloads.'],
    ] }],
  },

  // ───────────────────────────────────────────────────────── Agents
  {
    id: 'approvals', group: 'Agents', title: 'Approvals (HIL)', icon: '✋', path: '/approvals',
    summary: 'Human in the loop: review and approve what the AI wants to do before it happens. Only this company\'s admins and developers can see or decide approvals, and each business only sees its own.',
    sections: [{ name: 'On this page', items: [
      ['Pending / history', 'Waiting approvals, and everything decided before.'],
      ['Open an item', 'See exactly what the AI proposes. Approve or reject. Close returns to the list.'],
    ] }],
  },
  {
    id: 'recovery', group: 'Agents', title: 'Recovery Agent', icon: '🩹', path: '/recovery-logs',
    summary: 'Every pipeline error the Recovery Agent fixed by itself.',
    sections: [{ name: 'On this page', items: [
      ['Log list', 'Error, the fix applied and the result. Click one for details; Close returns.'],
    ] }],
  },
  {
    id: 'scheduler', group: 'Agents', title: 'Scheduler', icon: '⏰', path: '/scheduler',
    summary: 'Run pipelines and reports automatically.',
    sections: [{ name: 'On this page', items: [
      ['Total / Scheduled Pipelines / Scheduled Reports', 'How much is automated.'],
      ['⏰ Set Schedule', 'Every hour, Daily, Weekly, Monthly, Quarterly, Half Yearly, Yearly or Manual only. Pick the day and time, then save. Cancel discards.'],
      ['Run now', 'Runs it immediately, outside the schedule.'],
      ['Remove schedule', 'Back to manual only.'],
    ] }],
  },

  // ───────────────────────────────────────────────────────── Monitoring
  {
    id: 'logs', group: 'Monitoring', title: 'Pipeline Logs', icon: '📜', path: '/logs',
    summary: 'Run history, errors and Recovery Agent activity for every pipeline run.',
    sections: [{ name: 'On this page', items: [
      ['🔍 Search by pipeline name…', 'Find runs.'],
      ['Filters: ✓ Success / ✗ Failed / ⚠ Partial / ⏳ Running', 'Show only those runs.'],
      ['Open a run', 'Full log. 📋 Copy, ⬇ Download, ✕ Close.'],
      ['🔄 Refresh now', 'Reloads (it also refreshes by itself).'],
    ] }],
  },
  {
    id: 'cost', group: 'Monitoring', title: 'AI Costs', icon: '💲', path: '/cost',
    summary: 'Tokens and spend for AI calls in pipelines, peak and off-peak.',
    sections: [{ name: 'On this page', items: [
      ['Days (7 / 30 / 90)', 'Period to show.'],
      ['📊 Overview', 'Spend by kind: schema design, SQL generation, full runs, NL-to-SQL.'],
      ['📋 Call Log', 'Each call with provider, tokens and cost.'],
      ['💲 Pricing', 'The prices used to work out cost.'],
    ] }],
  },
  {
    id: 'observability', group: 'Monitoring', title: 'AI Observability', icon: '📡', path: '/observability',
    summary: 'How the department assistants are used, how well they answer, what they cost, and what the guardrails stopped.',
    sections: [{ name: 'Tabs', items: [
      ['📊 Overview', 'Questions, people, answer rate, refusals, 👍/👎 and cost for the period.'],
      ['✅ Quality', 'Answered vs refused vs failed, by department; which answers got 👎 and why.'],
      ['❓ Most-asked', 'Similar questions grouped together, so you see what people need most.'],
      ['💰 Cost & speed', 'AI calls, tokens, cost and time per agent and per department. Only sizes are logged, never the question text.'],
      ['🔍 Traces', 'One question step by step: the check, Sarah\'s SQL, Quinn\'s review, Maya\'s answer. Search questions/answers.'],
      ['🛡️ Guardrails', 'What was blocked: out-of-scope questions, tables outside a department\'s data scope, masked values.'],
      ['🔔 Alerts', 'Rules like "👎 above N%" or "refused above N%" over at least some questions. Save rules; Send test sends a Telegram test; Check now checks immediately. Alerts are checked every 10 minutes and sent at most once per 6 hours each.'],
    ] }],
  },

  // ───────────────────────────────────────────────────────── Settings
  {
    id: 'connectors', group: 'Settings', title: 'Connectors', icon: '🔗', path: '/connectors',
    summary: 'Connect your databases (on-prem or cloud) or upload CSV/Excel files.',
    sections: [{ name: 'On this page', items: [
      ['Type', 'PostgreSQL, MySQL, SQL Server, Oracle, SQLite, Snowflake, BigQuery, Redshift, Azure SQL, CSV File, Excel File.'],
      ['Role', 'Source, target (warehouse) or both.'],
      ['Extract schema', 'Reads the tables and columns.'],
      ['View tables / 📋 View tables by schema', 'Tables, rows and columns; click one to preview.'],
      ['✎ Edit / Cancel edit / Delete', 'Change or remove a connection.'],
      ['🚀 Use in ETL Agent / Go to ETL Agent →', 'Build a pipeline from it.'],
      ['View My Connections', 'Your saved connections.'],
    ] }],
  },
  {
    id: 'team', group: 'Settings', title: 'Team (people & roles)', icon: '👥', path: '/team',
    summary: 'Add the people in your business, choose what they can see and which departments they can ask in.',
    sections: [
      { name: 'Adding people (admins)', items: [
        ['➕ Add person now', 'Creates their sign-in straight away and shows a one-time temporary password. Copy it and give it to them privately; AIBridge cannot show it again.'],
        ['✉️ Invite (they sign up)', 'Saves an invite. When that email uses Sign up on the sign-in page, they join your business with this access. No email is sent.'],
        ['Access level', 'Admin, Developer, Management, Compliance or Analyst (see below).'],
        ['Departments they can ask in', 'Click to tick. Same as "People in this department" on the Departments tab.'],
        ['✨ Create demo users', 'Six people for the sample bank (Loans, Fixed Deposits and Credit Cards analysts, an ETL developer, a manager, compliance), all with one password shown once. Load the Bank sample on the Departments tab first. Running it again gives them a new password.'],
      ] },
      { name: 'Managing people (admins)', items: [
        ['Edit', 'Change access level and departments, then Save changes.'],
        ['Reset password', 'Gives them a new temporary password; the old one stops working.'],
        ['Turn off access / Turn access back on', 'Stops or allows signing in, at once, without deleting anything.'],
        ['Remove from business', 'Takes away all access. Their past chats stay in the history.'],
        ['Access ends', 'When adding, inviting or editing someone: Never, 7 / 14 / 30 days, or a date. After the last day they can\'t sign in (and an open session stops). Labels show "Until 15 Jan" or "Access ended". Edit → Access never ends removes the limit.'],
        ['Showing AIBridge to a prospect', 'Make them an Analyst (or Management) in your demo business with an end date. They see Ask AIBridge, My account and Help: the answers, not how AIBridge is built.'],
        ['Waiting to sign up', 'Invites not used yet. Cancel invite removes one.'],
        ['Protections', 'The owner always stays an active admin. You can\'t turn off or remove yourself, and there is always at least one active admin.'],
      ] },
      { name: 'Access levels', items: [
        ['Admin', 'Everything: connectors, pipelines, governance, people. Sees Confidential values.'],
        ['Developer', 'For ETL developers: Connectors, ETL Agent, Exchange Agent, Plug & Play (migration), Pipelines, Data Quality, Scheduler, Logs, Mission Control and Ask AIBridge. Not: Team management, Data Governance, AI Observability or AI Provider. Sees sensitive values masked.'],
        ['Management', 'Asks in their departments, and across the whole business if allowed on the Departments tab.'],
        ['Compliance', 'Audit role: can reveal encrypted values with a reason (logged) and ask across the business if allowed.'],
        ['Analyst', 'Asks only in the departments given. Sees masked values.'],
        ['What others see', 'Developers see the building pages (above). Management, Compliance and Analysts see only Ask AIBridge, My account and Help.'],
      ] },
      { name: 'My account (everyone)', items: [
        ['Change my password', 'Current password, then the new one twice (8+ characters).'],
      ] },
    ],
  },
  {
    id: 'accounts', group: 'Settings', title: 'All accounts', icon: '👥', path: '/accounts',
    summary: 'Everyone who can sign in to this AIBridge, in every business. Only the admins of the business that owns this AIBridge (yours) see this page.',
    sections: [
      { name: 'Top boxes', items: [
        ['Accounts / Active / Turned off / Access ended / Removed', 'Counts. Click one to show only those accounts.'],
        ['Businesses', 'How many separate businesses exist on this AIBridge (yours, client companies, trial sandboxes).'],
      ] },
      { name: 'Adding', items: [
        ['➕ Person in my business', 'Adds them to your business with an access level, departments and an optional end date. Same as Settings → Team. Shows a one-time temporary password.'],
        ['🏢 New client business', 'Creates a separate business with this person as its owner and admin: their own connectors, departments and data, invisible to you and everyone else in the app. For a client company or a pilot.'],
      ] },
      { name: 'The list', items: [
        ['Search / status / business filters', 'Find accounts by name, email or business; show only one status or one business. Removed accounts are hidden unless you choose Removed.'],
        ['Business', 'Which business the person works in; "yours" marks your own. Owner of this AIBridge, Business owner or Member.'],
        ['How they joined', '⭐ Set up this AIBridge (the first account) · 🙋 Signed up on their own (only possible with open sign-up; they got their own sandbox) · ✉️ Accepted an invite · ➕ Added by an admin · ✨ Demo user · 🏢 Client business made by an admin · Signed up, moved in by an admin. "by …" shows who invited or added them. Use the filter to see one kind.'],
        ['✉️ Invited, not signed up yet', 'Every open invite in every business, who sent it and when. Cancel invites to your business on Settings → Team.'],
        ['Last sign-in', 'When they last signed in and how many times (counted from this version on).'],
        ['Move into my business', 'For someone who signed up on their own (they got a separate, empty business): choose their access level and departments, and they join your business with the same password. Their empty business is retired, not deleted. Refused if it already has connectors, departments or documents.'],
        ['Reset password', 'Gives a new temporary password, shown once; the old one stops working.'],
        ['Turn off / Turn on', 'Stops or allows signing in, at once, also for open sessions. Turning off a business owner makes their business unusable until turned on.'],
        ['Remove / Restore', 'Takes away all access. Nothing they made is deleted, so Restore brings everything back.'],
        ['Protections', 'You can\'t change your own account here, and the owner of this AIBridge is always on. Your business always keeps one active admin.'],
      ] },
      { name: 'Businesses on this AIBridge', items: [
        ['Each row', 'Business name, owner, number of people and start date. Click to see its people in the list.'],
      ] },
    ],
  },
  {
    id: 'settings', group: 'Settings', title: 'AI Provider', icon: '🤖', path: '/settings',
    summary: 'Which AI model AIBridge uses. Set by your administrator in the server settings for now.',
    sections: [{ name: 'Notes', items: [
      ['Local model', 'AIBridge can run fully on your own computer (e.g. a local model), so no data leaves the building.'],
      ['Cloud model', 'Faster answers; set the provider and key in the server settings.'],
    ] }],
  },
  {
    id: 'help', group: 'Settings', title: 'Using this Help centre', icon: '❓', path: '/help',
    summary: 'Search for any page, button or word. The ❓ Help button at the top right of every page opens the help for that page.',
    sections: [{ name: 'How to use it', items: [
      ['Search', 'Type a button name (e.g. "Reveal"), a word (e.g. "glossary") or a question.'],
      ['Groups on the left', 'The same order as the sidebar.'],
      ['Open this page →', 'Jumps to the page the help is about.'],
    ] }],
  },
]

export function helpForPath(path) {
  if (!path) return null
  return HELP.find(h => h.path === path) || HELP.find(h => h.path && h.path !== '/' && path.startsWith(h.path)) || null
}

export function searchHelp(query) {
  const words = (query || '').toLowerCase().split(/\s+/).filter(w => w.length > 1)
  if (!words.length) return []
  const hits = []
  for (const h of HELP) {
    const pageText = `${h.title} ${h.summary}`.toLowerCase()
    for (const s of h.sections) {
      for (const [name, what] of s.items) {
        const text = `${name} ${what} ${s.name}`.toLowerCase()
        const score = words.reduce((n, w) => n + (name.toLowerCase().includes(w) ? 3 : text.includes(w) ? 1 : pageText.includes(w) ? 0.5 : 0), 0)
        if (words.every(w => text.includes(w) || pageText.includes(w))) hits.push({ help: h, section: s.name, name, what, score })
      }
    }
  }
  return hits.sort((a, b) => b.score - a.score).slice(0, 40)
}

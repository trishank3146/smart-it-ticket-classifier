# Smart IT Support Ticket Classifier with AI Triage Agent

![CI](https://github.com/trishank3146/smart-it-ticket-classifier/actions/workflows/ci.yml/badge.svg)

A full stack enterprise helpdesk application. Tickets are **classified into eight categories by an ML model**, given a **priority and SLA deadline**, and **routed to the right team**. An **LLM-powered AI triage agent** uses prompting, tool use and retrieval to draft a summary, a reply and next steps, and **a human support agent approves or rejects every suggestion** before anything changes. Users log in with **role-based access** (requester, agent, admin).

**Tech stack:** Python · Flask (REST API) · React.js · MySQL · scikit-learn · LLM APIs (Anthropic, OpenAI-compatible) · JWT · Docker · GitHub Actions

![Support agent view with the AI triage assistant](docs/dashboard.png)

## Features

**AI triage agent (human-in-the-loop)**
- An agent loop with **tool use (function calling)**. The LLM decides which tools to call:
  - `classify_ticket` (the ML model)
  - `search_knowledge_base` (runbook retrieval)
  - `find_similar_tickets`
  - `get_ticket_history`

  It then returns a JSON suggestion: summary, category, priority, reply to the user, next steps and the runbooks it used.
- **Retrieval-augmented generation (RAG):** answers are grounded in 8 IT runbooks (`backend/knowledge_base/`) and past tickets, found with TF-IDF + cosine similarity, not in the model's general knowledge.
- **Structured prompting:** the system prompt defines the role and rules (cite only retrieved runbooks, never ask for passwords, security is at least High) plus a strict JSON output format.
- **Guardrails:** the answer is validated. Invalid category or priority, made-up knowledge base references, or skipping the required tools are all rejected.
- **Graceful failure:** if the LLM is down, times out, loops or answers badly, a safe rule-based fallback suggestion is used instead, and the reason is recorded.
- **Least privilege for the agent:** tools are scoped to the ticket being triaged, and the agent can't change anything itself.
- **Human approval:** suggestions are stored as *pending*. An agent can approve them (optionally editing the reply and choosing which changes to apply) or reject them with a note. Every step is written to the audit trail.
- **Evaluation:**
  - `eval_agent.py` runs the agent on a labelled set of 40 tickets and measures valid-output rate, fallback rate, required-tool compliance, category accuracy, knowledge-base hit rate and latency.
  - The dashboard also tracks the live **approval rate** of AI suggestions.
- **Providers:** Anthropic (Claude), any OpenAI-compatible API (OpenAI, Groq, or a free local model with **Ollama**), or a built-in **mock LLM** that works offline, which the tests use.

**Security: authentication and authorization**
- **JWT authentication:** tokens are signed with HS256 and expire. Passwords are stored only as salted PBKDF2 hashes.
- **Role-based access control:**

  | Role | Can do |
  |---|---|
  | requester | raise tickets, see **only their own** tickets and history |
  | agent | all tickets, update them, run the AI agent, approve or reject suggestions, reports |
  | admin | everything, plus delete tickets, retrain the model, manage roles, view metrics |

- **Least privilege:**
  - Self-registration always creates a requester.
  - Role changes take effect immediately.
  - Another user's ticket returns 404, not 403, so ticket ids can't be probed.
  - Login errors don't reveal which emails exist.
- **Input validation:** required fields, lengths, email format and allowed values are checked on the server, and every query uses parameterised SQL, which prevents SQL injection.
- **Secrets:** production refuses to start without a strong `JWT_SECRET`, and nothing secret is committed (`.env` is git-ignored).

**Observability**
- **Structured JSON logs:** one line per request with request id, route, status, duration and user, plus agent runs (tools used, model, latency, fallback reason).
- **`X-Request-ID` header:** every response carries one, so an error report can be matched to its log line.
- **Metrics:** `/api/metrics` (admin) reports request counts by route and status, average and p95 latency, and business events such as tickets created, agent runs, fallbacks, approvals and login failures. Add `?format=prometheus` for Grafana.
- **Clean errors:** unexpected errors return a clean JSON 500 with the request id. Internal details are never leaked.

**Ticket workflow**
- **ML classification:** TF-IDF + Logistic Regression, **95% test accuracy**, with live prediction while typing.
- **Priority and SLA:** keyword priority rules set an SLA deadline from the priority (Critical 4h, High 8h, Medium 24h, Low 72h). Overdue tickets are flagged, and the dashboard shows SLA compliance %.
- **Audit trail:** a `ticket_history` table (foreign key, cascade delete) records **who** changed **what** and **when**.
- **Search and filters:** by category, priority, status and overdue, with category reports.
- **Retraining:** agents' manual corrections can be used to retrain the model (admin).

**Accessibility (WCAG 2.1 AA basics)**
- **Structure:** semantic landmarks, a skip link, and headings in order.
- **Labels:** every input has a label, including visually hidden labels on filters and `aria-label` on each table control.
- **Screen readers:** errors and status messages are announced through ARIA live regions (`role="alert"` / `role="status"`).
- **Keyboard:** everything works by keyboard, with visible focus styles. Expandable rows use `aria-expanded`.
- **Colour:** all text colours meet the **4.5:1** contrast ratio (checked with a script), and colour is never the only signal (for example, overdue also shows the word "Overdue").

## Architecture

```
React.js (login, role-aware dashboard, AI approval panel)
        │  fetch /api/...  with  Authorization: Bearer <JWT>
        ▼
Flask REST API ── auth.py (JWT + roles) ── observability.py (logs, metrics)
   │        │
   │        └── agent.py ── llm.py ──► Anthropic / OpenAI-compatible / mock LLM
   │                  │
   │                  └── tools: classifier.py (ML) · retrieval.py (knowledge base + similar tickets) · history
   ▼
MySQL: users · tickets · ticket_history · ai_suggestions
```

## Database design

| Table | Purpose |
|---|---|
| `users` | name, unique email, password hash, role (ENUM) |
| `tickets` | ticket text, ML category and confidence, priority, status, team, `due_at` (SLA), `resolved_at` |
| `ticket_history` | audit trail: action, old and new value, `changed_by`, time (FK → tickets, cascade delete) |
| `ai_suggestions` | agent output, tool trace, source (LLM or fallback), model, status (pending, approved, rejected), reviewer, final reply (FK → tickets) |

See `backend/schema.sql`.

## REST API

| Method | Endpoint | Access |
|---|---|---|
| POST | `/api/auth/register` · `/api/auth/login` | public |
| GET | `/api/auth/me` | logged in |
| POST | `/api/classify` | logged in |
| POST / GET | `/api/tickets` | logged in (requesters see only their own) |
| GET | `/api/tickets/<id>` · `/api/tickets/<id>/history` | logged in (requesters: own only) |
| PATCH | `/api/tickets/<id>` | agent, admin |
| DELETE | `/api/tickets/<id>` | admin |
| POST | `/api/tickets/<id>/ai-triage` | agent, admin |
| GET | `/api/tickets/<id>/ai-suggestions` | agent, admin |
| POST | `/api/ai-suggestions/<id>/approve` · `/reject` | agent, admin |
| GET | `/api/reports/categories` · `/api/reports/summary` | agent, admin |
| GET | `/api/model/metrics` | logged in |
| POST | `/api/model/retrain` | admin |
| GET / PATCH | `/api/users` · `/api/users/<id>` | admin |
| GET | `/api/metrics` | admin |
| GET | `/api/health` | public |

## Training data

`backend/generate_dataset.py` creates 1,200 sample tickets from phrase templates, with noise words mixed in. After duplicates are removed, 944 are used for training and 237 for testing. The 95% accuracy is measured on those 237 test tickets. Accuracy on real company tickets has not been measured.

## Agent evaluation

```bash
cd backend
python eval_agent.py                                   # mock LLM (offline)
LLM_PROVIDER=anthropic ANTHROPIC_API_KEY=... python eval_agent.py
LLM_PROVIDER=openai OPENAI_BASE_URL=http://localhost:11434/v1 LLM_MODEL=llama3.1 python eval_agent.py   # free, local
```

The mock LLM baseline (`backend/eval/results_mock.json`, 40 labelled tickets) gives:
- 100% valid outputs
- 100% required-tool compliance
- 92.5% knowledge-base top-hit rate

The mock follows a fixed script, so this baseline checks the agent loop, tools, retrieval and guardrails. Run the same command with a real model to measure that model.

## Project structure

```
smart-it-ticket-classifier/
├── backend/
│   ├── app.py               # Flask REST API and role checks on every endpoint
│   ├── auth.py              # JWT login, password hashing, @require_auth(roles)
│   ├── agent.py             # AI triage agent: prompt, tools, loop, guardrails, fallback
│   ├── llm.py               # LLM clients: Anthropic, OpenAI-compatible, mock
│   ├── retrieval.py         # RAG: knowledge base + similar-ticket search
│   ├── knowledge_base/      # 8 IT runbooks used by the agent
│   ├── eval_agent.py        # agent evaluation harness
│   ├── observability.py     # JSON logging, request ids, metrics, error handling
│   ├── classifier.py        # ML prediction, priority rules, SLA, routing
│   ├── train_model.py, generate_dataset.py
│   ├── db.py, schema.sql, timeutil.py, wsgi.py, seed_demo.py
│   ├── tests/               # 73 pytest tests (API, auth, roles, agent, LLM clients, metrics)
│   └── Dockerfile, requirements.txt, .env.example
├── frontend/src/
│   ├── App.jsx, api.js, App.css
│   └── components/          # LoginPage, TicketForm, TicketList, TicketDetails,
│                            # AiTriagePanel, UsersPanel, CategoryReport, StatCards
├── docker-compose.yml
├── .github/workflows/ci.yml
└── docs/
```

## Run with Docker

Create a `.env` file next to `docker-compose.yml`:

```
MYSQL_ROOT_PASSWORD=choose_a_password
JWT_SECRET=a_random_string_of_at_least_32_characters
ADMIN_EMAIL=you@example.com
ADMIN_PASSWORD=choose_an_admin_password
# optional, for a real LLM:
# ANTHROPIC_API_KEY=...
```

Then run `docker compose up --build`, open **http://localhost:3000** and log in as the admin.

## Run locally

```bash
mysql -u root -p < backend/schema.sql

cd backend
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # fill in DB password, JWT_SECRET, admin login, optional LLM key
python train_model.py
python seed_demo.py         # optional demo users (password Demo@12345) and tickets
python app.py               # http://localhost:5000

cd ../frontend && npm install && npm run dev    # http://localhost:5173
```

Demo logins after `seed_demo.py`, for local use only: `admin@demo.local`, `agent@demo.local`, `asha@demo.local` (requester).

## Tests

```bash
cd backend && python -m pytest -v
```

**73 tests**, all running offline (in-memory SQLite, mock LLM). They cover:
- tickets, SLA, history and reports
- registration, login, expired and forged tokens, and every role restriction
- the agent loop, tool use, retrieval, guardrails, fallback, step limit and unknown tools
- approve and reject flows
- the Anthropic and OpenAI request formats, using simulated HTTP responses
- metrics, request ids and clean 500 errors
- the evaluation harness

GitHub Actions runs them on every push, together with the React build.

## Author

**Segu Gopi Trishank**, B.Tech Computer Science, KL University (2027)
GitHub: [trishank3146](https://github.com/trishank3146) · Email: segugopi@gmail.com

# AI IT Operations & Incident Response Agent

## Overview

AI agent that investigates software incidents, analyzes logs, identifies likely causes, and recommends fixes.

## What it does

- Ingests application logs and error reports.
- Uses Claude to identify patterns and diagnose errors.
- Searches a knowledge base for similar incidents.
- Generates troubleshooting steps.
- Creates a Jira ticket with the findings.
- Requires human approval before executing potentially destructive actions.

## Tech stack

Python, FastAPI, Claude API, LangGraph, PostgreSQL, Docker, AWS, Jira API.

## Design

See [docs/DESIGN.md](docs/DESIGN.md) for the architecture, data model, API, and roadmap.

## How analysis works

1. **Preprocessing** ([preprocess.py](backend/app/preprocess.py)):
   - Rejects binary or empty input.
   - Strips ANSI codes and control characters.
   - Redacts secrets.
   - Collapses repeated lines.
   - Trims long logs to the start, the end and the lines around errors.

   Each of these steps is reported as a warning on the incident.
2. **Lead agent** ([agents/orchestrator.py](backend/app/agents/orchestrator.py)):
   - Triages the logs with rules, at no LLM cost.
   - Runs the relevant **security**, **performance** and **database** specialists concurrently.
   - Hands their findings to the **root-cause** agent, which verifies them against the logs and writes the final diagnosis.
3. **Fallbacks:**
   - **Retries:** retryable errors (rate limits, 5xx, timeouts) are retried with backoff, behind a per-provider circuit breaker.
   - **Provider failover:** `FALLBACK_PROVIDERS=claude` lets a second provider answer when the primary fails.
   - **Output repair:** invalid structured output gets one repair attempt.
   - **Partial results:** a specialist that fails or times out marks the incident `partial` instead of `failed`. If synthesis fails, a low-confidence diagnosis is built from the specialist findings.
   - **Manual retry:** failed or partial incidents can be retried with `POST /api/v1/incidents/{id}/retry` or the **Retry analysis** button.

Providers are pluggable ([backend/app/llm/](backend/app/llm/)): **Gemini** (default, has a free tier) or **Claude** (pay as you go). Choose with `ANALYSIS_PROVIDER=gemini|claude` in `.env`. `ANALYSIS_MODE=single` makes one call per incident instead of up to four. All settings are listed in [.env.example](.env.example). The backend reads `.env` from the repo root or from `backend/`.

> **Schema changes:** an empty database is set up automatically. If the backend says an existing one is out of date, run `python -m alembic upgrade head` in `backend/`; your incidents are kept. `dev.cmd` and Docker do this for you.

Working on the repo with Claude Code: see [CLAUDE.md](CLAUDE.md) and [.claude/](.claude/) for the hooks, subagents, skills and permissions.

## Incident lifecycle

1. **Submit:** `POST /api/v1/incidents` returns `202` immediately. The analysis runs in the background; poll `GET /api/v1/incidents/{id}` until `status` is no longer `queued` or `analyzing`.
2. **Deduplicate:** if an open incident of the same service has the same error lines (ignoring times, IDs and numbers) and was seen in the last 24 hours, it is counted as a recurrence and returned with `200`. No LLM call is made, and the new logs are not stored.
3. **Compare:** the closest earlier incidents are shown next to the diagnosis. The ones a person resolved are also given to the root-cause agent as hints.
4. **Act:** approve or reject the recommended actions, then record the ones you carried out. The app never runs anything. `GET /api/v1/actions` lists what is waiting.
5. **Resolve:** note what fixed it. That note is what similar incidents show later. Every step is kept in the incident's history.

Background jobs and the rate limit (20 submissions or retries per minute per address) live in memory, so run one API process. Analyses cut off by a restart are marked for retry.

## Measuring diagnosis quality

`backend/evals/` holds 12 synthetic incidents with known causes. From `backend/`:

```bash
python -m evals.run          # shows how many LLM calls it would make
python -m evals.run --yes    # makes them, with the configured provider
```

## Incident report format

Every analyzed incident has a `report` that follows [docs/incident_report.schema.json](docs/incident_report.schema.json): `incident_id`, `severity`, `affected_service`, `root_cause`, `recommended_actions`, a concise `log_description`, and related lines in `log_groups`. A failed analysis has no report.

| Severity | Meaning |
|---|---|
| `critical` | A service or its core function is down, data is being lost, or a security breach is in progress. |
| `high` | A major function is failing or badly degraded for many requests, without a full outage. |
| `medium` | Degradation is limited or intermittent, has a workaround, or recovers by itself. |
| `low` | No user impact; warnings or noise worth tracking. |

## Security

Protections against prompt injection, and which actions need human approval: [docs/SECURITY.md](docs/SECURITY.md).

## Quick start

On Windows, once the setup below has been done, `.\dev` starts both servers.

```bash
cd backend
python -m venv .venv && .venv/Scripts/activate   # macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"
cp ../.env.example ../.env                        # then set GOOGLE_API_KEY (free key: aistudio.google.com/apikey)
uvicorn app.main:app --reload                     # API docs at http://localhost:8000/docs
pytest                                            # tests mock the LLM — no API cost
```

Dashboard (in a second terminal):

```bash
cd frontend
npm install
npm run dev                                       # http://localhost:5173 (proxies /api to :8000)
```

Paste logs or load a sample incident, click **Analyze**, and the diagnosis appears on the right; past incidents are listed on the left.

> If the repo path contains `&` (as it does here), `npm run` fails on Windows. Run the tools directly instead, e.g. `node node_modules/vite/bin/vite.js`.

Locally the backend uses SQLite. With Docker: put `.env` in the repo root and run `docker compose up --build` (PostgreSQL + API + dashboard at http://localhost:5173).

Submit logs:

```bash
curl -X POST http://localhost:8000/api/v1/incidents \
  -H "Content-Type: application/json" \
  -d '{"service": "checkout-api", "logs": "ERROR psycopg.OperationalError: connection pool exhausted"}'
```

## Why it's valuable

Demonstrates agent orchestration, backend development, API integrations, debugging, and practical enterprise automation.



# AI IT Operations & Incident Response Agent

## Overview

Build an AI agent that investigates software incidents, analyzes logs, identifies likely causes, and recommends fixes.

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

> **Schema changes:** there are no migrations yet. If the backend says the database schema is out of date, delete `backend/incidents.db`, or run `docker compose down -v` with Docker. Both delete the stored incidents.

Working on the repo with Claude Code: see [CLAUDE.md](CLAUDE.md) and [.claude/](.claude/) for the hooks, subagents, skills and permissions.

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



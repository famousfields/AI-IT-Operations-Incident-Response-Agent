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

## Quick start

The starter implements the basic workflow: receive logs → send to an LLM → receive a diagnosis → save the result ([backend/app/workflow.py](backend/app/workflow.py)).

The analyzer is pluggable ([backend/app/analysis.py](backend/app/analysis.py)): **Gemini** (default, has a free tier) or **Claude** (pay as you go). Switch with `ANALYSIS_PROVIDER=gemini|claude` in `.env`. The backend reads `.env` from the repo root or `backend/`.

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



---
name: run-stack
description: Start (or restart) the backend API and frontend dashboard locally on Windows, working around the '&' in the repo path, and confirm both are up. Use when asked to run, start, or demo the app.
---

# Run the stack locally

The repo path contains `&` (`AI IT Operations & Incident Response Agent`), so `npm run …` fails on Windows. Always invoke the tools directly, and quote paths.

## Backend (port 8000)

Run in the background:

```bash
cd backend && .venv/Scripts/python -m uvicorn app.main:app --reload --port 8000
```

- If the dependencies are missing, first run `.venv/Scripts/python -m pip install -e ".[dev]"`.
- The backend reads `.env` from the repo root or `backend/`. **Never read or print `.env`.** If a key is missing, ask the user to set `GOOGLE_API_KEY` (Gemini, the default) or `ANTHROPIC_API_KEY` with `ANALYSIS_PROVIDER=claude`.
- **Schema error on startup** ("Database schema is out of date"): ask the user before deleting anything, because deleting wipes local incidents. Then delete `backend/incidents.db` and restart.

## Frontend (port 5173)

Run in the background:

```bash
cd frontend && node node_modules/vite/bin/vite.js
```

Vite proxies `/api` and `/health` to `:8000`.

## Check

- `curl -s http://localhost:8000/health` should return `{"status":"ok"}`.
- `curl -s -o /dev/null -w "%{http_code}" http://localhost:5173` should return `200`.
- API docs: http://localhost:8000/docs

## Docker alternative

```bash
docker compose up --build
```

This starts Postgres, the API, and the web app on :5173. After a schema change, run `docker compose down -v` first. That deletes the database volume, so confirm with the user.

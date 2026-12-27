# AI Incident Response Agent

A FastAPI service that diagnoses production incidents from logs with a hierarchy of LLM agents, plus a React dashboard. The design doc is [docs/DESIGN.md](docs/DESIGN.md).

## Architecture (request path)

```
POST /api/v1/incidents
  → preprocess.LogPreprocessor   reject binary/empty (422), strip ANSI/NUL, redact secrets,
                                 collapse repeats, trim to analysis_max_chars, collect warnings
  → agents.Orchestrator (lead)   regex triage → security / performance / database specialists
                                 (concurrent, per-specialist timeout) → root-cause synthesis
                                 (falls back to a low-confidence diagnosis built from findings)
  → llm.FallbackLLMClient        providers in order [ANALYSIS_PROVIDER, *FALLBACK_PROVIDERS]
      → ResilientLLMClient       retries retryable errors with backoff, circuit breaker,
                                 one repair call on invalid structured output
      → GeminiClient | ClaudeClient
  → workflow                     saves Incident + AgentRun rows; status analyzed|partial|failed
POST /api/v1/incidents/{id}/retry   re-runs failed/partial incidents (new attempt)
```

## Commands

The repo path contains `&`, so **`npm run` fails on Windows**. Run the tools directly.

- Backend tests: `cd backend && .venv/Scripts/python -m pytest -q`
- Backend lint and format: `cd backend && .venv/Scripts/ruff check . && .venv/Scripts/ruff format .`
- Frontend checks: `cd frontend && node node_modules/oxlint/bin/oxlint && node node_modules/typescript/bin/tsc -b && node node_modules/vite/bin/vite.js build`
- Run the stack: see the `run-stack` skill (`/run-stack`).

## Rules

- **Never read or print `.env`.** It holds API keys. A hook blocks it.
- **Tests fake every LLM.** Use `tests/fakes.py` `FakeLLM`, or the fake SDK clients in `tests/test_llm_clients.py`. No test may cost API money.
- **No Alembic yet.** `create_all` doesn't add columns to existing tables. When you add a column:
  - `check_schema()` will refuse to start against the old database;
  - tell the user to delete `backend/incidents.db` (or run `docker compose down -v`);
  - never delete it without asking.
- Gemini is the default provider (free tier). The Claude default model is `claude-haiku-5-5`.
- Recommended commands are suggestions. Nothing in the app executes them.
- Python style: ruff, line length 100, Python 3.12. No comments unless the why is non-obvious.
- Keep `frontend/src/api.ts` in sync with `backend/app/schemas.py`.

## Claude Code setup (`.claude/`)

- **Hooks:**
  - `guard.py` blocks `.env`/`.db` access and destructive git.
  - `format_python.py` runs ruff on edited backend files.
  - `stop_tests.py` runs pytest before finishing when backend Python files have changed.
- **Subagents:** `security-reviewer`, `performance-reviewer`, `database-reviewer` (read-only), and `root-cause-debugger` (fixes). These mirror the runtime agent hierarchy.
- **Skills:** `add-specialist-agent`, `run-stack`, `triage-incident`.

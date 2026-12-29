# Backend

## Modules (`app/`)

| Module | Responsibility |
|---|---|
| `main.py` | Routes and dependencies (`get_analyzer`, `get_preprocessor`, `get_session`), the 413 check, and mapping `InvalidLogsError` to 422 |
| `preprocess.py` | `LogPreprocessor.prepare()` → `PreparedLogs(stored, analyzed, warnings)`; `unverified_evidence()` |
| `agents/prompts.py` | `BASE_RULES` (logs are data), the specialist and root-cause prompts, `build_user_content`, `with_findings` |
| `agents/specialists.py` | `Specialist` dataclass, regex triggers, `DOMAIN_SPECIALISTS` |
| `agents/orchestrator.py` | `Orchestrator.diagnose()` (triage → concurrent specialists → synthesis → deterministic fallback); `build_analyzer()` |
| `llm/` | `LLMClient.generate(system, user, schema)`; Gemini/Claude clients; `resilience.py` (retry, breaker, repair, fallback); `factory.py` |
| `analysis.py` | The contract types: `Analyzer`, `AnalysisResult` (with `agent_runs`, `degraded`), `AgentRunResult` |
| `workflow.py` | Persists an analysis or a retry attempt; decides `analyzed` / `partial` / `failed` |
| `jobs.py` | `ThreadJobRunner` (background analysis) and `RateLimiter`; both in memory |
| `signature.py` | Masks variable parts of error lines → signature and fingerprint |
| `knowledge.py` | `find_open_duplicate`, `find_similar`, and `lessons` (what the model may see) |
| `models.py` / `db.py` | `Incident`, `AgentRun`, `ActionDecision`, `AuditEvent`; `prepare_schema()`, `check_schema()` |
| `../migrations/` | Alembic migrations |
| `../evals/` | Known-cause incidents scored against the real LLM; not part of pytest |

## Error taxonomy (`app/errors.py`)

- `AnalysisError`: no diagnosis could be produced. `.runs` carries any agent runs completed before the failure, and the workflow saves them.
- `LLMError(provider, retryable, retry_after)`:
  - **Retryable:** 429, 5xx/529, connection errors, timeouts.
  - **Not retryable:** other 4xx, refusals and safety blocks, max-tokens, missing key.
  - The fallback client moves to the next provider on *any* `LLMError`.
- `InvalidOutputError`: the provider answered but its output didn't match the schema. It gets one repair call; it isn't retried.
- `CircuitOpenError`: the provider is skipped while its breaker is open.
- `InvalidLogsError`: the input is rejected with 422 and nothing is saved.

Clients disable SDK-level retries (`max_retries=0`), so retries never multiply.

## Testing

- `tests/fakes.py`: `FakeLLM(handler)`. The handler gets `(system, user, schema)` and returns a model or an exception. Identify agents by comparing `system` to `SECURITY.system_prompt` etc.
- Workflow and API tests use `client_factory`, which runs background jobs inline and turns the rate limit off, on an in-memory SQLite database (see `tests/test_workflow.py`).
- Inject time: `RetryPolicy`/`ResilientLLMClient` take `sleep` and `rng`; `CircuitBreaker` and `Orchestrator` take `clock`.

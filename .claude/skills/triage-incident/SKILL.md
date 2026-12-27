---
name: triage-incident
description: Submit sample or user-provided logs to the running incident API and summarize the result (status, warnings, per-agent runs, diagnosis), optionally retrying. Use to smoke-test analysis end to end. Spends real LLM quota.
---

# Triage an incident through the running API

Prerequisite: the backend is running (see the `run-stack` skill). Each submission makes up to 4 real LLM calls: 3 specialists plus root-cause. Tell the user it spends API quota before running in a loop.

## Submit

Samples live in `frontend/src/samples.ts`: DB pool exhausted, OOM killed, Expired TLS cert, Bad config deploy. To submit one, or logs from a file, build the JSON with Python so escaping is safe:

```bash
backend/.venv/Scripts/python -c "import json,sys; print(json.dumps({'service': sys.argv[1], 'logs': open(sys.argv[2], encoding='utf-8').read()}))" checkout-api path/to/logs.txt > "$TMPDIR/incident.json"
curl -s -X POST http://localhost:8000/api/v1/incidents -H "Content-Type: application/json" --data-binary @"$TMPDIR/incident.json"
```

For a quick one-liner:

```bash
curl -s -X POST http://localhost:8000/api/v1/incidents -H "Content-Type: application/json" \
  -d '{"service":"checkout-api","logs":"2026-12-17T10:02:12Z ERROR psycopg.OperationalError: connection pool exhausted (max=20)"}'
```

## Summarize

From the JSON response, report:

- `status`: `analyzed`, `partial` (some agents failed or timed out), or `failed`; plus `error` if set.
- `warnings`: input problems (truncation, redaction, non-log text) and unverified evidence.
- `agent_runs` for the latest `attempts` value: each agent's status, provider/model, and latency. Specialists marked `skipped` didn't match the triage triggers.
- `diagnosis`: the root cause, its confidence, and the recommended steps with their risk labels. Highlight any `destructive` steps.

## Retry

For a `failed` or `partial` incident:

```bash
curl -s -X POST http://localhost:8000/api/v1/incidents/<id>/retry
```

An incident that is already `analyzed` returns 409.

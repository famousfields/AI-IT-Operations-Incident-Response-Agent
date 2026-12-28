# Protections against malicious input

Logs are untrusted: anyone who can write a log line can try to instruct the model.

| Defense | What the app does |
|---|---|
| 1. Separate instructions from data | Rules go in the system prompt. Logs and service name go in tagged blocks, and tags inside them are neutralized. |
| 2. Treat model and tool output as untrusted | Specialist findings and reports are screened before reuse or storage. Output must match the JSON schema. |
| 3. Least privilege | Models get no tools. Nothing executes commands. The API container runs as a non-root user. |
| 4. Human in the loop | A fixed policy, not the model, decides which actions need approval. |
| 5. Screening | Suspicious lines are withheld from the model (`INJECTION_MODE=isolate`) or the request is refused (`reject`). |

## Action policy

| Action | Handling |
|---|---|
| Analyze logs, generate a report, recommend a fix | Automatic |
| Read-only command | Automatic |
| Restart, deploy, roll back, change configuration, any other command | Human approval; command hidden until then |
| Delete a database, its backups or volumes; pipe a download into a shell | Prohibited; command never shown |

## Limits

- Screening and the action policy are pattern matching. A rephrased or translated attack can get through.
- Reviewer names are not authenticated. Approvals are a record, not access control.
- Action descriptions and report text are always shown, even for gated actions.
- Emails and IP addresses are not redacted.
- Docker Compose still connects to PostgreSQL as a superuser.

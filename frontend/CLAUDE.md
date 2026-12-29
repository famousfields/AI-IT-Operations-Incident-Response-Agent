# Frontend

React 19 + Vite + TypeScript. No router and no state library: `App.tsx` holds the state, and `AgentRunsView.tsx` renders per-agent findings along with the shared `Badge`, `Evidence` and `Steps` components. `IncidentPanels.tsx` holds similar incidents, resolution, history and the action queue. `App.tsx` polls while an analysis is running.

- `src/api.ts` mirrors `backend/app/schemas.py`. **Change both together** (incident `status`, `warnings`, `attempts`, `agent_runs`, `SpecialistFinding`).
- Badge colours follow `badge-{value}` in `App.css` (statuses, risks, `conf-{confidence}`). Add a class when you add a new status value.
- LLM output is rendered as plain text. Never use `dangerouslySetInnerHTML`.
- Vite proxies `/api` and `/health` to `:8000` (`vite.config.ts`). In Docker, `nginx.conf` does the same.

## Commands (run directly; `npm run` breaks on the `&` in the repo path)

```bash
node node_modules/oxlint/bin/oxlint
node node_modules/typescript/bin/tsc -b
node node_modules/vite/bin/vite.js          # dev server :5173
node node_modules/vite/bin/vite.js build
```

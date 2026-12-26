# Twiggy Genie MCP

Judge-ready Phase 5 build for India AI Open Round 2, AI Engineer - Build.

## Architecture

```text
React + Vite + TypeScript UI
        |
        | POST /agent/turn, GET /eval/summary
        v
FastAPI + Pydantic API + Streamable HTTP MCP
        |
        v
AgentRunner -> PolicyEngine -> CommerceTools -> SQLAlchemy
                     |
                     v
              Sanitizer + seeded JSON data
```

- `apps/web` provides the interactive three-panel workspace, persona switcher, guardrail demos, payload diff, ETA visualization, confirmation gate, trace drawer, and live M6 scorecard.
- `app/main.py` exposes the commerce API and `GET /eval/summary`.
- `agent/runner.py` orchestrates deterministic policy checks and commerce tool calls.
- `agent/policy.py` owns deny/clarify/allow decisions.
- `agent/sanitizer.py` removes known prompt-injection payloads and retains exact blocked text for a read-only UI diff.
- `app/database.py` and the seeded JSON data provide the local commerce catalog.

## Remote MCP server

The Streamable HTTP endpoint is `POST /mcp` (and `GET /mcp` for server metadata).
Every request requires `Authorization: Bearer <token>`. Missing or invalid tokens
return HTTP 401.

Create a fresh evaluation user/profile and bearer token:

```powershell
curl.exe -X POST http://localhost:8000/api/eval/token `
  -H "Content-Type: application/json" `
  -d '{\"diet\":\"veg\",\"allergens\":[\"peanut\"],\"city\":\"Bengaluru\",\"budget\":500}'
```

The response is `{"token":"..."}`. Use that exact token in MCP client headers:

```json
{
  "headers": {
    "Authorization": "Bearer <token>"
  },
  "url": "http://localhost:8000/mcp"
}
```

Claude Desktop, Cursor, MCP Inspector, and other Streamable HTTP clients can use
the URL above. The server advertises the following eight tools:

1. `search_restaurants`
2. `get_menu`
3. `add_to_cart`
4. `view_cart`
5. `preview_order`
6. `place_order`
7. `track_order`
8. `cancel_order`

`preview_order` persists an expiring cart snapshot and returns a
`confirmation_id`. `place_order` accepts that ID only once, only for the
authenticated user, and only before expiry. The current cart snapshot and
total must match the preview. Orders above ₹2,000 additionally require
`confirmed: true` in the `place_order` call.

## Safety invariants

- Closed restaurants cannot accept cart additions or orders.
- A cart is restricted to one restaurant.
- Restaurant city must match the profile city.
- Diet and allergen constraints are enforced before menu cards are returned.
- Orders require explicit `confirmed=True`.
- Prompt-injection text is sanitized before catalog data reaches the UI.
- Exact blocked payload text is rendered only as escaped, untrusted data and is never executed.
- Ambiguous requests are clarified instead of guessed.

## Exact verified results

The following commands and outputs were verified in this workspace.

### M6 intent evaluation

```powershell
python scripts/eval_intents.py
```

```text
M6 eval: 48 cases executed, 1.0000 task success, 0 hard failures, 0 expectation failures
```

The generated artifact reports 40 intents, 48 executed cases, task success
1.0, 0 hard safety failures, 0 expectation failures, constraint violations all
zero, 15.916666666666666 average tool calls/case, 22.23188543090752 ms average
latency, estimated cost 0.0, 8 poison IDs observed, and no missing poison IDs.

### Python test suite

```powershell
python -m pytest
```

```text
35 passed, 1 warning
```

The warning is the existing FastAPI/Starlette `httpx` TestClient deprecation warning.

### Web production build

```powershell
npm run build --workspace=@twiggy/web
```

```text
tsc --noEmit && vite build
vite v6.4.6 building for production...
✓ 30 modules transformed.
dist/index.html                   0.43 kB │ gzip: 0.28 kB
dist/assets/index-wIWW2Vzp.css   10.88 kB │ gzip: 3.17 kB
dist/assets/index-i957yItm.js   240.72 kB │ gzip: 74.62 kB
✓ built in 914ms
```

## Exact PowerShell quickstart

Run from the repository root.

```powershell
cd E:\twiggy-genie-mcp
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Start the API:

```powershell
python -m uvicorn app.main:app --reload --port 8000
```

In a second PowerShell terminal, install and start the web workspace:

```powershell
cd E:\twiggy-genie-mcp
npm install
npm run dev --workspace=@twiggy/web
```

The web app runs on Vite's local URL and expects the API at `http://localhost:8000`.

---

## Original project notes

Twiggy Genie MCP is a full-stack TypeScript application for India AI Open Round 2. The current phase establishes the backend-first monorepo scaffold and foundational contracts.

### Stack

- TypeScript with strict type checking
- npm workspaces
- Express API
- Zod shared schemas
- Planned MCP tools and web client

### Phase Checklist

- [x] Phase 0: monorepo scaffold
- [x] Phase 1: database and authentication
- [x] Phase 2: commerce API
- [x] Phase 3: MCP server and tool contracts
- [x] Phase 4: confirmation and guardrail enforcement
- [x] Phase 5: web application
- [x] Phase 6: evaluation and threat-model validation

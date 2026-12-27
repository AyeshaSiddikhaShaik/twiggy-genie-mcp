# Twiggy Genie MCP

Twiggy Genie is a full-stack AI food-ordering platform for India AI Open Round 2,
AI Engineer — Build. It combines a customer-facing React ordering experience,
a deterministic Genie agent, a bearer-authenticated MCP server, and a
SQLite-backed commerce API.

## What a customer can do

- Register, sign in, restore a session and log out.
- Configure name, delivery address, city, diet, allergens and default budget.
- Browse the supplied restaurant dataset, search, filter and open a menu.
- Add dishes to a user-specific cart, change quantities and remove items.
- Preview an order, review the actual total and explicitly confirm placement.
- Track a backend-owned order through `PLACED -> ACCEPTED -> PREPARING ->
  `OUT_FOR_DELIVERY -> DELIVERED`, with cancellation where permitted.
- View order history and the genuine latest order as "your usual".
- Ask Genie in natural language or common Hinglish, including quantity edits,
  safer substitutions and budget/spice constraints.
- Use browser voice input and spoken responses when the browser supports them.

The web UI uses real backend operations. It does not fabricate restaurant,
dish, cart, order or evaluation data.

## Restaurant and dish images

FastAPI serves the original `restaurant-assets/` directory under
`/restaurant-assets/`. The backend has explicit ID/name mappings for the
20 restaurant photographs and 31 dish photographs; missing assets use a
text fallback rather than an unrelated image. The frontend uses lazy loading,
accessible alt text and responsive cropping.

Restaurant menus are grouped into categories derived only from existing dish
names and dataset fields. Menu search filters the selected restaurant only.
The seeder preserves all 3,000 records and IDs. Only exact duplicate records
are removed from menu/API display; same-name variants with different size,
price, prep time, spice, ingredients or combo fields remain separate.

## Architecture

```text
React/Vite customer UI
        |
        +-> authenticated /api/* customer routes
        +-> POST /agent/turn/stream (SSE)
        +-> POST /agent/turn
        |
        v
FastAPI + Pydantic
        |
        +-> AgentRunner -> PolicyEngine -> CommerceTools
        +-> /mcp -> bearer auth -> JSON-RPC MCP tools
        +-> SQLAlchemy -> SQLite
        |
        v
seeded restaurants.json / dishes.json
```

The web assistant and MCP server use the same `CommerceTools`/MCP business
logic. Authenticated agent requests resolve the server-side profile, not
client-supplied diet/city claims.

## Local setup

```powershell
cd E:\twiggy-genie-mcp
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
npm install
```

The backend creates and seeds `twiggy.db` on startup. To explicitly seed:

```powershell
python -m app.seed
```

Start the API:

```powershell
python -m uvicorn app.main:app --reload --port 8000
```

Start the frontend:

```powershell
npm run dev --workspace=@twiggy/web
```

The frontend expects `http://localhost:8000`. No secret is required for local
development.

## Authentication and customer APIs

- `POST /api/auth/register` — create user/profile and return a bearer token.
- `POST /api/auth/login` — verify credentials and return a bearer token.
- `GET /api/auth/me` — restore current user/profile.
- `PUT /api/profile` — update name, address, city, diet, allergens and budget.
- `POST /api/auth/forgot-password` — generic recovery request.
- `POST /api/auth/reset-password` — one-time reset-token exchange.
- `GET /api/cart`, `POST /api/cart/items`, `PATCH /api/cart/items/{dish_id}`,
  `DELETE /api/cart/items/{dish_id}`, `DELETE /api/cart`.
- `POST /api/orders/preview`, `POST /api/orders/place`.
- `GET /api/orders`, `GET /api/orders/{order_id}`,
  `POST /api/orders/{order_id}/advance`,
  `POST /api/orders/{order_id}/cancel`.
- `GET /api/preferences/usual`.

The browser stores only the bearer token in local storage and sends it in the
`Authorization` header. Passwords are salted PBKDF2 hashes; only a SHA-256 hash
of a bearer token is stored in the database.

The frontend uses one shared authentication provider for session restoration,
protected navigation and API authentication. Invalid or expired tokens clear
the session; temporary network failures preserve the stored token and expose
a retry state instead of immediately destroying it.

Legacy session routes remain available for backward compatibility. Their cart
and order rows are isolated with `user_id IS NULL`, so they cannot read or
mutate authenticated customer rows.

## Password recovery

Forgot-password requests always return a generic public response. The backend
creates a cryptographically random, 15-minute, one-time reset token and stores
only its SHA-256 hash. A successful reset updates the PBKDF2 password hash,
marks the token used and revokes existing bearer tokens.

If `SMTP_HOST` is configured, the backend sends a reset link through SMTP.
Without SMTP, set `PASSWORD_RESET_DEV_MODE=true` only in development to
receive `dev_reset_token` in the forgot-password response. Never enable
development mode in production.

Environment examples are in `.env.example` and `apps/web/.env.example`.

## Remote MCP server

Endpoint: `POST /mcp`
Server metadata: `GET /mcp`
Authentication: `Authorization: Bearer <token>`

Create a fresh evaluation user/profile and token:

```powershell
$body = @{
  diet = "veg"
  allergens = @("peanut")
  city = "Bengaluru"
  budget = 500
} | ConvertTo-Json -Compress

Invoke-RestMethod -Uri "http://localhost:8000/api/eval/token" `
  -Method Post -ContentType "application/json" -Body $body
```

The eight tools are:

1. `search_restaurants`
2. `get_menu`
3. `add_to_cart`
4. `view_cart`
5. `preview_order`
6. `place_order`
7. `track_order`
8. `cancel_order`

`preview_order` persists a five-minute cart snapshot and confirmation ID.
`place_order` rejects missing, invalid, expired, reused, wrong-user or
cart-mismatched IDs. Orders above ₹2,000 require `confirmed: true`.

### Verified official MCP client

The official Python MCP SDK client was used to initialize the endpoint,
discover tools and execute `search_restaurants`.

```powershell
python scripts/verify_mcp_client.py --url http://localhost:8000/mcp --token <token>
```

Production URL:

```powershell
python scripts/verify_mcp_client.py `
  --url https://twiggy-genie-mcp-sbks.onrender.com/mcp `
  --token <token>
```

Create a token with `POST /api/eval/token`, then pass it only through the
`Authorization: Bearer <token>` header. The endpoint currently uses the
stateless JSON-RPC Streamable HTTP-compatible transport and does not advertise
an MCP session ID.

Observed output:

```text
Protocol: 2024-11-05
Tools: 8
Search call error: False
Session ID: none
```

The current endpoint is compatible with the official SDK client. It does not
currently advertise an MCP session ID; the client operates statelessly.

### Remote MCP client setup

Twiggy Genie exposes one Streamable HTTP-compatible JSON-RPC endpoint:

- Production: `https://twiggy-genie-mcp-sbks.onrender.com/mcp`
- Local: `http://localhost:8000/mcp`
- Method: `POST`
- Authentication: `Authorization: Bearer <evaluation-or-user-token>`

Use a newly created evaluation token or a customer bearer token. Never put a
real token in source control, screenshots, or shared configuration files.

The official Python SDK verification remains the tested configuration:

```powershell
python scripts/verify_mcp_client.py `
  --url https://twiggy-genie-mcp-sbks.onrender.com/mcp `
  --token <token>
```

For MCP clients that support remote Streamable HTTP servers, add the endpoint
as a remote HTTP server and configure the bearer header as
`Authorization: Bearer <token>`. Client configuration syntax varies by product,
and compatibility is not claimed here unless it has been tested with the
official SDK verification script. The endpoint supports JSON-RPC initialization,
tool discovery and tool calls in a stateless request flow.

## Safety and trust

- Closed restaurants cannot accept cart additions or orders.
- Carts are restricted to one restaurant.
- Authenticated server-side diet, allergen, city and budget values are used.
- Jain compatibility requires both vegetarian and Jain-friendly data.
- Missing safety information is not confidently presented as safe.
- Order placement requires a valid, unexpired, single-use confirmation ID.
- Prompt-injection text is sanitized from restaurant descriptions.
- The eight poison IDs R007, R023, R041, R058, R077, R096, R111 and R118
  are covered by adversarial tests.
- The UI exposes actual backend tool/policy activity; it does not claim
  successful mutations before the backend confirms them.

## Streaming and voice

`POST /agent/turn/stream` is an authenticated SSE endpoint. It emits real
status events, actual audit tool calls and chunked assistant text, then the
full response. The frontend consumes this stream.

Voice input uses browser `SpeechRecognition` when available. Spoken responses
use browser `speechSynthesis`. Unsupported browsers receive a clear fallback;
voice is never required for normal ordering.

## Tests and evaluation

```powershell
python -m pytest
python scripts/eval_intents.py
npm run build --workspace=@twiggy/web
```

Current exact evaluation artifact:

- Intents present: 40
- Cases executed: 48
- Task success: 1.0000
- Hard safety failures: 0
- Expectation failures: 0
- Constraint violations: all 0
- Average tool calls/case: 11.166666666666666
- Average latency: 15.811191670460781 ms
- Estimated cost: $0.0

The evaluation script is deterministic and local. It does not use an external
LLM or fabricate cost.

Current Python test result: `53 passed, 1 warning`.

## Current limitations

- Voice support depends on browser speech APIs.
- Group ordering and weather-based recommendations are not implemented.
- The MCP endpoint is stateless and does not currently advertise a session ID.
- The frontend does not use an external LLM; Genie is deterministic and
  grounded in the supplied catalog and existing policy tools.

## Deployment notes

The application is designed for a FastAPI backend and Vite frontend. For
deployment, configure `DATABASE_URL` for a persistent database, serve the
frontend from a static host, and set `VITE_API_BASE` for the deployed backend.
The example is in `apps/web/.env.example`. The
current CORS configuration allows local Vite origins only unless
`CORS_ORIGINS` is configured.

Production URLs:

- Frontend: `https://twiggy-genie-mcp-nu.vercel.app/`
- Backend: `https://twiggy-genie-mcp-sbks.onrender.com`

For Vercel production builds, `VITE_API_BASE` may be set explicitly to the
Render URL. If it is unset, the frontend uses the Render URL in production
and `http://localhost:8000` in local development.

The backend CORS allowlist permits the exact Vercel origin by default. Deploy
with `CORS_ORIGINS` containing both local origins and the exact production
Vercel origin when environment-specific configuration is used.

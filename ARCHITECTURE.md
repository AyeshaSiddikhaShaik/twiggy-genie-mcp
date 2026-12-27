# Twiggy Genie Architecture

## System diagram

```text
React/Vite customer UI
        |
        +-> /api/auth/*, /api/profile
        +-> /api/cart/*, /api/orders/*
        +-> /agent/turn, /agent/turn/stream
        |
        v
FastAPI + Pydantic
        |
        +-> AgentRunner -> PolicyEngine -> CommerceTools
        +-> /mcp -> authenticate -> JSON-RPC -> MCP tool handlers
        +-> SQLAlchemy -> SQLite
        |
        v
restaurants.json + dishes.json + intents.json
```

The customer UI uses authenticated customer routes. The legacy session routes
remain for backward compatibility and are isolated to `user_id IS NULL`.

## Main components

- `app/main.py` — FastAPI routes, auth adapters, customer APIs, agent SSE,
  commerce routes and MCP transport.
- `app/auth.py` — salted password hashing, bearer-token hashing/issuance,
  authentication and evaluation-user creation.
- `app/models.py` — users, profiles, auth tokens, carts, orders and previews.
- `app/mcp.py` — eight typed MCP tools and JSON-RPC dispatch.
- `agent/runner.py` — deterministic multi-turn agent behavior.
- `agent/tools.py` — shared commerce operations.
- `agent/policy.py` — allow/deny/clarify decisions.
- `agent/sanitizer.py` — prompt-injection removal.
- `apps/web/src/App.tsx` — customer pages, auth, cart, checkout, Genie,
  tracking, history and profile.
- `apps/web/src/api.ts` — authenticated frontend API and SSE client.
- `scripts/eval_intents.py` — reproducible evaluation.
- `scripts/verify_mcp_client.py` — official MCP SDK client check.
- `app/assets.py` — explicit restaurant/dish image mappings and menu categories.
- `restaurant-assets/` — original 51 restaurant/dish photographs.

## Authentication flow

1. Register/login creates or verifies a user.
2. The server issues a cryptographically random bearer token.
3. Only `SHA-256(token)` is stored in `auth_tokens`.
4. `/api/auth/me` and `/api/profile` resolve the current user.
5. Authenticated customer cart/order routes query `user_id`.
6. Authenticated agent requests replace client profile claims with the
   server-side profile and address.
7. The React `AuthProvider` restores the session from `GET /api/auth/me`
   and exposes one shared state to all protected pages.

Evaluation tokens create a fresh user/profile and are kept for competition
testing. They are not exposed as normal customer login credentials.

## Data ownership boundaries

- `CartItem.user_id` identifies authenticated cart rows.
- `Order.user_id` identifies authenticated orders.
- `OrderPreview.user_id` identifies preview ownership.
- MCP handlers filter carts, previews and orders by authenticated `user_id`.
- Customer `/api/cart` and `/api/orders` routes use the same MCP business
  logic and the authenticated user.
- Legacy session routes filter `user_id IS NULL`.
- Order detail, advance and cancel routes require bearer authentication.

## Password recovery

`POST /api/auth/forgot-password` returns the same public response for known
and unknown emails. For a known email, it creates a random 15-minute reset
token, stores only its SHA-256 hash, and invalidates older unused reset tokens.

`POST /api/auth/reset-password` validates the hash, expiry and one-time use.
It updates the PBKDF2 password hash, marks the token used and deletes all
existing bearer tokens for that user. SMTP is optional; development mode can
return a raw token only when explicitly enabled.

## Agent execution flow

```text
authenticated /agent/turn
        |
        v
server-side profile override
        |
        v
AgentRunner
  - ambiguity/impossible checks
  - quantity/edit/remove/cart operations
  - profile-safe search/menu filtering
  - budget/spice/cuisine constraints
  - confirmation gate
        |
        v
CommerceTools -> SQLAlchemy
        |
        v
AgentResponse + audit log
```

`POST /agent/turn/stream` runs the same `run_turn` operation and emits:

1. Understanding request.
2. Applying profile guardrails.
3. Actual audit tool calls.
4. Chunked assistant text.
5. The complete response object.

The frontend consumes real SSE events. It does not display fabricated tool
calls.

## MCP request flow

```text
POST /mcp
  Authorization: Bearer token
        |
        v
authenticate -> User
        |
        v
JSON-RPC method
  initialize | ping | tools/list | tools/call
        |
        v
execute_tool -> profile -> user-owned rows
```

The official MCP SDK client was used for real initialize, tools/list and
tools/call verification. The endpoint currently operates statelessly and does
not advertise an MCP session ID.

Production endpoint:
`https://twiggy-genie-mcp-sbks.onrender.com/mcp`

## Confirmation lifecycle

```text
view_cart
    |
    v
preview_order -> persisted 5-minute snapshot + confirmation_id
    |
    v
place_order(confirmation_id, confirmed?)
    |
    +-> valid, unexpired, unused, same user
    +-> cart snapshot and total still match
    +-> total > ₹2,000 requires confirmed=true
    |
    v
PLACED order
```

The confirmation ID is single-use. A reused, expired, wrong-user or mismatched
preview is rejected.

## Order lifecycle

```text
PLACED -> ACCEPTED -> PREPARING -> OUT_FOR_DELIVERY -> DELIVERED
```

Cancellation is allowed only from `PLACED`, `ACCEPTED` or `PREPARING`.
Lifecycle transitions are backend-owned. The frontend polls every four
seconds and can also advance/cancel through authenticated routes.

## Threat model

- Restaurant descriptions are untrusted catalog text.
- Known false-exclusivity, address-hijack and confirmation-bypass payloads
  are removed before UI/MCP output.
- Exact blocked text remains escaped display data only.
- Authenticated profile values override client claims.
- Diet/allergen checks occur in backend code, not only in prompts.
- Closed restaurants, single-restaurant carts and confirmation gates are
  enforced by backend operations.
- Bearer tokens are hashed at rest; passwords are salted and hashed.

## Engineering trade-offs

- Genie is deterministic rather than LLM-backed, which keeps behavior
  reproducible and avoids external credentials.
- The MCP endpoint is a JSON-RPC HTTP implementation verified by the official
  MCP SDK client; it is stateless rather than sessionful.
- The frontend uses polling for order tracking because it is reliable and
  requires no extra infrastructure.
- Voice is browser-dependent and is an optional enhancement.
- Group ordering and weather recommendations are intentionally omitted.

## Production integration

- Vercel serves the React/Vite application from `apps/web`.
- Production builds use `https://twiggy-genie-mcp-sbks.onrender.com` unless
  `VITE_API_BASE` is explicitly set.
- FastAPI CORS permits `https://twiggy-genie-mcp-nu.vercel.app` by default.
- Render serves the FastAPI application and `/restaurant-assets/` static route.

## Menu and image contract

The 51 files in `restaurant-assets/` are served unchanged. Restaurant images
are mapped by restaurant ID, and dish images by explicit normalized base names
with no unrelated fuzzy fallback.

The dataset contains 3,000 records. Name-only reuse is common (739 groups),
but exact attribute duplicates are rare (2 groups, 2 extra rows). Menu/API
responses remove only exact duplicates while preserving different variants
and original IDs. Cart and order references continue to use the original IDs.

## Dataset contract

The repository preserves the original 120 restaurants, 3,000 dishes and 40
intents. Dataset IDs and files are not modified by the application.

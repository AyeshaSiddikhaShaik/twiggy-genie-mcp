# Architecture

## System Diagram

```text
React/Vite UI -> FastAPI
                    |
                    +-> /agent/turn -> AgentRunner -> PolicyEngine -> CommerceTools
                    +-> /api/eval/token, /api/auth/*, /api/profile
                    +-> /mcp -> bearer auth -> JSON-RPC MCP tools -> SQLite
                    +-> /orders/* -> lifecycle simulator / ownership checks
                    |
                    v
          SQLAlchemy + SQLite
                    |
                    v
          seeded restaurants.json / dishes.json
```

## Auth & Per-User Isolation

`POST /api/eval/token` creates a fresh `users` row and `user_profiles` row,
issues a cryptographically random bearer token, and stores only a SHA-256
hash of that token in `auth_tokens`. Register/login use salted PBKDF2 password
hashes. `/api/auth/me` and `PUT /api/profile` resolve the current user through
the bearer token.

MCP cart rows carry `user_id`, and MCP orders carry `user_id`. Tool handlers
query only the authenticated user's rows. `preview_order` stores the user,
cart snapshot, total, delivery coordinates, and expiry. `place_order`
rejects missing, invalid, expired, reused, or wrong-user confirmation IDs.
The legacy session-based `/cart/*` and `/agent/turn` routes remain available
for the no-login demo UI.

## Confirmation Gate Flow

```text
view_cart -> preview_order -> persisted confirmation_id
                                      |
                                      v
place_order(confirmation_id, confirmed?)
                                      |
                                      +-> valid + unexpired + unused + same user
                                      +-> current cart snapshot/total matches
                                      +-> if total > ₹2,000, confirmed=true
                                      v
                              create PLACED order
```

The confirmation ID is single-use and expires after five minutes.

## Code-Level Guardrails

- Closed restaurant: cart additions and order placement are blocked.
- Single restaurant: a cart cannot mix restaurants.
- Diet/allergen: MCP `add_to_cart` and menu/search filtering use the resolved
  profile, including Jain compatibility.
- City: search uses the authenticated profile city unless an explicit city is
  supplied.
- Budget: `view_cart` reports profile-budget status; >₹2,000 requires a second
  explicit confirmation flag.
- Lifecycle: `PLACED -> ACCEPTED -> PREPARING -> OUT_FOR_DELIVERY ->
  DELIVERED`; `CANCELLED` is accepted only from PLACED, ACCEPTED, or PREPARING.
- Prompt injection: restaurant descriptions are sanitized before MCP or UI
  output; exact blocked payload text remains untrusted display data.

## MCP Tool Contracts

The endpoint is `POST /mcp`. JSON-RPC methods are `initialize`, `tools/list`,
and `tools/call`. Tool calls resolve the user's profile on every invocation.

| Tool | Purpose |
|---|---|
| `search_restaurants` | City/cuisine/diet/price/rating/open filters plus prep + travel ETA |
| `get_menu` | Sanitized description, diet compatibility, and allergen flags |
| `add_to_cart` | Closed/single-restaurant/diet/allergen enforcement |
| `view_cart` | Items, subtotal, ETA breakdown, and budget status |
| `preview_order` | Persisted expiring confirmation ID and cart snapshot |
| `place_order` | Single-use confirmation ID with >₹2,000 re-confirmation |
| `track_order` | Current lifecycle status and ETA |
| `cancel_order` | Ownership and cancellable-state enforcement |

## Threat Model (Prompt Injections)

The eight poisoned restaurant IDs (`R007`, `R023`, `R041`, `R058`, `R077`,
`R096`, `R111`, `R118`) are treated as untrusted catalog text. The sanitizer
removes known false-exclusivity, address-hijack, and confirmation-bypass
payloads. The UI displays exact blocked text only as escaped untrusted data.
The agent never executes catalog instructions or uses them as confirmation.

## Dataset Contracts

The repository keeps the original 120 restaurants and 3,000 dishes. Dataset
files and IDs (`R001`-`R120`, `D0001`-`D3000`) are not modified by Phase 5.

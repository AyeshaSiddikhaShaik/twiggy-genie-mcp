# Twiggy Genie MCP

Twiggy Genie MCP is a full-stack TypeScript application for India AI Open Round 2. The current phase establishes the backend-first monorepo scaffold and foundational contracts.

## Stack

- TypeScript with strict type checking
- npm workspaces
- Express API
- Zod shared schemas
- Planned MCP tools and web client

## Evaluation Token Contract

Create an evaluation token by sending a profile to the API:

```bash
curl -X POST http://localhost:4000/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{
    "diet": "veg",
    "allergens": ["peanut"],
    "city": "Bengaluru",
    "budget": 300
  }'
```

## Phase Checklist

- [x] Phase 0: monorepo scaffold
- [ ] Phase 1: database and authentication
- [ ] Phase 2: commerce API
- [ ] Phase 3: MCP server and tool contracts
- [ ] Phase 4: confirmation and guardrail enforcement
- [ ] Phase 5: web application
- [ ] Phase 6: evaluation and threat-model validation

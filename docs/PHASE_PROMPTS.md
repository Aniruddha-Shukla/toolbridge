# Phase prompts

These are the per-phase prompts from the "ToolBridge build kit" (pages 17-24 of my *Resume
project ideas* doc), with small changes where this repo had already decided something.
**Where this file and `docs/BUILD_PLAN.md` disagree, this file wins**, and BUILD_PLAN is
updated at the start of the phase concerned.

## Workflow for every phase

1. `git switch main && git pull && git switch -c phase-N`
2. Paste the phase prompt. Work in small steps, with a commit after each working step
   (`phase N: <what this step does>`), never one giant commit.
3. Run the "after every phase" routine (bottom of this file).
4. Merge: `git switch main && git merge --no-ff phase-N && git push`.

## Dependencies (latest on PyPI, checked 2026-12-13; Python pinned to 3.12)

| Package | Version | Used from | Why |
|---|---|---|---|
| faker, psycopg[binary], python-dotenv | 40.69 / 3.3 / 1.2 | Phase 1 | seed data, Postgres driver, `.env` |
| sqlalchemy | 2.1 | Phase 2 | schema inspector, parameterised `text()` queries |
| jsonschema, pyyaml | 4.26 / 6.0 | Phase 2 | validate registry; read YAML config |
| mcp | 2.3 | Phase 3 | official MCP Python SDK; **major version 2**: read its docs, not old 1.x examples |
| fastapi, uvicorn, httpx | 0.168 / 0.56 / 0.29 | Phase 3 | web app, server, test client |
| presidio-analyzer, presidio-anonymizer, spacy | 2.2 / 2.2 / 3.8 | Phase 5 | PII detection (Presidio needs Python < 3.15, hence the 3.12 pin) |
| google-genai | 3.9 | Phase 6 | Gemini API for evals and description rewriting (`GEMINI_API_KEY` in `.env`) |
| jinja2, python-multipart | 3.1 / 0.0.34 | Phase 8 | FastAPI + HTMX admin UI |
| pytest, ruff (dev) | 9.2 / 0.17 | Phase 1 | tests, lint/format |

LLM: the build kit says "any LLM API with tool calling". We use **Gemini** because a key
is available. The model name goes in `.env` as `GEMINI_MODEL`, picked in Phase 6 from the
models the key can list, and recorded in a decision record.

---

## Phase 1: demo database

> Read CLAUDE.md and docs/ARCHITECTURE.md first. Build demo_db/: schema.sql (customers,
> products, orders, order_items, invoices with proper keys and indexes), seed.py using
> Faker en_IN (200 customers, 100 products, 1,000 orders), and the Postgres 16 service in
> docker-compose.yml. Acceptance: `docker compose up -d` then `python demo_db/seed.py`
> loads the data, and a pytest checks row counts and that every order has at least one
> item. Then update ARCHITECTURE.md and BUILD_LOG.md and give me a one-line summary of
> each new file.

Repo decision: fake Aadhaar values start with 0 or 1 (never issued by UIDAI, so they
can't be anyone's real number) and still carry a valid Verhoeff check digit, so the
Phase 5 recognizer can find them.

## Phase 2: tool generator

> Build generator/sql_introspect.py using SQLAlchemy's inspector. For every table,
> generate read tools: get_<table>_by_id and search_<table> (filters on indexed and text
> columns, limit at most 50). For customers and orders, also generate create_ and
> update_ tools marked "write": true. Write descriptions a model can act on: what the
> tool returns, when to use it, one example call. Save to tools/registry.json and define
> its format in generator/registry_schema.json. Acceptance: a pytest validates
> registry.json against the schema and checks every table got tools. Record how you
> chose searchable columns in docs/decisions/.

Repo additions: output is deterministic (byte-identical on re-run); every input schema
has `additionalProperties: false`; PII columns (phone, email, PAN, Aadhaar) are never
search filters.

## Phase 3: read-only gateway

> Build gateway/ as an MCP server over Streamable HTTP with the official MCP Python SDK,
> mounted in a FastAPI app in gateway/main.py. Load tools from tools/registry.json. Run
> read tools only, using parameterised SQL (never string-built SQL). Tell me the exact
> URL the MCP endpoint is served on. Acceptance: an integration test lists the tools and
> calls one through an MCP client. Then I will connect it to Claude Code myself.

Then: `claude mcp add --transport http toolbridge http://localhost:8000/mcp` and ask
"Which customers placed more than 5 orders?" (screen-record it: first demo).
Repo additions: bind to 127.0.0.1 (no auth yet); connect as the SELECT-only `tb_reader` role.

## Phase 4: guardrails

> Add these in order, each with tests:
> 1. gateway/auth.py: API key in the Authorization header -> user + role from
>    config/users.yaml (roles: viewer, sales, admin)
> 2. gateway/policy.py: default-deny rules from config/policies.yaml; viewers may only
>    call read tools
> 3. gateway/approvals.py: write tools create a pending row with a dry-run preview (the
>    SQL and the rows it would touch) and return the approval id; add a CLI
>    `python -m gateway.approvals list|approve|reject <id>`
> 4. gateway/audit.py: audit_log table, one row per call including denied calls, with
>    arguments stored PII-redacted
>
> Acceptance tests: a viewer is denied create_orders and the denial is logged; an
> approved write runs exactly once; a rejected write never runs. Write a decision record
> on the policy format comparing YAML rules with Open Policy Agent.

Repo additions: API keys stored as hashes; `admin` is the approver role and can't approve
its own request. To test as a role from Claude Code:
`claude mcp add --transport http toolbridge-viewer <url> --header "Authorization: Bearer <viewer-key>"`

## Phase 5: PII masking

> Add gateway/pii/ using Microsoft Presidio, with custom recognizers for:
> - Aadhaar-format numbers: 12 digits, optionally spaced 4-4-4, Verhoeff checksum
> - PAN: 5 letters, 4 digits, 1 letter
> - Indian mobile numbers: optional +91, then 10 digits starting with 6-9
>
> Mask results before they leave the gateway. Admins see unmasked values only if
> config/policies.yaml allows it. Create evals/pii_cases.yaml with 100 strings, with and
> without PII, including near misses such as order numbers and invoice IDs. Add a script
> that reports precision and recall and saves them to evals/results/pii.json.

Repo addition: emails are masked too (Presidio's built-in recognizer).

## Phase 6: tool-selection evals

> Create evals/tasks.yaml with 50 plain-language requests, each with the expected tool
> and key arguments. Mix English with Hinglish and Kanglish phrasing. Split them into a
> dev set (35) and a held-out set (15). Write evals/run_evals.py: send each request plus
> the tool list to an LLM (key from .env) and score tool match and argument match. Write
> generator/describe_tools.py: use the dev-set failures to rewrite descriptions of tools
> that were picked wrongly. Never look at the held-out set while rewriting. Acceptance:
> evals/results/before.json and after.json, with held-out scores reported separately,
> and a results table in README.md.

LLM: Gemini via `google-genai`, temperature 0, with a cap on calls per run.

## Phase 7: a second customer system

> Add generator/openapi_parser.py that turns an OpenAPI 3 spec into the same registry
> format. Add ERPNext to docker-compose.yml under an optional profile as a second
> customer system. If ERPNext has no usable OpenAPI spec, hand-write a minimal one for
> about 8 endpoints (Customer, Item, Sales Order) in connectors/erpnext/openapi.yaml, and
> record that in a decision record. Acceptance: one gateway serves tools from both
> systems, with tool names prefixed by system, and all Phase 4 guardrails apply to both.

## Phase 8: ship it

> (a) Add a minimal admin UI showing tools, pending approvals and the audit log.
>     Recommend Next.js or FastAPI + HTMX and explain the trade-off before building.
> (b) Measure gateway overhead: p50 and p95 latency for 200 read calls direct to
>     Postgres vs. through the gateway. Save to evals/results/latency.json.
> (c) Deploy to Render or Fly.io with managed Postgres and demo data only. The public
>     demo key must be a viewer key.
> (d) Rewrite README.md: problem, demo GIF, architecture diagram, quick start, results
>     table built from evals/results/, limitations, next steps, and a line saying it was
>     built with Claude Code, with design decisions in docs/decisions/.

## After every phase (about 15 minutes, done by me)

1. Ask: "Before I commit: walk me through every file you changed in this phase, in the
   order a request flows through them. For each one, explain what it does, why it is
   built that way, and one way it could fail. Then ask me 5 questions about this phase,
   one at a time, and tell me what I got wrong."
2. Run `uv run pytest` myself.
3. Check BUILD_LOG.md has today's entry and ARCHITECTURE.md still matches the code.
4. Merge the phase branch into main and push.
5. Once in the project, write one core module myself from scratch (e.g. `policy.py`).

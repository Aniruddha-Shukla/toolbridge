# ToolBridge architecture

> Status: **Phases 1-7 built** (demo database and an optional local ERPNext; generators
> for a Postgres schema and an OpenAPI spec -> `tools/registry.json`; MCP gateway at
> `http://127.0.0.1:8000/mcp` with API-key auth, default-deny policy, write approvals, an
> append-only audit log and Presidio-based PII masking; tool-selection evals). Phase 8 is planned;
> the table at the bottom shows which phase creates each module. Update this file whenever
> a module is added, moved or renamed.

## The big picture

There are two halves:

1. **Build time: the generator.** `generator/` reads each target system's structure (the
   demo Postgres schema, and ERPNext's OpenAPI spec since Phase 7) and writes tool
   definitions to `tools/registry.json`. Tool names start with their system: `demo_*`,
   `erpnext_*` (ADR 0014). A human reviews the generated file in a git diff, like any code.
2. **Run time: the gateway.** `gateway/` loads the registry and serves those tools to AI
   agents over MCP. Every tool call goes through one fixed pipeline: it is the only path
   from an agent to a target system.

There are two databases in one Postgres container:

| Database | Owner | Contains |
|---|---|---|
| `customer_demo` | the "customer" | customers, products, orders, order_items, invoices (fake data) |
| `toolbridge` | the gateway | `audit_log`, `approvals` |

Keeping the gateway's own data apart from the target system means the audit trail is not
stored in the system it audits, and the gateway's read role on the customer DB has no
need to write anywhere there.

The second customer system (Phase 7, optional) is **ERPNext v16** in Docker
(`docker compose --profile erpnext`), reached over its REST API by `connectors/http.py`.
`TOOLBRIDGE_SYSTEMS` says which systems a gateway serves (default `demo`). Each system has
two connectors with their own service accounts: a reader (reads and write previews) and a
writer (approved writes only). The pipeline picks them by the tool's system, so the
guardrails are the same code for both systems.

## Request path for one tool call

```mermaid
flowchart TD
    A["AI agent / MCP client<br/>(e.g. Claude Code)"] -->|"POST /mcp<br/>header: Authorization: Bearer API-key"| B["FastAPI app<br/>gateway/main.py"]
    B --> D{"1. auth: ApiKeyGate in main.py<br/>hash(key) -> user + role<br/>(gateway/auth.py)"}
    D -->|"missing or unknown key"| R1["HTTP 401: unauthenticated"]
    D -->|"ok: Caller on request.state"| C["MCP server, Streamable HTTP<br/>gateway/mcp_server.py"]
    C --> P["Pipeline<br/>gateway/pipeline.py"]
    P --> E{"2. policy<br/>role x tool x read/write<br/>default-deny"}
    E -->|"no matching allow rule"| R2["reject: denied"]
    E -->|"allowed, write tool"| G["3. approvals<br/>build dry-run preview,<br/>store pending approval"]
    G --> R3["return: approval id + preview"]
    E -->|"allowed, read tool"| F["4. execute<br/>connector runs parameterised query<br/>with the gateway's own credentials"]
    F <--> T[("Target system<br/>customer_demo Postgres")]
    F --> M["5. pii (gateway/pii)<br/>mask Aadhaar, PAN, Indian mobile, email<br/>unless role in unmasked_pii_roles"]
    M --> R4["return: masked result"]

    R1 --> L["6. audit<br/>one audit_log row per call:<br/>time, user, role, tool, redacted args,<br/>decision, latency_ms, status"]
    R2 --> L
    R3 --> L
    R4 --> L
    L --> DB[("toolbridge DB<br/>audit_log, approvals")]
    G --> DB
    L -->|"MCP response"| A
```

How to read it:

- Steps 1 to 5 are checks or transformations, in a fixed order. Audit (step 6) is not
  "last in line": it runs on **every** exit path, including rejections and errors. In
  code this is a `try/finally` in `pipeline.py`, so a crash cannot skip the audit row;
  the API-key gate writes the row for a 401 itself. If the audit row cannot be written,
  the call fails (fail closed).
- Step 5 (ADR 0010) applies to everything returned to the caller, not only read rows:
  approval previews and error messages are masked too. Roles listed in
  `unmasked_pii_roles` (admin) skip it. The audit log is masked for every role.
- Step 1 happens at the HTTP edge, before MCP: an unauthenticated request never reaches
  the MCP server. The pipeline receives a `Caller(user, role)`, never the key.
- Four database roles, least privilege (ADRs 0002, 0009): `tb_reader` (SELECT, reads and
  previews), `tb_writer` (INSERT/UPDATE on customers and orders, approved writes only),
  `tb_gateway` (append-only `audit_log`, read/write `approvals`), and the admin (setup
  scripts only).
- For ERPNext the same split uses two API users (ADR 0015): `toolbridge-reader@example.com`
  (read on Customer, Item, Sales Order) and `toolbridge-writer@example.com` (also create
  and write on Customer and Sales Order). ERPNext itself refuses anything else.
- The connector never sees the caller's API key or any request header. It connects with
  service credentials from `.env`, so the agent's identity never reaches the target system.
  The HTTP connector sends only its own fixed `Authorization` header (tested by inspecting
  every outgoing request).
- `mcp_server.py` is the only file that knows about the MCP SDK. The pipeline takes plain
  Python values (who is calling, which tool, which arguments), so a future spec change
  should only touch that one file, and tests can call the pipeline directly.

## Approval path for a write tool

```mermaid
sequenceDiagram
    participant Agent as Agent (role: sales)
    participant GW as Gateway pipeline
    participant DB as toolbridge DB
    participant Approver as Approver (role: admin, via CLI)
    participant Target as customer_demo

    Agent->>GW: call update_orders(id=42, status="shipped")
    GW->>Target: SELECT the rows the write would touch (as tb_reader)
    GW->>DB: INSERT approvals (status=pending, SQL + parameters + rows, args)
    GW-->>Agent: pending, approval_id=7, preview
    Approver->>GW: python -m gateway.approvals approve 7 (a different user)
    GW->>DB: UPDATE approvals SET status=approved WHERE id=7 AND status=pending (the claim)
    GW->>Target: run the write in one transaction (as tb_writer, parameterised)
    GW->>DB: UPDATE approvals SET status=executed (or failed)
    Note over GW,DB: Each step above writes its own audit_log row
```

## Where things live

| Concern | Path | Called by | Phase |
|---|---|---|---|
| Postgres 16 container (both databases, healthcheck) | `docker-compose.yml` | developer (`docker compose up -d`) | 1 |
| Create `customer_demo`, revoke default CONNECT | `demo_db/initdb/01-create-databases.sql` | Postgres container, first start only | 1 |
| Demo schema (tables, constraints, `tb_reader`/`tb_writer` grants) | `demo_db/schema.sql` | `demo_db/seed.py` | 1 |
| Fake data seed (Faker `en_IN`, fixed seed, resets first) | `demo_db/seed.py` | developer, `tests/demo_db` | 1 |
| Connections to the demo databases from `.env` | `demo_db/db.py` | `demo_db/seed.py`, `tests/demo_db` | 1 |
| Verhoeff check digit (last digit of Aadhaar) | `gateway/pii/verhoeff.py` (moved from `demo_db/` in 5) | Aadhaar recognizer, `demo_db/seed.py` | 1 |
| Read schema (tables, columns, indexes, enums) | `generator/sql_introspect.py` | `generator/generate.py` | 2 |
| Tables -> tool definitions (search rules, descriptions) | `generator/tool_builder.py` | `generator/generate.py` | 2 |
| Write tables, PII columns, wording, examples | `generator/config.yaml` | `generator/generate.py` | 2 |
| Generator CLI (`--check` for stale registry) | `generator/generate.py` | developer, `tests/generator` | 2 |
| Registry format (JSON Schema) | `generator/registry_schema.json` | generator, gateway on load | 2 |
| Generated tool definitions (all systems; format 2 since Phase 7) | `tools/registry.json` | gateway on startup | 2 (7) |
| Load and validate the registry | `gateway/registry.py` | `gateway/main.py` | 3 |
| FastAPI app, health check, API-key gate, mount MCP | `gateway/main.py` | uvicorn | 3 (gate: 4) |
| Build all gateway parts from settings | `gateway/wiring.py` | `gateway/main.py`, approvals CLI | 4 |
| MCP server (only file that imports the MCP SDK) | `gateway/mcp_server.py` | `gateway/main.py` | 3 |
| The call pipeline (steps 1-6 in order) | `gateway/pipeline.py` | `gateway/mcp_server.py` | 3 (grows in 4, 5) |
| Postgres connector (parameterised reads, write previews, writes) | `connectors/postgres.py` | `gateway/pipeline.py`, `gateway/approvals` | 3 (writes: 4) |
| Connector interface and shared errors | `connectors/base.py` | connectors, pipeline, approvals, wiring | 7 |
| HTTP connector (REST APIs from an OpenAPI spec) | `connectors/http.py` | `gateway/pipeline.py`, `gateway/approvals` | 7 |
| Settings from `.env` | `gateway/settings.py` | `gateway/wiring.py` | 3 |
| Auth: API key -> user + role; `new-key` CLI | `gateway/auth.py` + `config/users.yaml` | `gateway/main.py` (gate), approvals CLI | 4 |
| Policy: default-deny rules, approver roles | `gateway/policy.py` + `config/policies.yaml` | `gateway/pipeline.py`, `gateway/approvals` | 4 |
| Approvals: previews, run-once approve, reject | `gateway/approvals/__init__.py` | `gateway/pipeline.py`, approvals CLI | 4 |
| Approvals CLI (`list`/`show`/`approve`/`reject`) | `gateway/approvals/__main__.py` | developer (`python -m gateway.approvals`) | 4 |
| Audit log writer, argument redaction | `gateway/audit.py` | pipeline (in `finally`), approvals, API-key gate | 4 |
| Gateway DB tables, `tb_gateway` role, setup CLI | `gateway/db.py` | audit, approvals; developer (`python -m gateway.db`) | 4 |
| PII recognizers: Aadhaar, PAN, Indian mobile, email | `gateway/pii/recognizers.py` | `gateway/pii/masking.py` | 5 |
| PII masking with hints (`PiiMasker`) | `gateway/pii/masking.py` | pipeline (step 5), audit, approvals CLI, `evals/score_pii.py` | 5 |
| PII precision/recall cases and scorer | `evals/pii_cases.yaml`, `evals/score_pii.py` -> `evals/results/pii.json` | developer (`python -m evals.score_pii`) | 5 |
| Tool-selection tasks (35 dev / 15 held-out; English, Hinglish, Kanglish) | `evals/tasks.yaml` | `evals/run_evals.py` | 6 |
| Gemini client (only file importing `google-genai`; call limit) | `evals/gemini.py` | `evals/run_evals.py`, `generator/describe_tools.py` | 6 |
| Tool-selection eval runner -> `evals/results/<name>.json` | `evals/run_evals.py` | developer (`python -m evals.run_evals`) | 6 |
| Description rewriter (dev failures only) | `generator/describe_tools.py` | developer (`python -m generator.describe_tools`) | 6 |
| Reviewed description overrides | `generator/description_overrides.yaml` | `generator/generate.py` | 6 |
| OpenAPI 3.1 spec -> tool definitions | `generator/openapi_parser.py` | `generator/generate.py` | 7 |
| Which REST systems to generate, and their response field | `generator/openapi_systems.yaml` | `generator/generate.py` | 7 |
| ERPNext's hand-written OpenAPI spec (9 operations) | `connectors/erpnext/openapi.yaml` | `generator/generate.py` | 7 |
| ERPNext auth header and "who am I" path | `connectors/erpnext/__init__.py` | `gateway/wiring.py` | 7 |
| ERPNext containers (optional profile `erpnext`) | `docker-compose.yml` | developer (`docker compose --profile erpnext up -d`) | 7 |
| ERPNext setup: wizard, service accounts, keys into `.env` | `connectors/erpnext/setup.py` | developer (`python -m connectors.erpnext.setup`) | 7 |
| ERPNext fake data (Faker `en_IN`, fixed seed) | `demo_db/erpnext_seed.py` | `connectors/erpnext/setup.py` | 7 |
| Admin UI (approvals queue, audit viewer) | `gateway/admin/` | browser | 8 |
| Tests | `tests/<area>/test_*.py` | pytest | every phase |

File names for Phases 4-8 are the plan, not a promise: when a phase changes them, it
updates this table.

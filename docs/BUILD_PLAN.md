# ToolBridge build plan

One phase per session. A phase is done only when **every** acceptance check passes and
the "every phase" checklist is complete. Record the results in `docs/BUILD_LOG.md`.

**Current phase: 2 (next).** Phase 1 done on 2026-12-13 (see BUILD_LOG). Plan approved on 2026-12-13. Q1 and Q4
are answered (see the bottom); Q2 and Q3 are still open, so use the recommended option for
each until they are answered.

## Every phase: definition of done

- [ ] `uv run pytest` passes and `uv run ruff check .` and `uv run ruff format --check .` are clean.
- [ ] Every new module starts with a docstring (what it does, what calls it).
- [ ] `docs/ARCHITECTURE.md` matches the code (where-things-live table, diagram if the flow changed).
- [ ] Planned ADRs for the phase are written in `docs/decisions/`.
- [ ] `.env.example` lists every variable the code reads; `git status` shows no `.env` or secrets.
- [ ] `docs/BUILD_LOG.md` has an entry: date, what changed, how verified, open issues.
- [ ] I can explain every new file in two sentences (if not, simplify it before moving on).

---

## Phase 1: Demo database, Docker Compose and seed script

**Goal:** a reproducible fake "customer system" for a Mysuru wholesale distributor.

**Deliverables**
- `pyproject.toml` (Python 3.12, deps: SQLAlchemy, psycopg, Faker, python-dotenv;
  dev: pytest, ruff), `.python-version`, `.gitignore`, `.env.example`, short `README.md`.
- `docker-compose.yml`: Postgres 16 with a healthcheck and a named volume; creates the
  two databases `customer_demo` and `toolbridge`.
- `demo_db/schema.sql`: `customers`, `products`, `orders`, `order_items`, `invoices` with
  primary keys, foreign keys, `NOT NULL` and `CHECK` constraints; plus two DB roles:
  `tb_reader` (SELECT only) and `tb_writer` (SELECT, INSERT, UPDATE on chosen tables).
- `demo_db/seed.py`: Faker `en_IN` with a fixed seed. Customers have fake phone, email
  (`@example.com`), PAN-format and Aadhaar-format values.
- `tests/demo_db/`.

**Acceptance checks**
1. `docker compose up -d` then `docker compose ps` shows Postgres **healthy**.
2. `uv run python -m demo_db.seed` loads data; running it twice gives the **same row
   counts** (it resets first, so it is idempotent) and the same data (fixed seed).
3. Target sizes (configurable): about 200 customers, 60 products, 1,000 orders,
   3,000 order items, one invoice per delivered order.
4. Tests check: every foreign key resolves; every invoice total equals the sum of its
   order items; every customer's phone, email, PAN and Aadhaar value matches its format
   regex; all emails end in `@example.com`.
5. Test: connected as `tb_reader`, `SELECT` works and `INSERT`/`UPDATE`/`DELETE` fail
   with a permission error.
6. Passwords for `tb_reader`/`tb_writer`/admin come from `.env`; none appear in git.

**ADRs:** two databases in one container + least-privilege roles; how fake PII values
are generated (see open question Q1).

**Risks:** Faker `en_IN` may not produce every format (e.g. PAN) we need: write small
generators of our own in `seed.py` and test them.

---

## Phase 2: Generator: Postgres schema -> tools/registry.json

**Goal:** turn the live schema into reviewable tool definitions, with no hand-editing.

**Deliverables**
- `tools/registry.schema.json`: JSON Schema for the registry format. Each tool has:
  `name`, `description`, `input_schema` (JSON Schema), `access` (`read`/`write`),
  `connector` (`postgres`), and a `binding` (table, operation, allowed columns), which is
  what the gateway uses to build SQL. No SQL text is stored in the registry.
- `generator/postgres.py`: reads the schema with SQLAlchemy inspection and writes
  `tools/registry.json`. Per table: `list_<table>` (filters, `limit` with a max,
  `offset`) and `get_<table>` (by primary key) as read tools; `create_<table>` and
  `update_<table>` as write tools. Descriptions are built from table/column names,
  types and comments.
- `generator/config.yaml`: tables/columns to exclude or not allow as filters (e.g.
  Aadhaar is never a filter).
- `tests/generator/`.

**Acceptance checks**
1. `uv run python -m generator.postgres` writes `tools/registry.json` and it validates
   against `tools/registry.schema.json`.
2. Running it twice gives a **byte-identical** file (sorted keys, stable order), so
   git diffs only show real schema changes.
3. Every `input_schema` passes `jsonschema` meta-schema validation, sets
   `"additionalProperties": false`, and caps `limit` (e.g. max 100).
4. Every tool name follows the tool-name rules of the MCP spec version the installed
   SDK targets (checked by a test, rule copied from that spec).
5. Snapshot test: a small fixture schema produces an expected registry.
6. Adding a column to a table and re-running shows up as a small, readable diff.
7. Excluded columns from `generator/config.yaml` never appear in any input schema.

**ADRs:** registry format, and why the generated file is committed to git.

---

## Phase 3: Gateway: MCP server serving read-only tools, callable from Claude Code

**Goal:** an agent can list and call read tools over Streamable HTTP. No auth yet, so the
gateway listens on `127.0.0.1` only.

**Deliverables**
- First step of the session: `uv add mcp fastapi uvicorn`, record the installed `mcp`
  version, read that version's docs/source for Streamable HTTP and mounting in FastAPI.
- `gateway/settings.py`, `gateway/registry.py`, `gateway/app.py`,
  `gateway/mcp_server.py`, `gateway/pipeline.py` (auth/policy are stubs that are
  clearly marked and fail closed if config says so), `connectors/postgres.py`.
- `tests/gateway/`, `tests/connectors/`.

**Acceptance checks**
1. `uv run uvicorn gateway.app:app --host 127.0.0.1 --port 8000` starts; `GET /healthz`
   returns 200.
2. A pytest using the MCP SDK's own client: initialize, list tools (only `access: read`
   tools are listed), call `list_customers` with `limit=5` and get 5 rows.
3. Claude Code: `claude mcp add --transport http toolbridge http://127.0.0.1:8000/mcp`,
   then a plain question ("Which 3 customers placed the most orders?") makes Claude Code
   call ToolBridge tools and answer correctly. Paste the short transcript into the BUILD_LOG.
4. SQL injection test: a filter value like `x'; DROP TABLE customers; --` is treated as
   data, returns no rows, and the table still exists.
5. The connector connects as `tb_reader` (test: the connection's `current_user`).
6. Unknown tool, missing required argument, or wrong type returns an MCP error result,
   not a crash or stack trace.
7. Connector code has no access to request headers (its functions take only the
   registry binding and validated arguments; a test checks the signature).

**ADRs:** MCP SDK version, transport and how it is mounted; registry binding -> SQL
(how identifiers are validated, how values are bound).

**Risks:** MCP SDK APIs changed in 2026; follow the installed version, not old examples.

---

## Phase 4: Auth, policy, approvals and audit log

**Goal:** the full security pipeline, default-deny, with every call audited.

**Deliverables**
- `config/users.yaml` (user, role, SHA-256 hash of API key), a small CLI to create a key
  and print it once (`uv run python -m gateway.auth new-key <user>`).
- `config/policies.yaml`: rules of the form role x tool (or tool pattern) x access.
- `gateway/auth.py`, `gateway/policy.py`, `gateway/approvals.py`, `gateway/audit.py`,
  `gateway/db.py`; approval endpoint `POST /approvals/{id}/approve` and `/reject`.
- Roles for the demo: `viewer` (read non-PII tables), `sales` (read all, request writes),
  `manager` (read all, approve writes).

**Acceptance checks**
1. No key / wrong key -> rejected (HTTP 401) and an audit row with decision
   `unauthenticated`. Keys are compared by hash, in constant time.
2. **Policy matrix test**: a parametrised test lists every role x tool with its expected
   decision. Anything without a rule is denied, including unknown roles and tools. A
   broken `policies.yaml` makes the gateway refuse to start (fail closed).
3. Tool list is filtered per role: a `viewer` does not even see tools it can't call.
4. A write by `sales` returns `pending`, an approval id and a dry-run preview (the rows
   that would change); the target table is **unchanged** (test compares before/after).
5. `manager` approves -> the write runs once, in a transaction, as `tb_writer`.
   Approving again -> 409. Requester approving their own request -> 403. Rejected or
   expired approvals never execute.
6. **Audit test**: N calls of all kinds (ok, denied, unauthenticated, error, pending,
   approved) produce exactly N audit rows with time, user, role, tool, redacted args,
   decision, latency_ms, status. A forced exception inside execution still writes a row.
7. No-passthrough test: the caller's API key never appears in connector arguments, the
   target DB, logs or the audit table.

**ADRs:** API key storage and why OAuth comes later; policy rule format and evaluation
order; approval flow and how dry-run previews work.

---

## Phase 5: PII masking with measured precision and recall

**Goal:** mask Aadhaar, PAN, Indian phone numbers and emails in results and audit args,
and prove how well it works with numbers.

**Deliverables**
- `uv add presidio-analyzer presidio-anonymizer` plus a spaCy model. First check which
  India recognizers the installed Presidio version already ships; write custom ones
  (regex + context words, checksum where it helps) only for gaps.
- `gateway/pii.py`: one `mask(value)` function used by both the pipeline and the audit writer.
- `evals/pii/dataset.jsonl`: labelled examples: seeded values in realistic sentences,
  plus **hard negatives** (order numbers, invoice numbers, GSTIN, pin codes, amounts,
  dates, 12-digit IDs that are not Aadhaar).
- `evals/pii/score.py`: precision, recall and F1 per entity type.

**Acceptance checks**
1. `uv run python -m evals.pii.score` prints a per-type table and writes
   `evals/pii/results.json`.
2. Targets (to be confirmed, see Q3): recall >= 0.95 for each type, precision >= 0.90.
   If missed, record the number honestly and the reason in an ADR. Do not tune on the
   test split.
3. **Sweep test**: call every read tool on the seeded data; no raw seeded phone, email,
   PAN or Aadhaar value appears in any result or audit row.
4. Masking keeps a hint useful to humans (e.g. last 4 digits of phone), and the format
   is documented.
5. Masking time per result is measured and logged (input to Phase 8).

**ADRs:** Presidio built-in vs custom recognizers; masking format.

---

## Phase 6: Tool-selection evals and automatic description rewriting

**Goal:** measure whether an agent picks the right tool and arguments, then improve
descriptions automatically without cheating.

**Deliverables**
- `evals/tasks.yaml`: at least 60 plain-language tasks ("Show unpaid invoices for
  Chamundi Traders") with expected tool and arguments, split into `dev` and `test`.
- `evals/run.py`: sends each task with the tool list to a model (model name and API key
  from `.env`), records chosen tool + args, reports accuracy.
- `evals/rewrite.py`: uses `dev` failures to propose new descriptions; never changes
  names or schemas; writes a reviewable override file, not the generator output.

**Acceptance checks**
1. `uv run python -m evals.run --split test` reports tool accuracy and argument
   accuracy, and saves results with date and model name in `evals/results/`.
2. Baseline numbers recorded in BUILD_LOG before any rewriting.
3. Rewritten descriptions are kept only if **test** accuracy improves (rewriting only
   ever looks at `dev`). Before/after numbers in BUILD_LOG.
4. Runs are repeatable: temperature 0 (or several runs averaged) and the variance noted.
5. A spend limit (max tasks x max tokens) is enforced by the runner.

**ADRs:** eval design (splits, scoring argument matches); where description overrides live.

**Risks:** costs real API money; small eval sets give noisy numbers. Report sample size.

---

## Phase 7: OpenAPI generator, with ERPNext as a second customer system

**Goal:** prove the design is not Postgres-only: same pipeline, new generator and connector.

**Deliverables**
- `generator/openapi.py`: OpenAPI 3.x -> registry entries (`GET` = read; `POST`, `PUT`,
  `PATCH`, `DELETE` = write) with `connector: http`.
- `connectors/http.py`: calls the target API with the gateway's own service key from `.env`.
- ERPNext running locally in Docker (separate compose file), with fake data.
- `tests/generator/test_openapi.py` against a small fixture spec.

**Acceptance checks**
1. Fixture spec -> expected registry (snapshot test); generator output is deterministic.
2. ERPNext read tools (e.g. customers, sales invoices) work from Claude Code.
3. ERPNext write tools go through approvals; PII is masked; audit rows are written:
   **without changing any pipeline code** (only new generator, connector, config).
4. No-passthrough test repeated for the HTTP connector (inspect outgoing headers).

**ADRs:** where the ERPNext spec comes from; HTTP connector design.

**Risks:** ERPNext (Frappe) may not publish a ready OpenAPI spec for its REST API; we
may need to write a spec for a few DocTypes by hand. ERPNext in Docker needs several
containers and a few GB of RAM. Fallback: a small fake REST service with a spec.

---

## Phase 8: Admin UI, latency measurement, deployment, final README

**Goal:** make it demoable and measured.

**Deliverables**
- `gateway/admin/`: approvals queue (approve/reject), audit log viewer with filters,
  read-only view of policies. Login with the same API keys, `manager` role only.
- Per-stage timing in the pipeline and a load script (`evals/latency.py`).
- Dockerfile for the gateway; deployed to a host chosen in an ADR, over HTTPS.
- Final `README.md`: what it is, diagram, 2-minute demo, measured results (PII
  precision/recall, eval accuracy, latency), honest limitations.

**Acceptance checks**
1. Latency report: p50 and p95 for each pipeline stage and the total gateway overhead
   versus calling the connector directly, at a stated request rate. Target to confirm
   (see Q3): p95 overhead < 50 ms excluding the target query.
2. Admin UI: a manager can approve a pending write end to end; a non-manager gets 403.
3. Deployed gateway reachable over HTTPS; Claude Code connects to it; auth is required;
   no secrets in the image (`docker history` check).
4. A newcomer can follow the README from clone to a working demo.

**ADRs:** admin UI technology (suggest server-rendered Jinja + HTMX to stay in Python);
deployment target.

---

## Open questions for you (please answer before or during Phase 1)

- **Q1. Fake Aadhaar/PAN values.** A format-valid 12-digit number with a correct checksum
  might belong to a real person by chance. Options: (a) generate values that look right
  but are deliberately invalid (e.g. Aadhaar starting with 0 or 1, which UIDAI never
  issues), so they can never be real, and accept that a checksum-based recognizer won't
  match them; or (b) generate fully valid-looking values and rely on "random + never
  used outside tests". **I recommend (a)** plus a separate, small set of hand-made
  checksum-valid strings used only in `evals/pii/` tests.
  **Answered 2026-12-13 (Phase 1 build kit):** Aadhaar starts with 0 or 1 *and* ends in a
  correct Verhoeff check digit, so it can never be real but Phase 5's checksum recognizer
  still detects it. See ADR 0003.
- **Q2. Write tools in the demo.** Generate `create_`/`update_` for every table, or only
  for a few (e.g. `update_order_status`, `create_invoice`)? I recommend a short allowlist
  in `generator/config.yaml`: fewer tools, better evals, and no `delete_` tools at all.
- **Q3. Targets.** Are the PII targets (recall >= 0.95, precision >= 0.90) and the
  latency target (p95 overhead < 50 ms) right for your resume story?
- **Q4. Git.** The folder isn't a git repository yet. Shall I `git init` and make a first
  commit of these planning docs?
  **Answered 2026-12-13: yes.** `git init` done on branch `main`; first commit `b3036be`
  (Phase 0 planning docs). Each phase is built on its own branch (`phase-1`, ...).

# Build log

Append one entry per session: date, what changed, how it was verified, open issues.

---

## 2026-12-13: Phase 0, planning

**What changed**
- Created the folder skeleton (`demo_db/ generator/ gateway/ config/ tools/ connectors/
  evals/ tests/ docs/decisions/`), with `.gitkeep` files so empty folders can be committed.
- Wrote `CLAUDE.md` (summary, layout, commands, rules), `docs/ARCHITECTURE.md` (request
  path and approval diagrams, where-things-live table), `docs/BUILD_PLAN.md` (8 phases
  with acceptance checks), `docs/decisions/0000-template.md` and
  `docs/decisions/0001-why-an-mcp-gateway.md`.
- No feature code. `README.md`, `pyproject.toml`, `docker-compose.yml`, `.env.example`
  and `.gitignore` are deliverables of Phase 1.

**How it was verified**
- Checked local tools: uv 0.12.1, Docker 29.8.0 with Compose v5.5.1, git 2.50.1.
  System Python is 3.15.0, so the plan pins Python 3.12 through uv.
- `wc -l CLAUDE.md` is under 150 lines.

**Open issues**
- `docs/BUILD_PLAN.md` approved by the user on 2026-12-13. Questions Q1-Q4 (fake
  Aadhaar/PAN generation, which write tools to generate, targets, git init) are not
  answered yet; the recommended options apply until they are, except git init.
- Mermaid diagrams not yet checked in a renderer (GitHub or mermaid.live).
- The folder is not a git repository yet. (Done on 2026-12-13 after the user said yes to
  Q4: `git init` on branch `main`, first commit `b3036be`.)

---

## 2026-12-13: Phase 1, demo database, Docker Compose and seed script

**What changed**
- `pyproject.toml` (Python `>=3.12,<3.13`, virtual project, pytest and ruff config),
  `.python-version` (3.12), `uv.lock`, `.gitignore`, `.env.example`, short `README.md`.
- Dependencies, and why: `psycopg[binary]` 3.3.10 (Postgres driver; binary wheel so no
  local libpq is needed), `faker` 40.69.0 (fake `en_IN` data), `python-dotenv` 1.2.4 (load
  `.env`). Dev: `pytest` 9.2.0, `ruff` 0.17.7.
- **SQLAlchemy not added yet** (the plan lists it for Phase 1): nothing in Phase 1 uses it;
  the seed uses psycopg directly. Per CLAUDE.md ("add a dependency only when needed") it
  is added in Phase 2, where the generator uses SQLAlchemy inspection.
- `docker-compose.yml`: `postgres:16`, healthcheck (`pg_isready` over TCP, so it only
  passes after init has finished), named volume `pgdata`, port published on
  `127.0.0.1` only. `demo_db/initdb/01-create-databases.sql` creates `customer_demo` and
  revokes `CONNECT` from `PUBLIC` on `customer_demo`, `toolbridge` and `postgres`.
- `demo_db/schema.sql`: `customers`, `products`, `orders`, `order_items`, `invoices` with
  PK/FK/NOT NULL/UNIQUE/CHECK constraints (format CHECKs on phone, email, PAN, Aadhaar;
  `line_total = quantity * unit_price`; `paid_on` set iff paid). Roles `tb_reader`
  (SELECT only) and `tb_writer` (SELECT; INSERT/UPDATE on orders, order_items, invoices;
  no DELETE).
- `demo_db/seed.py`: resets the schema, sets role passwords from `.env`, loads Faker
  `en_IN` data with fixed seed 2026 and a fixed date window (Dec 2025 to Nov 2026).
  Own generators for phone, PAN, Aadhaar (0/1-leading, Verhoeff check digit), and
  `@example.com` emails. Sizes configurable: `--customers --products --orders --seed`
  (defaults 200 / 100 / 1000, per the Phase 1 build-kit prompt; the plan said 60 products).
  Runs both as `python -m demo_db.seed` and `python demo_db/seed.py`.
- `demo_db/verhoeff.py`: Verhoeff check digit, so fake Aadhaar values pass Phase 5's
  checksum-based recognizer while still starting with 0/1.
- `demo_db/db.py`: connection helpers (`connect_as_admin`, `connect_as_role`).
- Tests: `tests/demo_db/` (`test_seed.py`, `test_data_integrity.py`, `test_roles.py`,
  `test_verhoeff.py`, `conftest.py`) and `tests/test_no_secrets.py`. pytest uses `--import-mode=importlib` so
  `tests/demo_db` cannot shadow the real `demo_db` package.
- ADRs: `0002-two-databases-and-least-privilege-roles.md`, `0003-fake-pii-values.md`.
  Q1 answered: never-issued leading digit plus a valid Verhoeff check digit.
- `docs/ARCHITECTURE.md` status and where-things-live table updated; BUILD_PLAN current
  phase set to 2.

**How it was verified** (acceptance checks 1-6)
1. `docker compose down -v && docker compose up -d` from an empty volume, then
   `docker compose ps` shows `postgres:16 ... Up (healthy)`.
2. `uv run python -m demo_db.seed` run twice (and `uv run python demo_db/seed.py` once):
   all print customers 200, products 100, orders 1000, order_items 3009, invoices 627. `test_seed_twice_gives_same_counts_and_same_data`
   also compares an md5 of every row of every table across two seeds: identical.
3. Sizes: 200 / 100 / 1000 / 3009 (target "about 3,000") / one invoice per delivered order
   (`test_one_invoice_per_delivered_order`). Every order has at least one item
   (`test_every_order_has_at_least_one_item`); `test_seed_runs_as_a_plain_script` runs
   `python demo_db/seed.py`.
4. `test_data_integrity.py`: every FK resolves and the 4 FK constraints exist; every invoice
   total equals the sum of its line totals; every phone/email/PAN/Aadhaar matches its regex
   and every Aadhaar passes the Verhoeff check (`test_verhoeff.py` covers the algorithm:
   published examples, every single-digit typo and neighbour swap caught);
   all emails end in `@example.com`; the DB rejects an Aadhaar starting with 2 and a
   gmail.com address (CHECK violations).
5. `test_roles.py`: `tb_reader` SELECTs all 5 tables; INSERT, UPDATE, DELETE, TRUNCATE, DROP
   and CREATE TABLE each raise `InsufficientPrivilege`; it cannot connect to `toolbridge`.
   `tb_writer` can insert/update orders (rolled back) but cannot DELETE or update
   customers/products. Mutation check: appending `GRANT INSERT ON products TO tb_reader`
   to schema.sql made the INSERT test fail; reverted.
6. Passwords only in `.env` (random, git-ignored, mode 600). `tests/test_no_secrets.py`
   checks that `.env` is in `.gitignore`, the passwords are not the placeholders, and no
   password value appears in any project file. (It scans every
   non-ignored file, so it also covers files not yet added to git.)
- `uv run pytest`: 46 passed. `uv run ruff check .`: all checks passed.
  `uv run ruff format --check .`: all files formatted.

**Open issues**
- Git: Phase 1 is committed on branch `phase-1` in small commits (not merged into `main`
  or pushed from this session). `git check-ignore` confirms `.env` is ignored. The secrets
  test could also check `git ls-files` later.
- Q2 (which write tools) and Q3 (targets) still open. `tb_writer`'s grants assume Q2's
  recommended short allowlist (orders, order_items, invoices); revisit in Phase 2.
- PAN and phone values are random, not guaranteed unreal (ADR 0003).
- Seeding takes about 5 s (one INSERT per customer and order, for clarity). Fine at this size.
- Mermaid diagrams still not checked in a renderer.

---

## 2026-12-13: Phase 2, generator (Postgres schema -> tools/registry.json)

**What changed**
- Dependencies: `sqlalchemy` 2.1.10 (schema inspector), `pyyaml` 6.0.4 (`generator/config.yaml`),
  `jsonschema` 4.26.0 (validate the registry and every input schema).
- `generator/sql_introspect.py` reads the schema as `tb_reader` into `TableInfo`/`ColumnInfo`
  dataclasses, including enum values parsed from `CHECK (status IN (...))` constraints.
- `generator/tool_builder.py` builds 14 tools: `get_<table>_by_id` and `search_<table>` for
  all 5 tables, plus `create_`/`update_` for customers and orders (build-kit Phase 2).
  Searchable-column rules in ADR 0004.
- `generator/config.yaml`, `generator/generate.py` (CLI with `--check`),
  `generator/registry_schema.json`, generated `tools/registry.json` (ADR 0005).
- `tests/conftest.py` now holds the shared `seed_counts` fixture (moved from tests/demo_db).
- Docs switched to the build-kit file names (`docs/PHASE_PROMPTS.md`): `gateway/main.py`,
  `generator/sql_introspect.py`, `gateway/pii/`, `evals/run_evals.py`, etc.

**How it was verified**
- `uv run python -m generator.generate` -> "Wrote 14 tools"; `--check` -> up to date.
- `uv run pytest`: 90 passed (46 Phase 1 + 44 Phase 2). Phase 2 tests: registry validates
  against the schema; every table got both read tools; only customers/orders have write
  tools; generating twice gives identical text; committed file is current; every input
  schema is valid and closed, `limit` <= 50; PII columns are never filters; every
  description has an example call; unit tests for each searchable-column rule, type
  mapping, enum parsing and config typos.
- `uv run ruff check .` and `uv run ruff format --check .`: clean.

**Open issues**
- `tb_writer` may INSERT/UPDATE orders, order_items and invoices, but the build kit's
  write tools are for **customers** and orders. Phase 4 must grant INSERT/UPDATE on
  customers to `tb_writer` (and update `tests/demo_db/test_roles.py`).
- Descriptions are template text. Phase 6 measures and rewrites them, into an overrides
  file so `generate` doesn't overwrite them.
- Q3 (PII and latency targets) still open; recommended values apply.

---

## 2026-12-13: Phase 3, read-only MCP gateway

**What changed**
- Dependencies: `mcp` 2.3.0 (official SDK; major version 2, FastMCP renamed MCPServer),
  `fastapi` 0.168.0, `uvicorn` 0.56.0; dev: `httpx` 0.29.0 (health-check test).
- `gateway/settings.py`, `gateway/registry.py`, `connectors/postgres.py`,
  `gateway/pipeline.py`, `gateway/mcp_server.py`, `gateway/main.py` (see ARCHITECTURE).
- MCP endpoint: **`http://127.0.0.1:8000/mcp`** (Streamable HTTP, stateless, JSON responses).
- ADR 0006: SDK version, low-level `Server` vs `MCPServer`, transport options.
- `.env.example`: optional `TOOLBRIDGE_REGISTRY_FILE`.

**How it was verified**
- Read the installed SDK's README and source (`mcp/server/lowlevel/server.py`,
  `streamable_http_manager.py`, `mcp/client/client.py`) before writing MCP code.
- Manual: `uv run uvicorn gateway.main:app --port 8765`; `curl /healthz` ->
  `{"status":"ok","tools":10}`; raw `initialize` over curl -> protocol 2025-11-25;
  SDK `Client` listed 10 tools, `search_customers` returned 5 rows, `create_orders` was
  refused, a bad date got "is not a 'date'".
- `uv run pytest`: 121 passed (31 new: connector 12, registry loading 4, pipeline 11,
  MCP integration 4). `ruff check` and `ruff format --check`: clean.

**Open issues**
- Not yet done by me: connect Claude Code (`claude mcp add --transport http toolbridge
  http://127.0.0.1:8000/mcp`) and record the "more than 5 orders" demo.
- Results include PII (phone, email, PAN, Aadhaar) unmasked until Phase 5. Fake data
  only, localhost only.
- No auth: anyone on this machine can call the gateway. Phase 4.
- `tb_writer` grants still lack customers INSERT/UPDATE (needed by Phase 4 writes).

---

## 2026-12-13: Phase 4, guardrails (auth, policy, approvals, audit)

**What changed**
- No new dependencies (PyYAML, SQLAlchemy, jsonschema, mcp were already there).
- `gateway/auth.py` + `config/users.yaml`: `Authorization: Bearer <key>` -> `Caller(user,
  role)`; keys stored as SHA-256 hashes, compared with `hmac.compare_digest` against every
  user. CLI `python -m gateway.auth new-key <user> --role ...` prints a key once. Three demo
  users (`demo-viewer`, `demo-sales`, `demo-admin`); their raw keys are only in my `.env`.
- `gateway/policy.py` + `config/policies.yaml`: default-deny allow rules (role x access x
  tool pattern), strict loading (a malformed file stops the gateway), `approver_roles`.
  viewer reads; sales reads and may request create_customers/create_orders/update_orders;
  admin may request any write and is the only approver.
- `gateway/db.py`: the gateway's own tables `audit_log` and `approvals` in the `toolbridge`
  database, and `python -m gateway.db` (as admin) to create them plus role `tb_gateway`
  (SELECT/INSERT on audit_log only, so the log is append-only; SELECT/INSERT/UPDATE on
  approvals). New `.env` variable `TB_GATEWAY_PASSWORD`.
- `gateway/audit.py`: one row per call; arguments redacted (PII argument names plus
  Aadhaar/PAN/phone/email patterns in free text); error text redacted too.
- `connectors/postgres.py`: `preview_write` (SQL, bound parameters, rows touched now, read
  only) and `run_write` (one transaction). The writer connector logs in as tb_writer.
- `gateway/approvals/` (package; `__main__.py` is the CLI
  `python -m gateway.approvals list|show|approve|reject <id>`, key from
  `TOOLBRIDGE_API_KEY`): pending requests with a 24 h expiry; approve = conditional UPDATE
  claim, then the write as tb_writer -> `executed`/`failed`; reject; self-approval and
  non-approver roles refused.
- `gateway/pipeline.py` now takes a `Caller`: policy -> argument check -> approval (writes)
  or read; audit in `finally`; fails closed if the audit row cannot be written.
  `gateway/wiring.py` builds all parts for both the app and the CLI. `gateway/main.py`
  adds `ApiKeyGate` (401 + audit row before MCP runs); `gateway/mcp_server.py` reads the
  caller from `ctx.request.state` and lists only the caller's allowed tools.
- `demo_db/schema.sql`: tb_writer narrowed to INSERT/UPDATE on customers and orders (the
  write tables Phase 2 chose); role tests updated.
- ADRs 0007 (API keys, OAuth later), 0008 (YAML policy vs OPA), 0009 (approvals, previews,
  append-only audit). ARCHITECTURE diagrams/table, CLAUDE.md commands, README quick start,
  `.env.example` updated.

**How it was verified**
- Build kit acceptance: a viewer is denied `create_orders` and the denial is logged (over
  real MCP/HTTP: `test_viewer_is_denied_create_orders_and_the_denial_is_logged`); an
  approved write runs exactly once (`test_approved_write_runs_exactly_once`, and
  `test_two_approvers_at_once_still_run_the_write_once` with two threads); a rejected write
  never runs (`test_rejected_write_never_runs`).
- Plan checks: 401 + `unauthenticated` audit row for no/wrong key; policy matrix (5 roles x
  14 tools, hand-written expectations) and 11 broken policy files refused, gateway refuses
  to start on one; tool list filtered per role (10/13/14/0); pending write leaves the table
  unchanged; self-approval, non-approvers, expired and unknown ids refused; write runs as
  tb_writer; 10 calls of every kind -> exactly 10 audit rows (including a forced crash);
  tb_gateway cannot UPDATE/DELETE/TRUNCATE/DROP audit rows; API keys appear in no gateway
  table; connector methods take only `(binding, arguments)`.
- Mutation checks: removing `status = 'pending'` from the claim fails 3 approval tests;
  auditing only successful calls fails the audit and MCP tests; giving sales `"*"` writes
  fails the policy matrix. All reverted.
- Manual run (uvicorn on port 8765, SDK client with the demo keys): no key -> 401; viewer
  sees 10 tools and is denied `create_orders`; sales `update_orders` -> pending with the SQL
  preview; CLI: sales approve refused, admin approve -> executed, second approve refused
  ("not pending (it is executed)"), bad key -> exit 2; 7 audit rows matched.
- Found and fixed while testing: `serial` ids needed a sequence grant (switched to identity
  columns); the CLI saw two copies of `ApprovalError` when run with `-m` (moved the CLI to
  `gateway/approvals/__main__.py`); "+919812345678" in free text was redacted as an Aadhaar
  leaving the "+" (phone pattern now runs first, with a test).
- From an empty Docker volume: seed, `python -m gateway.db`, `generator.generate --check`
  (up to date), `uv run pytest`: **325 passed**; `ruff check` and `ruff format --check` clean.

**Open issues**
- Not yet done by me: connect Claude Code with a key per role
  (`--header "Authorization: Bearer <key>"`) and try a write end to end.
- Results and approval previews still show unmasked PII (fake data); Phase 5 masks them.
  Approval `list`/`show` are restricted to approver roles meanwhile.
- No key expiry/rotation; approvals are CLI-only until the Phase 8 admin UI.
- `tools/list` calls are not audited (only tool calls and approval actions are).

---

## 2026-12-13: Phase 5, PII masking

**What changed**
- Merged `phase-4` into `main` and pushed (`3579298`), then built Phase 5 on `phase-5`.
- New dependencies: `presidio-analyzer` and `presidio-anonymizer` 2.2.366 (PII detection
  and masking, asked for by the build kit). spaCy 3.8 comes with them; **no spaCy model is
  downloaded**, because all four recognizers are patterns (Presidio's "no_op" NLP engine).
- Checked the installed Presidio first: its Aadhaar recognizer rejects numbers starting
  with 0/1 (all our fakes), it has no Indian-mobile recognizer, and its email check would
  download the public suffix list. So `gateway/pii/recognizers.py` has our own Aadhaar
  (Verhoeff), PAN (holder-type letter), Indian mobile and an offline email recognizer.
- `gateway/pii/masking.py`: `PiiMasker` with hints (`XXXX XXXX 8901`, `XXXXXX234F`,
  `+91XXXXXX5678`, `a***@example.com`). `gateway/pii/verhoeff.py` moved from `demo_db/`.
- Pipeline step 5 masks rows, approval previews and error messages; the audit log now uses
  the same masker (replacing Phase 4's regexes) and is masked for every role; the
  approvals CLI masks unless the role may see PII. Masking time is logged
  (`gateway.pipeline`), and `gateway/main.py` now prints the gateway's own INFO logs.
- `config/policies.yaml`: new required `unmasked_pii_roles: [admin]`.
- `evals/pii_cases.yaml` (100 strings: 62 with PII, 38 without, many near misses; 70 dev /
  30 test) and `evals/score_pii.py` -> `evals/results/pii.json`.
- MCP server instructions mention masking; version 0.5.0. ADR 0010. ARCHITECTURE,
  BUILD_PLAN (current phase 6) and README updated.

**How it was verified**
- `uv run python -m evals.score_pii` (recognizers written before the cases, not changed
  after scoring). All 100 cases: aadhaar P 0.952 / R 1.000, pan 1.000 / 1.000, mobile
  0.923 / 0.960, email 1.000 / 1.000. All meet the targets (R >= 0.95, P >= 0.90).
  Test split: mobile recall **0.857** (1 miss: `09752714841`, leading trunk 0), the rest
  1.000. Wrong finds: a courier AWB and a tracking number (10 digits starting 7/9) and a
  UPI reference that passes the Verhoeff check. About 0.4 ms per string.
- Sweep test (`tests/gateway/test_pii_masking.py`): as viewer and as sales, every read tool
  (plus pages covering all 200 customers): no raw seeded phone/email/PAN/Aadhaar in any
  result or audit row. Also: admin sees raw values, admin with `unmasked_pii_roles: []`
  sees masked, previews and error messages masked, approvals keep raw values, masking
  time logged. Over real MCP/HTTP: viewer masked, admin raw.
- Mutation check: turning masking off in the pipeline fails 6 of the 9 masking tests;
  reverted.
- Manual run (uvicorn, demo keys): viewer and sales see `+91XXXXXX0807`-style values,
  admin sees raw; a sales `create_customers` preview is masked; `gateway.approvals show`
  as admin shows raw values, as sales is refused; log line "pii masking for
  search_customers took ..." appears. Masking 50 customer rows (the largest page): about
  30 ms median when warm, 60 ms on the first call.
- From an empty Docker volume: seed, `python -m gateway.db`, `generator.generate --check`,
  `uv run pytest`: **375 passed**; `ruff check` and `ruff format --check` clean.

**Open issues**
- Mobile numbers written with a leading 0 are missed; 10-digit reference numbers starting
  6-9 are masked as mobiles. Fixing either needs new test cases (no tuning on the test split).
- Names and addresses are not masked (would need a language model; the business needs them).
- Masking 50 rows costs ~30 ms; Phase 8 should measure the whole p95 overhead (target
  < 50 ms) and may skip strings with no digit or "@" (about 30% of them).
- Gateway start-up is ~4 s slower (importing Presidio/spaCy).
- Still open from Phase 4: connect Claude Code with a key per role and try it end to end.
- Before Phase 6: put `GEMINI_API_KEY` in `.env` yourself (never in chat).

---

## 2026-12-13: Phase 6, tool-selection evals (built; not yet run)

**What changed**
- Merged `phase-5` into `main` and pushed (`e5cd49a`); Phase 6 on `phase-6`.
- New dependency: `google-genai` 3.9 (Gemini API, named in PHASE_PROMPTS for the evals).
  New `.env` variables `GEMINI_API_KEY` and `GEMINI_MODEL` (placeholders in `.env.example`).
- `evals/tasks.yaml`: 50 requests (27 English, 13 Hinglish, 10 Kanglish), every one of
  the 14 tools at least once, expected tool and key arguments; 35 dev / 15 held-out.
- `evals/gemini.py`: the only `google-genai` user. Temperature 0, seed 0, function-calling
  mode ANY, automatic function calling off, 1,024 output tokens per call, a hard call limit.
- `evals/run_evals.py`: tool and key-argument accuracy, dev and held-out separate (and per
  language), `--repeats` for variance, `--max-calls` checked before the first call,
  `--dry-run`, `--list-models`; results with date, model and a hash of the descriptions.
- `generator/describe_tools.py`: rewrites descriptions of tools involved in **dev**
  failures (held-out records dropped on read) into `generator/description_overrides.yaml`,
  which `generator/generate.py` now applies (descriptions only; unknown tools are errors).
- ADRs 0011 (eval design) and 0012 (overrides file). ARCHITECTURE table and README (an
  evaluation results section: PII numbers, and an empty tool-selection table) updated.

**How it was verified**
- `uv run python -m evals.run_evals --dry-run`: 50 tasks, 50 planned calls under the limit
  of 60, all 14 tool declarations built by the SDK offline; without a key the real run
  stops with "Set GEMINI_API_KEY in .env first".
- Tests with a fake Gemini client (no API calls): perfect answers score 1.0; a wrong
  held-out answer moves only held-out scores; API errors score as misses; a run over the
  limit makes zero calls; the client refuses calls past its limit; requests use
  temperature 0, mode ANY and the registry's exact schemas; the rewriter sends no
  held-out request in any prompt (a mutation that let held-out failures in fails 2 tests).
- Overrides: only descriptions change, unknown tools and malformed files are errors,
  `generator.generate --check` still says the registry is up to date.

**Open issues (Phase 6 is not finished)**
- Needs `GEMINI_API_KEY` in `.env` (the user adds it themself). Then:
  1. `uv run python -m evals.run_evals --list-models`, pick one, set `GEMINI_MODEL`, and
     record it in ADR 0011.
  2. `uv run python -m evals.run_evals --out before` (baseline, logged here before rewriting).
  3. `uv run python -m generator.describe_tools`, review the overrides, then
     `uv run python -m generator.generate`.
  4. `uv run python -m evals.run_evals --out after`; keep the overrides only if held-out
     improves; fill in the README table.
  5. Optionally `--repeats 3 --max-calls 160` once, to measure run-to-run variance.
- Checked against the real API (first attempt below): Gemini accepts our JSON Schemas
  (`format: date`, `additionalProperties: false`) as `parameters_json_schema`.

**First baseline attempt (discarded)**
- `GEMINI_MODEL=models/gemini-3.8-flash`, `uv run python -m evals.run_evals --out before`
  took ~25 minutes: 3 calls got 503 "high demand", 26 got 429. The key is on the **free
  tier: 20 generate requests per model per day**. The 21 answered requests (all dev)
  scored 20 right (the miss: "Do we sell toor dal?" searched `name: "toor"`). No held-out
  answers, so the results file was deleted, not used as a baseline. No money was spent.
- Fixed in the runner: a 429 now stops the run at once and writes nothing; a 503 is
  retried twice (10 s, 30 s; every try counts towards `--max-calls`); progress per task;
  results carry `complete`, and `describe_tools` refuses incomplete results. 6 new tests.
- To finish Phase 6, a full cycle needs about 115 requests on one model in one day:
  enable billing on the key's project, or use a model whose free daily limit is larger.

**Baseline (before any rewriting), 2026-12-13 11:27 UTC**
- Model `models/gemini-3.5-flash-lite` (free tier: 15 requests a minute, so `--pace 5`).
  `uv run python -m evals.run_evals --out before --pace 5`: 50 calls, complete, no errors.
  An earlier try without `--pace` stopped at task 15 on the per-minute limit (nothing written).
- Dev (35): tool 0.914, args 0.886. Held-out (15): tool 0.867, args 0.867.
- Dev misses: "Customer 63 avara orders thorisi" -> get_customers_by_id; "Order 55 ko cancel
  kar do" -> get_orders_by_id; "Change the city of customer 90 to Hassan" -> update_orders;
  "Saare spices products ki list do" -> right tool, `category: "spice"`.
  (Held-out misses are not looked at here; they are in evals/results/before.json.)

**Rewrite, review and after (2026-12-13)**
- `uv run python -m generator.describe_tools --pace 5`: 6 tools involved in the 4 dev
  failures got new descriptions (get_customers_by_id, get_orders_by_id, search_orders,
  search_products, update_customers, update_orders).
- Review (by Claude, as the reviewer step), applied before regenerating:
  - three example calls reused dev-task values (`customer_id: 63`, `id 90 -> Hassan`,
    `id 55 -> cancelled`); replaced with neutral ones so dev scores are not inflated;
  - removed a sentence telling the model to search "spice" for "spices" (advice tuned to
    one dev miss);
  - "before-and-after preview" corrected to "a preview of the change" (the preview shows
    the SQL and the current rows);
  - `clean()` now turns the answer into one plain paragraph (no line breaks or *emphasis*).
- Mistake on the way: my first review script emptied the overrides file before saving,
  and the save failed, losing the proposals. I restored the file from git and reran the
  rewriter (6 calls); at temperature 0 it gave the same text.
- `uv run python -m generator.generate` (6 description lines changed in the registry),
  then `uv run python -m evals.run_evals --out after --pace 5`: complete, no errors.

| | Dev tool | Dev args | Held-out tool | Held-out args |
|---|---|---|---|---|
| before | 0.914 (32/35) | 0.886 (31/35) | 0.867 (13/15) | 0.867 (13/15) |
| after | 1.000 (35/35) | 0.971 (34/35) | 1.000 (15/15) | 1.000 (15/15) |

- Held-out improved, so the overrides are **kept** (BUILD_PLAN check 3). The remaining dev
  miss: "Saare spices products ki list do" -> `category: "spice"` (a partial-match search
  that would return the same rows; the scorer counts it wrong).
- Variance: `--split held_out --repeats 3` with the new descriptions: 15, 14, 15 (mean
  0.978, min 0.933, max 1.0; 47 calls including 2 retries after 503s). The one flip:
  "Order 77 na confirmed anta maadi" -> `get_orders_by_id`. So temperature 0 is not fully
  deterministic; differences of one task are noise.
- API use today: about 175 requests on the free tier (no charge).

**Open issues**
- Scoring is exact on key arguments; for "contains" filters a shorter fragment ("toor",
  "spice") returns a superset and could reasonably count as right. Changing the scorer
  now would mean tuning the metric after seeing results; consider it with new tasks.
- 15 held-out tasks is small; a larger held-out set would make before/after differences
  more meaningful.
- Lessons that hold for every tool ("do not use get_* to change data") could move into
  `generator/tool_builder.py` so they do not depend on overrides.

## 2026-12-13: Phase 7, a second customer system (ERPNext)

Branch `phase-7`. The user chose real ERPNext (not a fake REST service) and the `demo_`
underscore prefix for tool names.

**What changed**
- Registry format 2 (ADR 0014): a `systems` map, and each tool has a `system` and a
  `<system>_` name. The 14 Postgres tools are now `demo_*`; `config/policies.yaml`,
  `generator/description_overrides.yaml` and `evals/tasks.yaml` were renamed to match.
- `generator/openapi_parser.py` turns an OpenAPI 3.1 spec into tools (GET = read, other
  methods = write). `connectors/erpnext/openapi.yaml` is a hand-written spec for 9 ERPNext
  operations (ADR 0013), with `generator/openapi_systems.yaml` naming the response field.
- `connectors/http.py` runs those tools with the gateway's own API key;
  `connectors/base.py` is the interface it shares with the Postgres connector.
- Gateway: `TOOLBRIDGE_SYSTEMS` (default `demo`) picks the systems; `gateway/wiring.py`
  builds a reader and a writer connector per system. In `gateway/pipeline.py` and
  `gateway/approvals/__init__.py` the only change is choosing the connector by the tool's
  system (`readers[tool.system]`). The policy, approval, masking and audit steps are
  untouched. BUILD_PLAN check 3 asked for "no pipeline code changes"; that one-line lookup
  was unavoidable once two systems exist, and is recorded here and in ADR 0014.
- `gateway/audit.py`: ERPNext's PII argument names (`mobile_no`, `email_id`, `tax_id`) are
  redacted in the audit log like the demo's.
- `docker-compose.yml`: ERPNext v16.63.0 under the optional `erpnext` profile, based on
  frappe_docker's `pwd.yml`, without the scheduler and second worker. Only nginx is
  published, on 127.0.0.1:8080. `ERPNEXT_DB_ROOT_PASSWORD` and `ERPNEXT_ADMIN_PASSWORD`
  are required, because a fallback password would be weak. docker compose checks them even
  with the profile off, so I generated random values into the local `.env`, never printed.
- `connectors/erpnext/setup.py` (ADR 0015): turns ERPNext telemetry off, runs the setup
  wizard (fake company "Chamundi Wholesale Traders", India/INR), and creates the roles
  ToolBridge Reader / Writer and users `toolbridge-{reader,writer}@example.com`. It writes
  their keys into `.env` without printing them. It also loads `demo_db/erpnext_seed.py`:
  7 item groups, 20 items, 25 customers, 20 sales orders (12 submitted).
- MCP server instructions mention both prefixes; version 0.7.0. The eval runner keeps to
  `demo_*` tools so its scores stay comparable with Phase 6.
- No new Python dependencies: httpx was already installed. Docker images:
  frappe/erpnext:v16.63.0 (7.4 GB unpacked), mariadb:11.8, redis:6.2-alpine.

**How it was verified**
- Field names in the spec were checked against the running ERPNext's DocType metadata
  (`frappe.desk.form.load.getdoctype`). This caught that v16 Sales Order statuses include
  "To Pay" and not "Closed". Customer and Sales Order sort by `creation DESC`, so "newest
  first" in the descriptions is correct.
- Reviewing the parser's snapshot caught a bug: a POST got `current_state_path` set to its
  list path, so a create preview would have run a list GET. Fixed: only PUT, PATCH and
  DELETE preview the current record.
- `tests/generator/test_openapi_parser.py` (20): snapshot of a fixture spec, deterministic
  output, read/write by method, `$ref` inlining, refusals of unsupported specs, ERPNext
  spec gives 9 valid tools, no PII filters.
- `tests/connectors/test_http.py` (15, fake transport): JSON query encoding, path values
  percent-encoded (`../` cannot escape; a mutation removing `safe=""` fails a test),
  tracebacks never in error text, previews send no writes. No passthrough: every outgoing
  request carries only the service header; caller keys never appear; `HTTP_PROXY` ignored.
- `tests/gateway/test_erpnext_end_to_end.py` (9, real ERPNext, skipped when it is not
  running): one gateway lists `demo_*` and `erpnext_*`; viewers see no write tools; service
  accounts are the gateway's own. Mobile and email are masked for viewers, raw for admins.
  Filtering by `mobile_no` is refused. Default-deny works for sales on `update_customer`
  and for an unknown role, with audit rows. Sales `create_customer` stays pending (nothing
  in ERPNext), sales cannot approve, and an admin's approval runs it as the writer (`owner =
  toolbridge-writer@example.com`). Audit rows hold no raw PII. An admin cannot approve their
  own update; a missing customer is refused before approval.
- Directly: the reader API user's create attempt gets 403 from ERPNext.
- MCP smoke test (uvicorn with `TOOLBRIDGE_SYSTEMS=demo,erpnext`, a throwaway viewer key):
  the viewer sees 16 tools (6 ERPNext, no writes). `erpnext_list_customers` returns masked
  mobile and email. `erpnext_create_customer` is refused by policy. Masking took 34 ms for
  the first call, 0.3 ms after.
- `uv run pytest`: 541 passed (43.9 s, ERPNext running). `uv run ruff check .` and
  `ruff format --check .` are clean. `generator.generate --check` is up to date.
  ERPNext stack memory: about 600 MB.

**Open issues**
- The Phase 6 eval numbers were measured before the `demo_` rename. A re-run (about 50 free
  Gemini calls) would confirm the prefix changes nothing. No eval covers the ERPNext tools'
  filter syntax yet.
- Not checked from the Claude Code app itself; the MCP smoke test used the same SDK client
  the integration tests use.
- Upgrading the ERPNext image means re-checking the spec against the DocType metadata.
- Sales orders are created as Draft; submitting them is not a tool.

## 2026-12-13: Phase 8, admin UI, latency, deployment, final README

Branch `phase-8`. The user chose FastAPI + HTMX for the admin UI and Render for hosting;
the Render account and the deploy itself are theirs.

**What changed**
- Per-stage timing in `gateway/pipeline.py`: a small `StageTimer` (policy, approval
  request, execute, masking, audit, total) and an optional `on_timings` hook, off in
  production. The policy part of `_run` moved into `_check` so it can be timed as a unit.
- `evals/latency.py`: 200 read calls (after 20 warm-up) three ways, one at a time, as a
  viewer: the Postgres connector alone, `pipeline.run_call` with per-stage times, and a
  real MCP client over HTTP to uvicorn. Nearest-rank p50/p95 in `evals/results/latency.json`.
- Admin UI `gateway/admin/` (ADR 0016): approvals with approve/reject (HTMX, falls back to
  plain forms), audit log with filters (bound parameters), tools with the roles allowed to
  call them, the policy file. Approver roles only; in-memory session token in an
  HttpOnly, SameSite=Strict cookie; CSRF token on every POST; strict CSP. HTMX 2.0.11 is
  vendored, checked against npm's sha512. The interactive `/docs` pages are turned off.
- Deployment (ADR 0017): two-stage `Dockerfile` (non-root, `--no-dev`, allow-list
  `.dockerignore`), `render.yaml` (Docker web service + Postgres 16, free, singapore), and
  `deploy/render_setup.py`, which sets up the managed database from the laptop over TLS.
  `TOOLBRIDGE_PUBLIC_HOST` lets the MCP SDK's Host check accept the deployed hostname;
  `PGSSLMODE` (libpq) is documented. `.env.render.example` is the deploy env template.
- README rewritten: problem, demo table (the GIF is still to record; shot list in
  `docs/DEMO.md`), mermaid diagram, quick start, results, deploy steps, limitations, next
  steps. Its results tables are generated from `evals/results/` by
  `evals/results_table.py`, and a test fails if they drift.
- Dependencies: `jinja2` and `python-multipart` are now direct (they were only transitive);
  `httpx` moved from dev to runtime (see below). Gateway version 0.8.0.
- Fixed in passing: two tests checked for unprefixed `create_`/`update_` names and passed
  vacuously after the Phase 7 rename. `tests/test_no_secrets.py` failed in a fresh clone
  for optional keys left at their placeholder.

**How it was verified**
- Latency (sequential, this laptop, Postgres in Docker): gateway overhead p50 4.01 ms,
  p95 16.13 ms; over MCP/HTTP vs the query alone p50 7.04 ms, p95 17.36 ms. Target p95 <
  50 ms met. Masking dominates the p95 (searches return up to 20 rows); policy < 0.2 ms.
- Admin UI tests (`tests/gateway/test_admin_ui.py`, 11): pages need a session; viewer and
  sales get 403 and unknown keys 401, all audited without the key; cookie flags; an admin
  approves a sales request end to end and the order changes; no CSRF token means nothing
  is approved; self-approval refused; reject; SQL-ish filter values match nothing;
  security headers; sign-out. In the browser pane: sign-in, the approvals card, an HTMX
  reject swapping the card in place, audit filter and tools page, with no console (CSP)
  errors.
- Host check tests (12): the public host and localhost accepted, other Hosts 421, other
  Origins 403, and hostname parsing.
- Image: built; none of the 16 `.env` secret values appear in `docker history` or in any
  file in the image; no `.env` or users file inside; runs as `toolbridge`; 685 MB (Presidio's
  spaCy/numpy/phonenumbers); about 130 MB of memory. Running it with only runtime variables:
  health 200; no key 401; public Host 200, foreign Host 421; viewer results masked; viewer
  write refused; viewer key refused by the admin UI (403); without the users file it does
  not start. The first container runs found two real bugs: `httpx` was a dev-only
  dependency, and `generator/registry_schema.json` was missing from the image.
- Render rehearsal: a fresh Postgres 16 whose admin has only CREATEDB and CREATEROLE (not
  superuser) and owns `toolbridge`, like a managed database. `deploy.render_setup` ran
  twice (create, then re-run), refused an env file missing a value and an admin without
  CREATEROLE. Least privilege held: reader cannot INSERT, writer cannot DELETE, gateway
  cannot DELETE audit rows, neither crosses databases. The image served a tool call from it
  and wrote one audit row.
- `render.yaml` validates against Render's published JSON Schema (which also rejects a
  wrong region or database property).
- Newcomer check: a fresh clone in another folder, following the README's quick start
  word for word (only passwords and a free port set): Postgres healthy, seed, gateway DB,
  569 passed / 14 skipped, keys made, viewer search masked, sales update pending, admin
  sign-in, sales sign-in 403, approvals CLI lists it. Torn down afterwards.
- `uv run pytest`: 586 passed (39 s). `ruff check .` and `ruff format --check .` clean.
  `generator.generate --check` and `evals.results_table --check` up to date.

**Open issues**
- Not yet deployed: needs the author's Render account (README "Deploy"). Then check
  acceptance item 3 on the real service: HTTPS, Claude Code connects with the viewer key,
  auth required; and add the URL and the public viewer key to the README.
- The demo GIF is not recorded yet (`docs/DEMO.md`).
- Render's docs do not say what the default database user may do; the setup script checks
  CREATEDB/CREATEROLE and stops clearly if they are missing.
- The free Render database expires after 30 days.
- Still open from Phase 7: re-run the tool-selection evals with the `demo_` names.

## 2026-12-14: Fix, favicon requests filled the audit log

Branch `fix-favicon-audit`. Running the gateway locally and opening the admin UI showed
`GET /favicon.ico 401` in the log: every browser page view sent it through the API-key
gate, which wrote an "unauthenticated" audit row for something that is not an access
attempt.

**What changed**
- `gateway/main.py`: `/favicon.ico` answers 204 before the gate. Every other unknown path
  still goes through the gate and is audited.
- `tests/gateway/test_pipeline.py`: the Phase 8 timing test rejects the request it makes,
  so running the tests no longer leaves a pending approval in the local database.

**How it was verified**
- New test: favicon 204 with no audit row; `/robots.txt` still 401 with one
  "unauthenticated" row.
- On the running gateway: a favicon request and a real browser sign-in added 0
  "unauthenticated" rows (2 per two page views before).
- `uv run pytest`: 587 passed. `ruff check .` and `ruff format --check .` clean.

## 2026-12-14: Deployed to Render

Branch `docs-live-deploy` (docs only). The gateway is live at
<https://toolbridge-demo.onrender.com>, built by Render from `main` at `4fed1f8` with the
Blueprint in `render.yaml` (free web service and free Postgres 16, region singapore). The
database expires on 2027-01-13 (free plan).

**What was done**
- Keys: viewer (`demo-public`), sales (`demo-sales`) and admin keys made on the laptop
  with `gateway.auth new-key`; only their hashes went to Render, as the Secret File
  `users.yaml`. The three `TB_*` role passwords were generated into `.env.render`
  (git-ignored, mode 600) and entered in the Blueprint form by the author.
- `uv run python -m deploy.render_setup --env-file .env.render` over TLS: created
  `customer_demo` (200 customers, 100 products, 1000 orders, 3009 order items, 627
  invoices) and, in `toolbridge`, the `audit_log` and `approvals` tables and the
  `tb_gateway` role. Then a manual deploy.
- Lock-down: the `tb_admin` password was shown on screen during setup, so the database
  admin login was retired: a new default credential `tb_owner` was created and `tb_admin`
  deleted (Render revokes the original user's login and keeps what it owns). The
  `0.0.0.0/0` inbound rule was removed, so no outside address can connect.
- README: live-demo line; deploy steps now make a sales key, say to copy the Password
  field rather than the URL, and add step 6 (retire the admin login, block outside access).

**How it was verified** (from the laptop, with an MCP client over Streamable HTTP, the
transport Claude Code uses; keys read from a private file and never printed)
- `GET /healthz`: 200, `{"status":"ok","tools":14}` (demo system only).
- `POST /mcp` without a key: 401. `GET /favicon.ico`: 204.
- Viewer: 10 tools, none of them writes; `demo_search_customers` for Mysuru returned
  masked values (`+91XXXXXX7147`, `XXXXXX875G`, `y***@example.com`);
  `demo_update_orders` refused: `Role 'viewer' may not call demo_update_orders`.
- Sales: 13 tools; `demo_update_orders` on order 12 returned `pending_approval`.
- Admin UI: sign-in with the admin key 303 with a session cookie; with the viewer key 403.
- After the lock-down: logging in as `tb_admin` with the old password is refused; an
  outside connection to the database is dropped; all the checks above pass again.
- Phase 8 acceptance item 3 (HTTPS, MCP client connects, auth required) passes on the real
  service; "no secrets in the image" was checked on the same Dockerfile in Phase 8.

**Open issues**
- Two pending approvals (#1, #2, order 12 to "shipped") were left by the checks, for the
  author to approve and reject in the admin UI.
- Claude Code itself has not been connected to the live URL yet (the same transport was
  tested); the command is in the README.
- The demo GIF is not recorded yet (`docs/DEMO.md`).
- Still open from Phase 7: re-run the tool-selection evals with the `demo_` names.

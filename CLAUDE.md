# ToolBridge

ToolBridge is a gateway that turns an existing database or REST API into MCP tools that
AI agents can call safely. A generator reads a Postgres schema (later an OpenAPI spec) and
writes tool definitions to `tools/registry.json`. The gateway is an MCP server (Streamable
HTTP, mounted in FastAPI) that serves those tools, and every call goes through the same
fixed pipeline: auth -> policy (default-deny) -> approvals for writes -> parameterised
execution -> PII masking -> audit log. The demo target is a fake Postgres database for a
small Mysuru wholesale distributor. This is a student portfolio project: **clarity beats
cleverness**, and the author must be able to explain every file.

## Repo layout

```
CLAUDE.md          this file: rules and commands for every session
README.md          project overview for visitors
docker-compose.yml Postgres 16 (demo customer DB + gateway's own DB)
pyproject.toml     dependencies and tool config (pytest, ruff)
.env.example       every environment variable, with safe placeholder values
docs/              ARCHITECTURE.md, BUILD_PLAN.md, BUILD_LOG.md, decisions/ (ADRs)
demo_db/           schema SQL and Faker (en_IN) seed script for the demo customer system
generator/         reads a Postgres schema and OpenAPI specs -> writes tools/registry.json
gateway/           FastAPI app + MCP server + the call pipeline (auth, policy, approvals, pii, audit)
config/            users.yaml (API key hashes -> user, role) and policies.yaml (allow rules)
tools/             generated registry.json and its JSON Schema; never hand-edit registry.json
connectors/        code that talks to target systems: Postgres, HTTP (ERPNext spec and setup)
evals/             plain-language tasks with expected tool + args; eval runner and results
deploy/            one-time setup of the deployed (Render) database; Dockerfile and render.yaml at the root
tests/             pytest tests, mirroring the folders above (tests/gateway/, tests/generator/, ...)
```

## Current status

See `docs/BUILD_PLAN.md` for the phase we are in, `docs/PHASE_PROMPTS.md` for each phase's prompt, and its acceptance checks, and read the
last entry of `docs/BUILD_LOG.md` before starting work. Commands below become usable from
Phase 1 (pyproject.toml, docker-compose.yml) and Phase 3 (the gateway) onward.

## How to run, test and lint

Python is pinned to 3.12 with `uv` (the system Python is newer than some dependencies,
such as spaCy for Presidio, support). `uv` creates and manages `.venv` for us.

```bash
cp .env.example .env                 # then fill in local values; .env is git-ignored
docker compose up -d                 # start Postgres 16; wait for "healthy" in docker compose ps
uv sync                              # install dependencies (including dev tools) into .venv
uv run python -m demo_db.seed        # create schema and load fake data (Phase 1)
uv run python -m generator.generate  # regenerate tools/registry.json (--check: is it current?)
docker compose --profile erpnext up -d          # optional: ERPNext, the second system (Phase 7)
uv run python -m connectors.erpnext.setup       # ERPNext wizard, service accounts, fake data
uv run python -m gateway.db          # create the gateway's tables and tb_gateway role (Phase 4)
uv run uvicorn gateway.main:app --host 127.0.0.1 --port 8000   # run the gateway (Phase 3)
uv run python -m gateway.auth new-key <user> --role viewer|sales|admin   # prints a key once
TOOLBRIDGE_API_KEY=<admin key> uv run python -m gateway.approvals list|show|approve|reject <id>
# admin UI (approvers only): http://127.0.0.1:8000/admin                       (Phase 8)
uv run python -m evals.latency                 # gateway overhead -> evals/results/latency.json
uv run python -m evals.results_table --write   # README results tables from evals/results/
docker build -t toolbridge .                   # the deployable image (no secrets inside)
uv run python -m deploy.render_setup --env-file .env.render   # one-time Render DB setup
```

```bash
uv run pytest                        # all tests (needs the database running)
uv run pytest tests/gateway -x       # one area, stop at first failure
uv run ruff check .                  # lint
uv run ruff format .                 # format (use --check in CI)
```

Connect Claude Code to a running gateway (Phase 4+ needs an API key):
`claude mcp add --transport http toolbridge http://127.0.0.1:8000/mcp --header "Authorization: Bearer <key>"`

## Rules for every session

**Working style**
- Work in small steps. After each step, run the relevant tests (`uv run pytest ...`) and
  `uv run ruff check .`. Do not start the next step while tests are red.
- Only work on the current phase in `docs/BUILD_PLAN.md`. If something from a later phase
  is needed, stop and ask.
- Prefer plain, readable code over clever code: explicit names, small functions, no
  metaprogramming, no premature abstraction. Add a comment when the *why* isn't obvious.
- Every module starts with a docstring saying **what it does** and **what calls it**, e.g.
  `"""Checks a call against config/policies.yaml. Called by gateway.pipeline.run_call()."""`

**Documentation**
- Update `docs/ARCHITECTURE.md` whenever a module is added, moved or renamed.
- Record each significant design choice in `docs/decisions/NNNN-title.md` using
  `docs/decisions/0000-template.md` (context, options considered, decision, consequences).
  Number ADRs in order; never renumber or delete one. Supersede it with a new ADR instead.
- At the end of every session, append to `docs/BUILD_LOG.md`: date, what changed, how it
  was verified (commands and results), open issues.

**Secrets and config**
- Never commit secrets. All config comes from environment variables loaded from `.env`.
- Keep `.env.example` current: every variable the code reads is listed there with a
  placeholder value and a one-line comment.
- `config/users.yaml` stores **hashes** of API keys, never raw keys.

**Security invariants (tests must cover each one)**
- Policy is **default-deny**: a call is allowed only if a rule in `config/policies.yaml`
  explicitly allows that role x tool x read/write. Unknown tool, unknown role, missing
  rule or a config error all mean deny.
- Never pass the caller's token or API key through to the target system. Connectors use
  the gateway's own service credentials from `.env`; they never receive request headers.
- Write tools never run directly: they create a pending approval with a dry-run preview.
  Only an approval by a different user with an approver role executes them.
- Parameterised queries only. User-supplied values are always bound parameters. Table and
  column names come only from the registry and are checked against the real schema;
  never build SQL by formatting user input into a string.
- Every call writes exactly one `audit_log` row, including unauthenticated, denied and
  failed calls. Arguments in the audit log are PII-redacted.
- Read tools use a database role that can only `SELECT`.

**Data**
- Use only fake data generated by Faker (`en_IN`) in `demo_db/`. Never use or paste real
  personal data (names, phones, Aadhaar, PAN, emails) in code, tests, fixtures or docs.
  Fake emails use the reserved `example.com` domain.

**Dependencies and the MCP SDK**
- The MCP spec changed in 2026. Before writing MCP code, check the installed `mcp`
  package version (`uv pip show mcp`) and read that version's docs/source; do not copy
  older examples from memory. Record the version and API used in an ADR.
- Add a dependency only when needed, with `uv add <pkg>` (or `uv add --dev <pkg>`), and
  say why in the BUILD_LOG entry.

**Git**
- Small commits with clear messages, one logical change each. Never commit `.env`,
  database dumps or eval results containing API responses with secrets.

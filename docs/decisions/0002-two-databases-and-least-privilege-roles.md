# 0002: Two databases in one container, and least-privilege database roles

- **Date:** 2026-12-13
- **Status:** accepted
- **Phase:** 1

## Context

The gateway needs a target system to read from (the fake distributor's data) and, from
Phase 4, a place to keep its own data (`audit_log`, `approvals`). It also needs database
credentials for running tools. CLAUDE.md requires that read tools use a role that can only
`SELECT`, and that writes run only after approval. For a student project, local setup must
stay one command (`docker compose up -d`) and cheap on RAM.

## Options considered

1. **One database, one schema, gateway connects as the superuser.** Simplest. But the audit
   log would live inside the system it audits, and any bug (or SQL injection) in a read tool
   could write or drop tables. Rejected.
2. **Two Postgres containers** (customer system and gateway). Realistic separation, but two
   services, two volumes, two ports and twice the memory, for no extra learning.
3. **One Postgres 16 container with two databases** (`customer_demo`, `toolbridge`), plus two
   login roles on the customer database: `tb_reader` (SELECT only) and `tb_writer` (SELECT,
   plus INSERT/UPDATE on `orders`, `order_items`, `invoices`; no DELETE anywhere).

## Decision

Option 3. One container keeps setup simple, separate databases keep the gateway's data apart
from the target system, and the database itself enforces "reads cannot write", so a bug in
gateway code cannot get around it.

How it is built:
- `docker-compose.yml` creates `toolbridge` (from `POSTGRES_DB`) and runs
  `demo_db/initdb/01-create-databases.sql` once on an empty volume, which creates
  `customer_demo` and revokes `CONNECT` from `PUBLIC` on all three databases
  (`customer_demo`, `toolbridge`, `postgres`).
- `demo_db/schema.sql` (run by every seed) creates the roles if missing, grants `CONNECT`
  on `customer_demo` only to them, revokes the default `PUBLIC` rights on schema `public`,
  and grants table privileges. Neither role owns a table, so neither can `DROP`/`ALTER`.
- Passwords live only in `.env`. `seed.py` sets them with `ALTER ROLE ... PASSWORD`,
  composed with `psycopg.sql.Literal` because utility statements cannot take bound
  parameters. Postgres is published on `127.0.0.1` only.

## Consequences

- Tests prove the boundary: `tb_reader` gets `InsufficientPrivilege` on INSERT, UPDATE,
  DELETE, TRUNCATE, DROP and CREATE, and cannot connect to `toolbridge`; `tb_writer` can
  insert/update orders but cannot DELETE or change customers/products.
- Which tables `tb_writer` may change is decided here, ahead of Phase 2's write-tool
  allowlist (open question Q2). If Q2's answer adds write tools for other tables, update the
  grants in `schema.sql` and the role tests.
- The gateway's own role for the `toolbridge` database is not created yet (Phase 4).
- The init script runs only on an empty volume. Changing it needs
  `docker compose down -v` (which deletes the data; reseeding restores it).
- `docker-compose.yml` uses the floating `postgres:16` tag, so a fresh pull may get a newer
  16.x minor version.

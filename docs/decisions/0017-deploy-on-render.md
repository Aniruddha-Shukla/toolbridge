# 0017: Deploy the public demo on Render with Docker

- **Date:** 2026-12-13
- **Status:** accepted
- **Phase:** 8

## Context

Phase 8 deploys the gateway with a managed Postgres and demo data only, reachable over
HTTPS, with a public demo key that is a viewer key and no secrets in the image. The budget
is a student's: free tiers, and an account the author creates and controls. The gateway
needs two databases (customer_demo, toolbridge) on one Postgres server and three
least-privilege roles (tb_reader, tb_writer, tb_gateway).

## Options considered

1. **Render**: Docker web service + managed Postgres, both with free plans, described in
   one `render.yaml` Blueprint; HTTPS on `*.onrender.com` automatically. Free limits: the
   service sleeps after 15 idle minutes (about a minute to wake), 512 MB RAM; the free
   database has 1 GB, 256 MB RAM, no backups and expires after 30 days. No shell or
   pre-deploy command on the free plan.
2. **Fly.io**: Docker apps close to users, managed Postgres. Pros: no sleep, more control.
   Cons: needs a payment method on the account; managed Postgres is a paid product.
3. **Gateway on Render, database on another free provider** (e.g. Neon, Supabase). Pros:
   databases that do not expire. Cons: two accounts, traffic over the public internet,
   and a second provider's rules about roles and multiple databases to learn.

## Decision

Option 1, chosen by the author. The pieces:

- **`Dockerfile`**: two stages; dependencies installed from `uv.lock` with `--no-dev`,
  then copied with the code into `python:3.12.15-slim`; runs as a non-root user; listens
  on `$PORT`. `.dockerignore` is an allow-list (ignore everything, then name what to
  copy), so `.env`, keys and any secret file Render places in the build context never
  reach the image.
- **`render.yaml`**: region singapore (closest to India). The service gets only the
  database's internal **host and port** (`fromDatabase`), the three gateway role passwords
  (`sync: false`: typed into Render once, never in the repo), `TOOLBRIDGE_SYSTEMS=demo`,
  and the users file as a Render **Secret File** at `/etc/secrets/users.yaml`. It never
  gets the database admin's password or connection string.
- **`deploy/render_setup.py`**: since the free plan has no shell, the database is set up
  once from the laptop over the external URL. It reuses `demo_db.seed` and
  `gateway.db.set_up`, forces TLS (`PGSSLMODE=require`) for any non-local host, refuses
  placeholder or short passwords, requires every value to be in the deploy env file (so
  the local `.env` can never fill a gap), and checks the admin has CREATEDB and CREATEROLE
  before changing anything.
- **Host check**: the MCP SDK's DNS-rebinding protection allows only localhost Host headers
  unless told otherwise. `TOOLBRIDGE_PUBLIC_HOST` adds exactly the service's own hostname
  (and its https origin); the protection stays on.
- **Users**: the public key is a viewer key (reads only, personal data masked). The
  author's admin key for the deployed admin UI is in the same Secret File, by hash.

## Consequences

- Verified locally before any deploy: the image has no `.env` value in `docker history` or
  in any file; with only the runtime variables it serves `/healthz`, answers MCP for the
  public host and refuses others (421), masks PII for the viewer and refuses its writes;
  it fails to start without the users file; it uses about 130 MB of memory. A rehearsal on
  a fresh Postgres 16 whose admin is *not* a superuser (CREATEDB, CREATEROLE only, like a
  managed database) ran the setup twice and kept every least-privilege check.
- Not verified: Render itself (the account is the author's). Render's docs do not state
  the default user's privileges; the setup script checks and stops with a clear message if
  they are missing.
- The free database expires after 30 days; restoring the demo means a new database and
  one run of the setup script. Upgrading the database plan removes the expiry.
- Building the container caught a real bug: `httpx` was declared only as a dev dependency,
  so a `--no-dev` install could not import the HTTP connector. It is now a runtime
  dependency.

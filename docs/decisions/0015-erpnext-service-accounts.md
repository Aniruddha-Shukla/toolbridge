# 0015: ERPNext service accounts and setup

- **Date:** 2026-12-13
- **Status:** accepted
- **Phase:** 7

## Context

For Postgres the gateway uses two roles: `tb_reader` (SELECT only) and `tb_writer`
(INSERT/UPDATE on two tables, used only for approved writes). ERPNext needs the same
least-privilege split, and a fresh ERPNext needs its setup wizard and some fake data
before it is useful. ERPNext authenticates API calls with a per-user key and secret.

## Options considered

1. **Use the Administrator's API key** for everything. Pros: no setup. Cons: the gateway
   could do anything in ERPNext; a bug or a prompt injection that slipped past the policy
   would have no second line of defence.
2. **Standard ERPNext roles** (e.g. Sales User) for both accounts. Cons: the reader could
   still write; Sales User can read far more than three DocTypes.
3. **Two custom roles with exactly the rights the tools need.** Pros: mirrors
   tb_reader/tb_writer; ERPNext itself refuses anything else.

## Decision

Option 3. `uv run python -m connectors.erpnext.setup` logs in as Administrator once and:

- turns off ERPNext's usage telemetry, then completes the setup wizard with a fake company;
- creates role **ToolBridge Reader** (read on Customer, Item, Sales Order) and user
  `toolbridge-reader@example.com`, and role **ToolBridge Writer** (read, write, create on
  Customer and Sales Order; read on Item; no delete, submit or cancel) and user
  `toolbridge-writer@example.com`. Roles are added through Frappe's permission manager,
  which keeps ERPNext's standard permissions for those DocTypes;
- writes both users' keys into `.env` (git-ignored; never printed), rotating them if run
  again;
- loads fake data from `demo_db/erpnext_seed.py` (Faker en_IN; example.com emails).

The Administrator password is only used by this setup command; the gateway never sees it.

## Consequences

- Checked against the real ERPNext: the reader's attempt to create a customer is refused
  by ERPNext with 403, and approved writes show `owner = toolbridge-writer@example.com`.
- The Docker profile needs `ERPNEXT_DB_ROOT_PASSWORD` and `ERPNEXT_ADMIN_PASSWORD` in
  `.env`; docker compose checks them even when the profile is off, so `.env.example`
  lists placeholders.
- The ERPNext image is large (7.4 GB unpacked) and the stack uses about 600 MB of RAM;
  it stays optional (`docker compose --profile erpnext`).

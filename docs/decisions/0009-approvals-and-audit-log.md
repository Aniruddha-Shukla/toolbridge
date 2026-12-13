# 0009: Write approvals with dry-run previews, and an append-only audit log

- **Date:** 2026-12-13
- **Status:** accepted
- **Phase:** 4

## Context

CLAUDE.md: write tools never run directly; they create a pending approval with a dry-run
preview, and only an approval by a different user with an approver role runs them. Every
call writes exactly one audit row, including unauthenticated, denied and failed calls,
with PII-redacted arguments. The build kit adds: the preview shows "the SQL and the rows it
would touch", and a CLI `python -m gateway.approvals list|approve|reject <id>`. Acceptance:
an approved write runs exactly once; a rejected write never runs.

## Options considered

For the preview:
1. **Run the write in a transaction and roll it back.** Shows the exact result, but the
   write really executes (triggers fire, locks are taken) on the read path. Rejected.
2. **Build the statement, show its SQL and bound parameters, and SELECT the rows it would
   touch, on the read-only connection** (chosen). Nothing is written; the tb_reader role
   could not write even by mistake.

For "exactly once":
1. **Check the status, then run the write.** Two approvers at the same moment can both
   see `pending` and both run it.
2. **One conditional UPDATE as the claim** (chosen):
   `UPDATE approvals SET status='approved' ... WHERE id=? AND status='pending' AND
   expires_at > now()`. Postgres lets only one such update change the row; the loser
   matches nothing and is refused.

For the audit log's protection:
1. **Gateway connects to its database as the admin.** Any bug could rewrite history.
2. **A dedicated role, `tb_gateway`, with SELECT and INSERT on `audit_log` only**
   (chosen). The audit log is append-only at the database level.

## Decision

- `gateway/approvals/` (package so `python -m gateway.approvals` runs its `__main__.py`):
  `request` stores `pending` with the preview and a 24-hour expiry; `approve` requires an
  approver role (`approver_roles` in the policy) and a different user from the requester,
  claims the row, then runs the write in one transaction as **tb_writer** and marks it
  `executed` (or `failed`, with the error). If the process dies after the claim, the row
  stays `approved` and is never retried: at most once, never twice.
- `update_*` requests for an id that does not exist are refused before an approval is
  created.
- tb_writer's grants were narrowed to what the write tools need: INSERT/UPDATE on
  `customers` and `orders` only, no DELETE (amends ADR 0002, which granted
  orders/order_items/invoices before Phase 2 chose the write tables).
- `gateway/db.py` defines `audit_log` and `approvals`; `uv run python -m gateway.db`
  (as the Postgres admin) creates them, the `tb_gateway` role and its grants. Identity
  columns, so inserting needs no sequence grant.
- `gateway/pipeline.py` writes the audit row in a `finally`, so a crash cannot skip it;
  if the audit write itself fails, the call fails (fail closed). Approve/reject attempts
  and unauthenticated requests write their own rows. Arguments are redacted by
  `gateway/audit.py` (PII argument names, plus Aadhaar/PAN/phone/email patterns in free
  text); Phase 5 replaces this with Presidio.

## Consequences

- Tests prove: pending changes nothing; approve runs once even with two concurrent
  approvers (a mutation test removing the `status='pending'` guard makes it fail); reject
  and expiry never run; self-approval and non-approver roles are refused; exactly one
  audit row per call of every kind, including a forced crash; tb_gateway cannot
  UPDATE/DELETE/TRUNCATE audit rows.
- `approvals.arguments` and the preview hold **unmasked** values (the write needs them),
  so only approver roles may `list`/`show` them. Phase 5 should mask previews for display.
- Approving is CLI-only until the Phase 8 admin UI. Agents cannot approve anything.
- `tools/list` calls are not audited (they are not tool calls); every `tools/call` is.

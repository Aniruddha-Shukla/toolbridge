"""Step 3 of the pipeline: write tools never run directly; they wait for an approval.

Called by gateway.pipeline (`request`, for an allowed write) and by the CLI in
gateway/approvals/__main__.py (this is a package so that `python -m` runs that file):

    uv run python -m gateway.approvals list
    uv run python -m gateway.approvals show <id>
    uv run python -m gateway.approvals approve <id>
    uv run python -m gateway.approvals reject <id>

The CLI knows who you are from your API key in the TOOLBRIDGE_API_KEY environment
variable. How it works (ADR 0009):
  1. request: build a dry-run preview on the system's read-only connector, and store a
     `pending` row. Nothing is written. For Postgres the preview is the SQL, its
     parameters and the rows it would touch; for a REST API, the method, path and body,
     and the record as it is now.
  2. approve: only an approver role, never the requester. One conditional UPDATE moves
     the row from `pending` to `approved`; only the caller that wins that update runs the
     write, so a write runs at most once even if two people approve at the same moment.
     The write runs with the system's write service account (Postgres: tb_writer, in one
     transaction; ERPNext: the writer API user), then the row becomes `executed`
     (or `failed`, with the error).
  3. reject: the same conditional UPDATE, to `rejected`. A rejected or expired request
     can never run.
Every approve/reject attempt, allowed or not, writes one audit row.
"""

import time
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import Engine, and_, func, insert, select, update

from connectors.base import Connector
from gateway.audit import AuditLog, AuditRecord
from gateway.auth import Caller
from gateway.db import approvals
from gateway.policy import Policy
from gateway.registry import Registry, ToolDefinition

APPROVAL_TTL = timedelta(hours=24)


class ApprovalError(Exception):
    """An approve/reject the gateway refuses. The message is safe to show the caller."""


@dataclass
class Approvals:
    engine: Engine  # the gateway's own database, as tb_gateway
    registry: Registry
    readers: dict[str, Connector]  # per system, read-only: builds previews
    writers: dict[str, Connector]  # per system, may write: runs approved writes only
    policy: Policy
    audit: AuditLog

    # --- 1. request -------------------------------------------------------------------

    def request(self, caller: Caller, tool: ToolDefinition, arguments: dict) -> dict:
        """Store a pending write with its dry-run preview. Never runs the write."""
        preview = self.readers[tool.system].preview_write(tool.binding, arguments)
        statement = (
            insert(approvals)
            .values(
                expires_at=func.now() + APPROVAL_TTL,
                tool=tool.name,
                arguments=arguments,
                preview=preview,
                requested_by=caller.user,
                requested_role=caller.role,
            )
            .returning(approvals.c.id, approvals.c.expires_at)
        )
        with self.engine.begin() as connection:
            row = connection.execute(statement).one()
        return {"approval_id": row.id, "expires_at": row.expires_at.isoformat(), "preview": preview}

    # --- reading ----------------------------------------------------------------------

    def get(self, approval_id: int) -> dict | None:
        with self.engine.connect() as connection:
            row = (
                connection.execute(
                    select(
                        approvals, (approvals.c.expires_at <= func.now()).label("expired")
                    ).where(approvals.c.id == approval_id)
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def list_pending(self) -> list[dict]:
        """Pending requests that have not expired, oldest first."""
        query = (
            select(approvals)
            .where(and_(approvals.c.status == "pending", approvals.c.expires_at > func.now()))
            .order_by(approvals.c.id)
        )
        with self.engine.connect() as connection:
            return [dict(row) for row in connection.execute(query).mappings()]

    # --- 2. approve and 3. reject -----------------------------------------------------

    def approve(self, caller: Caller, approval_id: int) -> dict:
        return self._decide(caller, approval_id, approve=True)

    def reject(self, caller: Caller, approval_id: int) -> dict:
        return self._decide(caller, approval_id, approve=False)

    def _decide(self, caller: Caller, approval_id: int, approve: bool) -> dict:
        record = AuditRecord(caller.user, caller.role, tool=None, arguments=None)
        record.access = "write"
        record.approval_id = approval_id
        started = time.perf_counter()
        try:
            return self._check_and_decide(caller, approval_id, approve, record)
        except ApprovalError as error:
            record.status = "refused"
            record.error = str(error)
            raise
        except Exception as error:
            record.status = "error"
            record.error = f"{type(error).__name__}: {error}"
            raise
        finally:
            record.latency_ms = round((time.perf_counter() - started) * 1000)
            self.audit.write(record)

    def _check_and_decide(
        self, caller: Caller, approval_id: int, approve: bool, record: AuditRecord
    ) -> dict:
        row = self.get(approval_id)
        if row is None:
            raise ApprovalError(f"No approval with id {approval_id}")
        record.tool = row["tool"]
        record.arguments = row["arguments"]

        if not self.policy.can_approve(caller.role):
            raise ApprovalError(f"Role {caller.role!r} may not approve or reject writes")
        if row["requested_by"] == caller.user:
            raise ApprovalError("You cannot approve or reject your own request")

        new_status = "approved" if approve else "rejected"
        if not self._claim(approval_id, new_status, caller):
            state = "expired" if row["expired"] and row["status"] == "pending" else row["status"]
            raise ApprovalError(f"Approval {approval_id} is not pending (it is {state})")

        if not approve:
            record.decision, record.status = "rejected", "ok"
            return {"approval_id": approval_id, "status": "rejected"}

        record.decision = "approved"
        return self._execute(approval_id, row, record)

    def _claim(self, approval_id: int, new_status: str, caller: Caller) -> bool:
        """Move a still-pending, unexpired request to approved/rejected. True if we won.

        The WHERE clause is the guard: if two approvers race, Postgres lets only one
        UPDATE change the row; the other matches nothing and gets False.
        """
        statement = (
            update(approvals)
            .where(
                and_(
                    approvals.c.id == approval_id,
                    approvals.c.status == "pending",
                    approvals.c.expires_at > func.now(),
                )
            )
            .values(status=new_status, decided_by=caller.user, decided_at=func.now())
            .returning(approvals.c.id)
        )
        with self.engine.begin() as connection:
            return connection.execute(statement).first() is not None

    def _execute(self, approval_id: int, row: dict, record: AuditRecord) -> dict:
        """Run the approved write with the system's writer and record how it went."""
        tool = self.registry.tools.get(row["tool"])
        try:
            if tool is None:
                raise ValueError(f"Tool {row['tool']} is no longer in the registry")
            changed_rows = self.writers[tool.system].run_write(tool.binding, row["arguments"])
        except Exception as error:
            message = f"{type(error).__name__}: {error}"
            self._finish(approval_id, "failed", error=message)
            record.status, record.error = "error", message
            return {"approval_id": approval_id, "status": "failed", "error": message}

        self._finish(approval_id, "executed", result=changed_rows)
        record.status = "ok"
        return {"approval_id": approval_id, "status": "executed", "rows": changed_rows}

    def _finish(self, approval_id: int, status: str, result=None, error=None) -> None:
        statement = (
            update(approvals)
            .where(and_(approvals.c.id == approval_id, approvals.c.status == "approved"))
            .values(status=status, result=result, error=error)
        )
        with self.engine.begin() as connection:
            connection.execute(statement)

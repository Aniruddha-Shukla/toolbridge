"""The path every tool call takes through the gateway. Called by gateway.mcp_server.

This file knows nothing about MCP or HTTP: it takes a caller, a tool name and arguments,
and returns a plain dict, so it can be tested directly. The full pipeline
(docs/ARCHITECTURE.md) is:

    1 auth -> 2 policy -> 3 approvals (writes) -> 4 execute -> 5 PII masking -> 6 audit

Step 1 (auth) happens before this, at the HTTP gate in gateway.main, which turns the API
key into a `Caller` or answers 401. Step 5 masks personal data in everything returned to
the caller (rows, approval previews, error messages) unless the policy lets the caller's
role see it unmasked. Step 6 (audit) runs in a `finally`, so every call is logged:
allowed, refused or failed.
"""

import logging
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

from jsonschema import Draft202012Validator, FormatChecker

from connectors.base import Connector, NoSuchRow
from gateway.approvals import Approvals
from gateway.audit import AuditLog, AuditRecord
from gateway.auth import Caller
from gateway.pii.masking import PiiMasker
from gateway.policy import Policy
from gateway.registry import Registry, ToolDefinition

logger = logging.getLogger(__name__)


class ToolCallError(Exception):
    """A call the gateway refuses or cannot run. The message is safe to show the agent."""


def access_of(tool: ToolDefinition) -> str:
    return "write" if tool.write else "read"


@dataclass
class StageTimer:
    """Milliseconds spent in each pipeline stage of one call, for the Phase 8 latency
    report (evals/latency.py). Stages: policy (incl. argument checks), approval_request,
    execute (the target system), masking, audit."""

    stages: dict[str, float] = field(default_factory=dict)

    @contextmanager
    def stage(self, name: str) -> Iterator[None]:
        started = time.perf_counter()
        try:
            yield
        finally:
            self.stages[name] = self.stages.get(name, 0.0) + elapsed_ms(started)


@dataclass
class Pipeline:
    registry: Registry
    # One read-only connector per system (Postgres: tb_reader; ERPNext: the reader API
    # user). Every guardrail step below is the same whichever system runs the tool.
    readers: dict[str, Connector]
    policy: Policy
    approvals: Approvals
    audit: AuditLog
    masker: PiiMasker
    # Called after every call with (tool name, {stage: ms, "total": ms}). None in
    # production; the latency benchmark sets it to collect timings.
    on_timings: Callable[[str, dict[str, float]], None] | None = None

    def is_allowed(self, caller: Caller, tool_name: str) -> bool:
        """Unknown tool or no matching policy rule -> False (default-deny)."""
        tool = self.registry.tools.get(tool_name)
        if tool is None:
            return False
        return self.policy.is_allowed(caller.role, tool.name, access_of(tool))

    def visible_tools(self, caller: Caller) -> list[ToolDefinition]:
        """Only the tools this caller may call: a viewer never even sees write tools."""
        return [tool for tool in self.registry.tools.values() if self.is_allowed(caller, tool.name)]

    def run_call(self, caller: Caller, tool_name: str, arguments: dict) -> dict:
        record = AuditRecord(caller.user, caller.role, tool_name, arguments)
        timer = StageTimer()
        started = time.perf_counter()
        try:
            result = self._run(caller, tool_name, arguments, record, timer)
            # 5. PII masking. If it fails, the exception below is raised instead: an
            # unmasked result is never returned by mistake.
            with timer.stage("masking"):
                return self.mask_for(caller, result, tool_name)
        except ToolCallError as error:
            record.error = str(error)
            # Error messages can quote argument values, so they are masked as well.
            with timer.stage("masking"):
                message = self.mask_for(caller, str(error), tool_name)
            raise ToolCallError(message) from None
        except Exception as error:
            record.status = "error"
            record.error = f"{type(error).__name__}: {error}"
            raise
        finally:
            record.latency_ms = round(elapsed_ms(started))
            # If this write fails, its exception replaces the result: a call that cannot
            # be audited does not succeed (fail closed).
            with timer.stage("audit"):
                self.audit.write(record)
            if self.on_timings is not None:
                self.on_timings(tool_name, {**timer.stages, "total": elapsed_ms(started)})

    def mask_for(self, caller: Caller, value, tool_name: str):
        """`value` with PII masked, unless the caller's role is in unmasked_pii_roles."""
        if self.policy.can_see_unmasked_pii(caller.role):
            return value
        started = time.perf_counter()
        masked = self.masker.mask_value(value)
        # Masking time per result, an input to the Phase 8 latency budget.
        logger.info("pii masking for %s took %.2f ms", tool_name, elapsed_ms(started))
        return masked

    def _run(
        self,
        caller: Caller,
        tool_name: str,
        arguments: dict,
        record: AuditRecord,
        timer: StageTimer,
    ):
        with timer.stage("policy"):
            tool, arguments = self._check(caller, tool_name, arguments, record)

        # 3. approvals: a write only creates a pending request with a dry-run preview.
        if tool.write:
            try:
                with timer.stage("approval_request"):
                    pending = self.approvals.request(caller, tool, arguments)
            except NoSuchRow as error:
                raise ToolCallError(str(error)) from error
            record.decision, record.status = "pending_approval", "ok"
            record.approval_id = pending["approval_id"]
            return {
                "status": "pending_approval",
                "message": "Nothing has changed yet. An approver (admin) must approve "
                f"request {pending['approval_id']} before this write runs.",
                **pending,
            }

        # 4. execute a read with the system's read-only service account.
        with timer.stage("execute"):
            rows = self.readers[tool.system].run_read(tool.binding, arguments)
        record.status = "ok"
        return {"row_count": len(rows), "rows": rows}

    def _check(self, caller: Caller, tool_name: str, arguments: dict, record: AuditRecord):
        """2. policy (default-deny), then the arguments against the tool's schema.
        Returns the tool and the arguments with schema defaults filled in."""
        tool = self.registry.tools.get(tool_name)
        if tool is not None:
            record.access = access_of(tool)
        if not self.is_allowed(caller, tool_name):
            record.decision, record.status = "denied", "refused"
            if tool is None:
                raise ToolCallError(f"Unknown tool: {tool_name}")
            raise ToolCallError(f"Role {caller.role!r} may not call {tool_name}")
        record.decision = "allowed"

        check_arguments(tool, arguments)  # raises ToolCallError; status stays "error"
        return tool, with_defaults(tool, arguments)


def elapsed_ms(started: float) -> float:
    return (time.perf_counter() - started) * 1000


def check_arguments(tool: ToolDefinition, arguments: dict) -> None:
    """Validate arguments against the tool's JSON Schema, including date formats."""
    validator = Draft202012Validator(tool.input_schema, format_checker=FormatChecker())
    errors = sorted(validator.iter_errors(arguments), key=lambda error: list(error.path))
    if errors:
        problems = "; ".join(describe_error(error) for error in errors)
        raise ToolCallError(f"Invalid arguments for {tool.name}: {problems}")


def describe_error(error) -> str:
    where = ".".join(str(part) for part in error.path)
    return f"{where}: {error.message}" if where else error.message


def with_defaults(tool: ToolDefinition, arguments: dict) -> dict:
    """Fill in schema defaults (limit, offset) the agent left out."""
    filled = dict(arguments)
    for name, schema in tool.input_schema["properties"].items():
        if name not in filled and "default" in schema:
            filled[name] = schema["default"]
    return filled

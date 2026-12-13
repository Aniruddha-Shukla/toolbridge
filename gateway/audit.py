"""Step 6 of the pipeline: writes one audit_log row per tool call or approval action.

Called by gateway.pipeline (in a `finally`, so refused and failed calls are logged too),
gateway.approvals (approve/reject) and the API-key gate in gateway.main (unauthenticated
requests). Rows go to the gateway's own database as tb_gateway, which can insert audit
rows but never change or delete them.

Arguments are redacted before they are stored. This is a simple first version: values of
arguments named like PII columns are hidden, and anything that looks like an Aadhaar,
PAN, Indian mobile number or email inside other text is hidden too. Phase 5 replaces it
with the Presidio-based masking in gateway/pii.
"""

import re
from dataclasses import dataclass

from sqlalchemy import Engine, insert

from gateway.db import audit_log

REDACTED = "[REDACTED]"

# Argument names that always hold personal data (the PII columns in generator/config.yaml).
PII_ARGUMENT_NAMES = {"phone", "email", "pan", "aadhaar"}

# Patterns for PII inside free text, e.g. a search term like "call +919812345678".
# Order matters: the phone pattern runs first, because "+91" plus 10 digits is also
# 12 digits in a row, which the Aadhaar pattern would otherwise take (leaving the "+").
PII_PATTERNS = [
    re.compile(r"\+91[\s-]?[6-9]\d{9}\b|\b[6-9]\d{9}\b"),  # Indian mobile number
    re.compile(r"\b\d{4}\s?\d{4}\s?\d{4}\b"),  # Aadhaar-like: 12 digits, maybe 4-4-4
    re.compile(r"\b[A-Za-z]{5}\d{4}[A-Za-z]\b"),  # PAN
    re.compile(r"\b[\w.+-]+@[\w-]+(\.[\w-]+)+\b"),  # email
]


def redact_text(text: str) -> str:
    for pattern in PII_PATTERNS:
        text = pattern.sub(REDACTED, text)
    return text


def redact_arguments(arguments: dict | None) -> dict | None:
    """A copy of the arguments that is safe to store in the audit log."""
    if arguments is None:
        return None
    redacted = {}
    for name, value in arguments.items():
        if name in PII_ARGUMENT_NAMES:
            redacted[name] = REDACTED
        elif isinstance(value, str):
            redacted[name] = redact_text(value)
        else:
            redacted[name] = value  # numbers, booleans: ids and limits, not PII
    return redacted


@dataclass
class AuditRecord:
    """Filled in step by step as a call goes through the pipeline, then written once.

    Starts as "denied"/"error" so that a call which stops somewhere unexpected is never
    logged as a success.
    """

    user_name: str | None
    role: str | None
    tool: str | None
    arguments: dict | None  # raw; redacted when written
    decision: str = "denied"
    status: str = "error"
    access: str | None = None
    approval_id: int | None = None
    latency_ms: int = 0
    error: str | None = None


class AuditLog:
    def __init__(self, engine: Engine):
        self.engine = engine

    def write(self, record: AuditRecord) -> None:
        values = {
            "user_name": record.user_name,
            "role": record.role,
            "tool": record.tool,
            "access": record.access,
            "arguments": redact_arguments(record.arguments),
            "decision": record.decision,
            "status": record.status,
            "approval_id": record.approval_id,
            "latency_ms": record.latency_ms,
            # Error text can quote argument values (e.g. a database error), so redact it too.
            "error": redact_text(record.error)[:1000] if record.error else None,
        }
        with self.engine.begin() as connection:
            connection.execute(insert(audit_log).values(**values))

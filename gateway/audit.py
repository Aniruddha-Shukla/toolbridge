"""Step 6 of the pipeline: writes one audit_log row per tool call or approval action.

Called by gateway.pipeline (in a `finally`, so refused and failed calls are logged too),
gateway.approvals (approve/reject) and the API-key gate in gateway.main (unauthenticated
requests). Rows go to the gateway's own database as tb_gateway, which can insert audit
rows but never change or delete them.

Arguments are redacted before they are stored, with the same masker as tool results
(gateway.pii.masking): values of arguments named like PII columns are hidden completely,
and Aadhaar, PAN, Indian mobile numbers and emails inside any other text are masked.
Error text is masked too. This applies to every role: unmasked_pii_roles in the policy
only changes what a caller sees, never what is stored.
"""

from dataclasses import dataclass

from sqlalchemy import Engine, insert

from gateway.db import audit_log
from gateway.pii.masking import PiiMasker

REDACTED = "[REDACTED]"

# Argument names that always hold personal data: the PII columns in generator/config.yaml,
# and ERPNext's matching fields (connectors/erpnext/openapi.yaml). Hidden completely, even
# if the value is not a well-formed number the masker would find (e.g. a mistyped phone
# number is still someone's phone number).
PII_ARGUMENT_NAMES = {"phone", "email", "pan", "aadhaar", "mobile_no", "email_id", "tax_id"}


def redact_arguments(arguments: dict | None, masker: PiiMasker) -> dict | None:
    """A copy of the arguments that is safe to store in the audit log."""
    if arguments is None:
        return None
    redacted = {}
    for name, value in arguments.items():
        if name in PII_ARGUMENT_NAMES:
            redacted[name] = REDACTED
        else:
            redacted[name] = masker.mask_value(value)  # strings masked; ids, limits kept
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
    def __init__(self, engine: Engine, masker: PiiMasker):
        self.engine = engine
        self.masker = masker

    def write(self, record: AuditRecord) -> None:
        values = {
            "user_name": record.user_name,
            "role": record.role,
            "tool": record.tool,
            "access": record.access,
            "arguments": redact_arguments(record.arguments, self.masker),
            "decision": record.decision,
            "status": record.status,
            "approval_id": record.approval_id,
            "latency_ms": record.latency_ms,
            # Error text can quote argument values (e.g. a database error), so redact it too.
            "error": self.masker.mask_text(record.error)[:1000] if record.error else None,
        }
        with self.engine.begin() as connection:
            connection.execute(insert(audit_log).values(**values))

"""Command line for approvals: list, show, approve or reject pending writes.

Run as  uv run python -m gateway.approvals list|show <id>|approve <id>|reject <id>
with your API key in the TOOLBRIDGE_API_KEY environment variable (not on the command line,
where it would land in your shell history). The logic lives in gateway/approvals/__init__.py.
"""

import argparse
import json
import os
import sys

from gateway.approvals import ApprovalError
from gateway.audit import AuditRecord
from gateway.wiring import build_gateway


def print_json(value) -> None:
    print(json.dumps(value, indent=2, default=str, ensure_ascii=False))


def shown_to(caller, gateway, value):
    """Requests and results hold real PII; mask it unless the policy lets this role see it."""
    if gateway.policy.can_see_unmasked_pii(caller.role):
        return value
    return gateway.masker.mask_value(value)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="List, approve or reject pending writes. "
        "Your API key must be in the TOOLBRIDGE_API_KEY environment variable."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="pending, unexpired requests")
    for name in ["show", "approve", "reject"]:
        commands.add_parser(name).add_argument("approval_id", type=int)
    args = parser.parse_args(argv)

    gateway = build_gateway()
    gateway.check_systems()  # reaches every system and loads what approved writes need
    caller = gateway.authenticator.authenticate(
        f"Bearer {os.environ.get('TOOLBRIDGE_API_KEY', '')}"
    )
    if caller is None:
        gateway.audit.write(
            AuditRecord(None, None, None, None, decision="unauthenticated", status="refused")
        )
        print("No valid API key in TOOLBRIDGE_API_KEY.", file=sys.stderr)
        return 2

    try:
        if args.command in ("list", "show"):
            # Only approvers may read requests (and masked unless the policy says otherwise).
            if not gateway.policy.can_approve(caller.role):
                raise ApprovalError(f"Role {caller.role!r} may not view approvals")
            if args.command == "list":
                result = gateway.approvals.list_pending()
            else:
                result = gateway.approvals.get(args.approval_id)
        elif args.command == "approve":
            result = gateway.approvals.approve(caller, args.approval_id)
        else:
            result = gateway.approvals.reject(caller, args.approval_id)
        print_json(shown_to(caller, gateway, result))
    except ApprovalError as error:
        print(f"Refused: {error}", file=sys.stderr)
        return 1
    finally:
        gateway.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())

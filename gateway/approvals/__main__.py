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
    gateway.check_databases()  # loads the table definitions the approved write needs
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
            # Requests hold unmasked arguments, so only approvers may read them.
            if not gateway.policy.can_approve(caller.role):
                raise ApprovalError(f"Role {caller.role!r} may not view approvals")
            if args.command == "list":
                print_json(gateway.approvals.list_pending())
            else:
                print_json(gateway.approvals.get(args.approval_id))
        elif args.command == "approve":
            print_json(gateway.approvals.approve(caller, args.approval_id))
        else:
            print_json(gateway.approvals.reject(caller, args.approval_id))
    except ApprovalError as error:
        print(f"Refused: {error}", file=sys.stderr)
        return 1
    finally:
        gateway.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())

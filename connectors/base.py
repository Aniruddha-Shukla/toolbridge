"""What every connector offers the gateway, and the errors they share.

Imported by connectors.postgres and connectors.http (which implement `Connector`), and
by gateway.pipeline, gateway.approvals and gateway.wiring (which only use this
interface, so the guardrails are the same whatever system a tool runs on). A connector
gets a tool's `binding` from tools/registry.json and arguments the pipeline has already
checked. It never sees the caller or request headers: it uses the gateway's own service
account for its system.
"""

from typing import Protocol


class BindingError(ValueError):
    """The registry refers to something the target system does not have."""


class NoSuchRow(ValueError):
    """A write names a record that does not exist, so there is nothing to change."""


class Connector(Protocol):
    def start(self, bindings: list[dict]) -> None:
        """Called once at startup: check the system is reachable with the service
        account and that it can run these bindings. Raises if not (fail closed)."""

    def run_read(self, binding: dict, arguments: dict) -> list[dict]:
        """Run a read tool and return its records as JSON-ready dicts."""

    def preview_write(self, binding: dict, arguments: dict) -> dict:
        """Dry run of a write: what would be sent, and the record as it is now. Changes
        nothing, so it runs on the read-only service account."""

    def run_write(self, binding: dict, arguments: dict) -> list[dict]:
        """Run an approved write (write service account only) and return what changed."""

    def current_user(self) -> str:
        """Which service account the connector really uses (checked by tests)."""

    def close(self) -> None:
        """Release connections."""

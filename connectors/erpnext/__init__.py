"""Facts about ERPNext (Frappe) that the generic HTTP connector needs.

Used by gateway.wiring to build the ERPNext connectors, and by connectors/erpnext/setup.py.
Its API spec is connectors/erpnext/openapi.yaml (hand-written, ADR 0013).
"""

# Answers with the user the API key belongs to: {"message": "<user>"}.
WHOAMI_PATH = "/api/method/frappe.auth.get_logged_user"


def auth_header(api_key: str, api_secret: str) -> str:
    """ERPNext's token authentication: `Authorization: token <key>:<secret>`."""
    return f"token {api_key}:{api_secret}"

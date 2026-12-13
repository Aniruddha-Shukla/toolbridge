"""Prepares a fresh local ERPNext for ToolBridge. Run once after the first start of
`docker compose --profile erpnext up -d`:

    uv run python -m connectors.erpnext.setup

Logs in as ERPNext's Administrator (ERPNEXT_ADMIN_PASSWORD from .env) and:
  1. turns off ERPNext's usage telemetry, then completes the setup wizard with a fake
     company (India, INR, Asia/Kolkata);
  2. creates the gateway's two service accounts (ADR 0015), each with its own role:
       toolbridge-reader@example.com  read-only on Customer, Item and Sales Order
       toolbridge-writer@example.com  also create/write on Customer and Sales Order
     and writes their API keys into .env (never printed). Running it again rotates them;
  3. loads the fake data from demo_db/erpnext_seed.py, unless customers already exist.
The Administrator login is used only here: the gateway never uses it.
"""

import json
import os
import sys
from pathlib import Path

import httpx
from dotenv import load_dotenv

from demo_db import erpnext_seed

ENV_FILE = Path(__file__).resolve().parents[2] / ".env"
DOCTYPES = ["Customer", "Item", "Sales Order"]
WRITABLE_DOCTYPES = ["Customer", "Sales Order"]
SERVICE_ACCOUNTS = {
    "READER": {"email": "toolbridge-reader@example.com", "role": "ToolBridge Reader"},
    "WRITER": {"email": "toolbridge-writer@example.com", "role": "ToolBridge Writer"},
}
COMPANY = "Chamundi Wholesale Traders"
PERMISSION_MANAGER = "/api/method/frappe.core.page.permission_manager.permission_manager"


class SetupError(RuntimeError):
    pass


class Admin:
    """A logged-in Administrator session against ERPNext's REST API."""

    def __init__(self, base_url: str, password: str):
        self.client = httpx.Client(base_url=base_url, timeout=120, trust_env=False)
        response = self.client.post(
            "/api/method/login", data={"usr": "Administrator", "pwd": password}
        )
        if response.status_code != 200:
            raise SetupError("Could not log in as Administrator: check ERPNEXT_ADMIN_PASSWORD")

    def call(self, method: str, path: str, **kwargs):
        response = self.client.request(method, path, **kwargs)
        if not response.is_success:
            try:
                detail = response.json().get("exception") or response.text[:300]
            except ValueError:
                detail = response.text[:300]
            raise SetupError(f"{method} {path} answered {response.status_code}: {detail}")
        body = response.json()
        return body.get("data", body.get("message"))

    def exists(self, doctype: str, name: str) -> bool:
        response = self.client.get(f"/api/resource/{doctype}/{name}")
        return response.status_code == 200

    def names(self, doctype: str, filters: dict | None = None) -> list[str]:
        params = {"limit_page_length": 0, "filters": json.dumps(filters or {})}
        return [row["name"] for row in self.call("GET", f"/api/resource/{doctype}", params=params)]

    def insert(self, doctype: str, record: dict) -> dict:
        return self.call("POST", f"/api/resource/{doctype}", json=record)


# --- 1. telemetry off, setup wizard ------------------------------------------------------


def complete_setup_wizard(admin: Admin) -> None:
    # Before the wizard has run, System Settings cannot be saved without these two.
    settings = {"enable_telemetry": 0, "language": "en", "time_zone": "Asia/Kolkata"}
    admin.call("PUT", "/api/resource/System Settings/System Settings", json=settings)
    if admin.names("Company"):
        print("Setup wizard: already done")
        return
    args = {
        "language": "English",
        "country": "India",
        "timezone": "Asia/Kolkata",
        "currency": "INR",
        "company_name": COMPANY,
        "company_abbr": "CWT",
        "chart_of_accounts": "Standard",
        "fy_start_date": "2026-04-01",
        "fy_end_date": "2027-03-31",
    }
    result = admin.call(
        "POST",
        "/api/method/frappe.desk.page.setup_wizard.setup_wizard.setup_complete",
        data={"args": json.dumps(args)},
    )
    if not admin.names("Company"):
        raise SetupError(f"The setup wizard did not create the company: {result}")
    print(f"Setup wizard: done ({COMPANY})")


# --- 2. service accounts ------------------------------------------------------------------


def ensure_role(admin: Admin, role: str, rights: dict[str, list[str]]) -> None:
    """A desk role with exactly these rights, e.g. {"Customer": ["read", "write"]}."""
    if not admin.exists("Role", role):
        admin.insert("Role", {"role_name": role, "desk_access": 1})
    for doctype, ptypes in rights.items():
        # `add` first copies ERPNext's standard permissions for the doctype into custom
        # ones, so adding our role never takes rights away from ERPNext's own roles.
        existing = admin.call(
            "GET",
            f"{PERMISSION_MANAGER}.get_permissions",
            params={"doctype": doctype, "role": role},
        )
        if not existing:
            admin.call(
                "POST",
                f"{PERMISSION_MANAGER}.add",
                data={"parent": doctype, "role": role, "permlevel": 0},
            )
        for ptype in ["read", "write", "create", "delete", "submit", "cancel", "amend"]:
            value = 1 if ptype in ptypes else 0
            admin.call(
                "POST",
                f"{PERMISSION_MANAGER}.update",
                data={
                    "doctype": doctype,
                    "role": role,
                    "permlevel": 0,
                    "ptype": ptype,
                    "value": value,
                },
            )


def ensure_user(admin: Admin, email: str, role: str) -> dict[str, str]:
    """A system user with only `role`, and a fresh API key and secret."""
    if not admin.exists("User", email):
        admin.insert(
            "User",
            {
                "email": email,
                "first_name": email.split("@")[0],
                "user_type": "System User",
                "send_welcome_email": 0,
                "roles": [{"role": role}],
            },
        )
    secret = admin.call(
        "POST", "/api/method/frappe.core.doctype.user.user.generate_keys", data={"user": email}
    )["api_secret"]
    key = admin.call("GET", f"/api/resource/User/{email}")["api_key"]
    return {"key": key, "secret": secret}


def create_service_accounts(admin: Admin) -> dict[str, dict[str, str]]:
    ensure_role(
        admin, SERVICE_ACCOUNTS["READER"]["role"], {doctype: ["read"] for doctype in DOCTYPES}
    )
    writer_rights = {doctype: ["read", "write", "create"] for doctype in WRITABLE_DOCTYPES}
    writer_rights["Item"] = ["read"]
    ensure_role(admin, SERVICE_ACCOUNTS["WRITER"]["role"], writer_rights)
    keys = {}
    for label, account in SERVICE_ACCOUNTS.items():
        keys[label] = ensure_user(admin, account["email"], account["role"])
        print(f"Service account: {account['email']} ({account['role']})")
    return keys


def write_keys_to_env(keys: dict[str, dict[str, str]], path: Path = ENV_FILE) -> None:
    """Replace (or add) the four ERPNEXT_*_API_* lines in .env. Values are never printed."""
    values = {}
    for label, pair in keys.items():
        values[f"ERPNEXT_{label}_API_KEY"] = pair["key"]
        values[f"ERPNEXT_{label}_API_SECRET"] = pair["secret"]
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    kept = [line for line in lines if line.split("=", 1)[0] not in values]
    kept += [f"{name}={value}" for name, value in values.items()]
    path.write_text("\n".join(kept) + "\n", encoding="utf-8")
    print(f"Wrote the service accounts' keys to {path} (not shown)")


# --- 3. fake data -------------------------------------------------------------------------


def load_fake_data(admin: Admin) -> None:
    if admin.names("Customer"):
        print("Fake data: customers already exist, skipped")
        return
    groups = admin.names("Customer Group", {"is_group": 0})
    territories = admin.names("Territory", {"is_group": 0})
    data = erpnext_seed.build_all(
        customer_group="Commercial" if "Commercial" in groups else groups[0],
        territory="India" if "India" in territories else territories[0],
        company=COMPANY,
    )
    for group in data["item_groups"]:
        if not admin.exists("Item Group", group):
            admin.insert(
                "Item Group", {"item_group_name": group, "parent_item_group": "All Item Groups"}
            )
    for item in data["items"]:
        if not admin.exists("Item", item["item_code"]):
            admin.insert("Item", item)
    for customer in data["customers"]:
        admin.insert("Customer", customer)
    for order in data["sales_orders"]:
        submit = order.pop("submit")
        saved = admin.insert("Sales Order", order)
        if submit:
            admin.call("POST", "/api/method/frappe.client.submit", data={"doc": json.dumps(saved)})
    counts = {key: len(value) for key, value in data.items()}
    print(f"Fake data: loaded {counts}")


def main() -> int:
    load_dotenv(ENV_FILE)
    base_url = os.environ.get("ERPNEXT_URL", "http://127.0.0.1:8080")
    password = os.environ.get("ERPNEXT_ADMIN_PASSWORD", "")
    if not password or password.startswith("change-me"):
        print("Set ERPNEXT_ADMIN_PASSWORD in .env first.", file=sys.stderr)
        return 1
    try:
        admin = Admin(base_url, password)
        complete_setup_wizard(admin)
        write_keys_to_env(create_service_accounts(admin))
        load_fake_data(admin)
    except (SetupError, httpx.HTTPError) as error:
        print(f"Setup failed: {error}", file=sys.stderr)
        return 1
    print("Done. Add erpnext to TOOLBRIDGE_SYSTEMS in .env to serve its tools.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Gateway settings, read from environment variables (loaded from .env).

Called by gateway.wiring when the app or the approvals CLI starts. Kept in one place so it
is easy to see every setting the gateway depends on; each one is listed in .env.example.

TOOLBRIDGE_SYSTEMS says which customer systems to serve (default: demo). The ERPNext
settings are only required when it includes erpnext.
"""

import os
import re
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_REGISTRY_FILE = REPO_ROOT / "tools" / "registry.json"
DEFAULT_USERS_FILE = REPO_ROOT / "config" / "users.yaml"
DEFAULT_POLICIES_FILE = REPO_ROOT / "config" / "policies.yaml"

# The gateway's own database (audit_log, approvals), in the same Postgres container.
GATEWAY_DB = "toolbridge"
DEFAULT_SYSTEMS = "demo"
HOSTNAME = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$")


def require_env(name: str) -> str:
    """Return an environment variable, or stop with a clear error if it is missing."""
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"{name} is not set. Copy .env.example to .env and fill it in.")
    return value


@dataclass(frozen=True)
class HttpServiceAccounts:
    """How the gateway reaches one REST API system: its URL and two service keys."""

    base_url: str
    reader_key: str  # an API user that can only read
    reader_secret: str
    writer_key: str  # an API user that can also write, used only for approved writes
    writer_secret: str


@dataclass(frozen=True)
class Settings:
    systems: list[str]
    registry_file: Path
    users_file: Path
    policies_file: Path
    postgres_host: str
    postgres_port: int
    # The gateway's own service accounts. Never the caller's credentials.
    reader_user: str  # SELECT only, runs read tools and write previews
    reader_password: str
    writer_user: str  # INSERT/UPDATE on write tables, runs approved writes only
    writer_password: str
    gateway_db_user: str  # INSERT-only on audit_log, read/write on approvals
    gateway_db_password: str
    erpnext: HttpServiceAccounts | None  # None unless "erpnext" is in systems
    # The public hostname when deployed (e.g. toolbridge-demo.onrender.com), allowed in the
    # MCP endpoint's Host check. None locally, where only localhost is allowed.
    public_host: str | None = None


def load_settings() -> Settings:
    load_dotenv()
    systems = parse_systems(os.environ.get("TOOLBRIDGE_SYSTEMS", DEFAULT_SYSTEMS))
    return Settings(
        systems=systems,
        registry_file=Path(os.environ.get("TOOLBRIDGE_REGISTRY_FILE", DEFAULT_REGISTRY_FILE)),
        users_file=Path(os.environ.get("TOOLBRIDGE_USERS_FILE", DEFAULT_USERS_FILE)),
        policies_file=Path(os.environ.get("TOOLBRIDGE_POLICIES_FILE", DEFAULT_POLICIES_FILE)),
        postgres_host=require_env("POSTGRES_HOST"),
        postgres_port=int(require_env("POSTGRES_PORT")),
        reader_user="tb_reader",
        reader_password=require_env("TB_READER_PASSWORD"),
        writer_user="tb_writer",
        writer_password=require_env("TB_WRITER_PASSWORD"),
        gateway_db_user="tb_gateway",
        gateway_db_password=require_env("TB_GATEWAY_PASSWORD"),
        erpnext=erpnext_settings() if "erpnext" in systems else None,
        public_host=parse_public_host(os.environ.get("TOOLBRIDGE_PUBLIC_HOST", "")),
    )


def parse_public_host(value: str) -> str | None:
    """A bare hostname such as toolbridge-demo.onrender.com: no scheme, port or path."""
    value = value.strip().lower()
    if not value:
        return None
    if not HOSTNAME.match(value):
        raise RuntimeError(
            f"TOOLBRIDGE_PUBLIC_HOST must be a bare hostname like example.onrender.com, "
            f"got {value!r}"
        )
    return value


def parse_systems(text: str) -> list[str]:
    """ "demo, erpnext" -> ["demo", "erpnext"]. At least one system is needed."""
    systems = [name.strip() for name in text.split(",") if name.strip()]
    if not systems:
        raise RuntimeError("TOOLBRIDGE_SYSTEMS is empty: name at least one system, e.g. demo")
    return systems


def erpnext_settings() -> HttpServiceAccounts:
    return HttpServiceAccounts(
        base_url=require_env("ERPNEXT_URL"),
        reader_key=require_env("ERPNEXT_READER_API_KEY"),
        reader_secret=require_env("ERPNEXT_READER_API_SECRET"),
        writer_key=require_env("ERPNEXT_WRITER_API_KEY"),
        writer_secret=require_env("ERPNEXT_WRITER_API_SECRET"),
    )

"""Gateway settings, read from environment variables (loaded from .env).

Called by gateway.wiring when the app or the approvals CLI starts. Kept in one place so it
is easy to see every setting the gateway depends on; each one is listed in .env.example.
"""

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_REGISTRY_FILE = REPO_ROOT / "tools" / "registry.json"
DEFAULT_USERS_FILE = REPO_ROOT / "config" / "users.yaml"
DEFAULT_POLICIES_FILE = REPO_ROOT / "config" / "policies.yaml"

# The gateway's own database (audit_log, approvals), in the same Postgres container.
GATEWAY_DB = "toolbridge"


def require_env(name: str) -> str:
    """Return an environment variable, or stop with a clear error if it is missing."""
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"{name} is not set. Copy .env.example to .env and fill it in.")
    return value


@dataclass(frozen=True)
class Settings:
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


def load_settings() -> Settings:
    load_dotenv()
    return Settings(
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
    )

"""Gateway settings, read from environment variables (loaded from .env).

Called by gateway.main when the app starts. Kept in one place so it is easy to see
every setting the gateway depends on; each one is listed in .env.example.
"""

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_REGISTRY_FILE = REPO_ROOT / "tools" / "registry.json"


def require_env(name: str) -> str:
    """Return an environment variable, or stop with a clear error if it is missing."""
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"{name} is not set. Copy .env.example to .env and fill it in.")
    return value


@dataclass(frozen=True)
class Settings:
    registry_file: Path
    postgres_host: str
    postgres_port: int
    # The gateway's own service account for read tools. Never the caller's credentials.
    reader_user: str
    reader_password: str


def load_settings() -> Settings:
    load_dotenv()
    return Settings(
        registry_file=Path(os.environ.get("TOOLBRIDGE_REGISTRY_FILE", DEFAULT_REGISTRY_FILE)),
        postgres_host=require_env("POSTGRES_HOST"),
        postgres_port=int(require_env("POSTGRES_PORT")),
        reader_user="tb_reader",
        reader_password=require_env("TB_READER_PASSWORD"),
    )

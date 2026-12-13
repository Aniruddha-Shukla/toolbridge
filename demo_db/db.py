"""Opens Postgres connections to the demo databases using settings from .env.

Called by demo_db.seed (as the admin user) and by tests/demo_db (as admin, tb_reader
or tb_writer). The gateway gets its own settings module in Phase 3.
"""

import os

import psycopg
from dotenv import load_dotenv

# Fixed names, created by demo_db/initdb/01-create-databases.sql and docker-compose.yml.
CUSTOMER_DB = "customer_demo"
GATEWAY_DB = "toolbridge"

# Which .env variable holds the password for each database role.
ROLE_PASSWORD_VARS = {
    "tb_reader": "TB_READER_PASSWORD",
    "tb_writer": "TB_WRITER_PASSWORD",
}


def require_env(name: str) -> str:
    """Return an environment variable (loading .env first), or stop with a clear error."""
    load_dotenv()
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"{name} is not set. Copy .env.example to .env and fill it in.")
    return value


def connect(user: str, password: str, dbname: str = CUSTOMER_DB) -> psycopg.Connection:
    """Open a connection to `dbname` as `user`. The caller closes it (use `with`)."""
    return psycopg.connect(
        host=require_env("POSTGRES_HOST"),
        port=require_env("POSTGRES_PORT"),
        user=user,
        password=password,
        dbname=dbname,
        connect_timeout=5,
    )


def connect_as_admin(dbname: str = CUSTOMER_DB) -> psycopg.Connection:
    """Connect as the Postgres superuser from .env (only the seed and tests do this)."""
    return connect(
        require_env("POSTGRES_ADMIN_USER"), require_env("POSTGRES_ADMIN_PASSWORD"), dbname
    )


def connect_as_role(role: str, dbname: str = CUSTOMER_DB) -> psycopg.Connection:
    """Connect as one of the gateway's database roles: "tb_reader" or "tb_writer"."""
    return connect(role, require_env(ROLE_PASSWORD_VARS[role]), dbname)

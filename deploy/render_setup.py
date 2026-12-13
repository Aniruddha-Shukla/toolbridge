"""One-time setup of a fresh managed Postgres (Render) for the deployed gateway: creates
the customer_demo database, loads the fake demo data with its tb_reader/tb_writer roles,
and creates the gateway's own tables and tb_gateway role. Run it from your laptop:

    uv run python -m deploy.render_setup --env-file .env.render

.env.render (git-ignored, like every .env.*) holds the database's *external* host and
the admin user Render created, plus three new role passwords; see the README's Deploy
section. Render's free plan has no shell or pre-deploy command, so this cannot run inside
the service; and keeping it here means the running gateway never holds admin credentials.

It reuses the local setup code: demo_db.seed.seed() and gateway.db.set_up(). Safe to run
again: it re-seeds the demo data (same rows every time) and keeps the audit log.
"""

import argparse
import os
import sys
from pathlib import Path

import psycopg
from dotenv import dotenv_values, load_dotenv
from psycopg import sql

from demo_db.db import CUSTOMER_DB, GATEWAY_DB, connect_as_admin, require_env
from demo_db.seed import seed
from gateway.db import make_engine, set_up

LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
MIN_PASSWORD_LENGTH = 16
ROLE_PASSWORD_VARS = ["TB_READER_PASSWORD", "TB_WRITER_PASSWORD", "TB_GATEWAY_PASSWORD"]
REQUIRED_VARS = [
    "POSTGRES_HOST",
    "POSTGRES_PORT",
    "POSTGRES_ADMIN_USER",
    "POSTGRES_ADMIN_PASSWORD",
    *ROLE_PASSWORD_VARS,
]


class SetupError(RuntimeError):
    """A problem the person running the setup must fix first."""


def check_env_file(path: Path) -> None:
    """Every value must come from the deployment's env file itself. Otherwise the local
    .env (which demo_db.db also loads) could fill a gap, sending a local password to the
    remote database."""
    values = dotenv_values(path)
    missing = [name for name in REQUIRED_VARS if not values.get(name)]
    if missing:
        raise SetupError(f"{path} is missing: {', '.join(missing)}")


def require_tls_for_remote_hosts(host: str) -> str:
    """Admin passwords cross the internet here, so anything but localhost must use TLS.
    libpq (under psycopg) reads PGSSLMODE; this overrides whatever the env file says."""
    mode = "prefer" if host in LOCAL_HOSTS else "require"
    os.environ["PGSSLMODE"] = mode
    return mode


def check_role_passwords() -> None:
    """The deployed roles get passwords from the env file: refuse placeholders and short ones."""
    for name in ROLE_PASSWORD_VARS:
        value = require_env(name)
        if "change-me" in value or len(value) < MIN_PASSWORD_LENGTH:
            raise SetupError(
                f"{name} looks like a placeholder or is shorter than {MIN_PASSWORD_LENGTH} "
                'characters. Make one with: python3 -c "import secrets; '
                'print(secrets.token_urlsafe(24))"'
            )


def check_admin_privileges(conn: psycopg.Connection) -> None:
    """The admin user must be able to create the demo database and the three roles."""
    can_create_db, can_create_role, superuser = conn.execute(
        "SELECT rolcreatedb, rolcreaterole, rolsuper FROM pg_roles WHERE rolname = current_user"
    ).fetchone()
    if not superuser and not (can_create_db and can_create_role):
        raise SetupError(
            "POSTGRES_ADMIN_USER needs CREATEDB and CREATEROLE (it has "
            f"CREATEDB={can_create_db}, CREATEROLE={can_create_role}). Use the user the "
            "managed database was created with."
        )


def ensure_customer_database(conn: psycopg.Connection) -> bool:
    """Create customer_demo if it is missing, and stop other roles connecting to either
    database unless granted (what demo_db/initdb does locally). Returns True if created."""
    exists = conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", [CUSTOMER_DB]).fetchone()
    if not exists:
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(CUSTOMER_DB)))
    for database in (CUSTOMER_DB, GATEWAY_DB):
        conn.execute(
            sql.SQL("REVOKE CONNECT ON DATABASE {} FROM PUBLIC").format(sql.Identifier(database))
        )
    return not exists


def set_up_everything() -> None:
    host = require_env("POSTGRES_HOST")
    print(f"Postgres at {host} (TLS: {require_tls_for_remote_hosts(host)})")
    check_role_passwords()

    # CREATE DATABASE cannot run inside a transaction, hence autocommit.
    with connect_as_admin(GATEWAY_DB) as conn:
        conn.autocommit = True
        check_admin_privileges(conn)
        created = ensure_customer_database(conn)
    print(f"database {CUSTOMER_DB}: {'created' if created else 'already there'}")

    counts = seed()
    print("demo data: " + ", ".join(f"{count} {table}" for table, count in counts.items()))

    admin_engine = make_engine(
        host,
        int(require_env("POSTGRES_PORT")),
        require_env("POSTGRES_ADMIN_USER"),
        require_env("POSTGRES_ADMIN_PASSWORD"),
    )
    try:
        set_up(admin_engine, require_env("TB_GATEWAY_PASSWORD"))
    finally:
        admin_engine.dispose()
    print(f"database {GATEWAY_DB}: tables audit_log and approvals, role tb_gateway")


def main() -> int:
    parser = argparse.ArgumentParser(description="Set up a managed Postgres for the gateway.")
    parser.add_argument("--env-file", type=Path, required=True, help="e.g. .env.render")
    args = parser.parse_args()
    if not args.env_file.exists():
        print(f"{args.env_file} not found. See the README's Deploy section.", file=sys.stderr)
        return 1
    try:
        check_env_file(args.env_file)
        # override=True: the deployment's values win over a local .env already loaded.
        load_dotenv(args.env_file, override=True)
        set_up_everything()
    except (SetupError, psycopg.OperationalError) as error:
        print(f"Setup stopped: {error}", file=sys.stderr)
        return 1
    print("Done. Next: deploy the Blueprint (render.yaml) and set its environment values.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

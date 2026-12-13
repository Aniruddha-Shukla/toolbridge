"""The gateway's own database (`toolbridge`): its two tables and a one-time setup command.

Table definitions are used by gateway.audit and gateway.approvals; gateway.wiring opens
the engine. A developer runs the setup once (safe to re-run; it never drops data):

    uv run python -m gateway.db

Setup connects as the Postgres admin and creates the role `tb_gateway` (password from
.env), the tables, and the grants. tb_gateway may INSERT and SELECT audit rows but never
UPDATE or DELETE them, so the gateway cannot rewrite its own history (ADR 0009).
"""

from psycopg import sql
from sqlalchemy import (
    URL,
    BigInteger,
    CheckConstraint,
    Column,
    DateTime,
    Engine,
    Identity,
    Integer,
    MetaData,
    Table,
    Text,
    create_engine,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB

from gateway.settings import GATEWAY_DB, load_settings, require_env

GATEWAY_ROLE = "tb_gateway"

# What the gateway decided about a call or an approval action.
DECISIONS = ("unauthenticated", "denied", "allowed", "pending_approval", "approved", "rejected")
# How it ended: ok, refused (auth/policy/approval rules said no), or error (it failed).
STATUSES = ("ok", "refused", "error")
APPROVAL_STATUSES = ("pending", "approved", "rejected", "executed", "failed")


def sql_list(values: tuple[str, ...]) -> str:
    """('a', 'b') -> "'a', 'b'" for a CHECK constraint. Only our own constants go in here."""
    return ", ".join(f"'{value}'" for value in values)


metadata = MetaData()

# One row per tool call or approval action, including refused and failed ones.
# Arguments are stored PII-redacted (gateway.audit.redact_arguments).
audit_log = Table(
    "audit_log",
    metadata,
    # Identity column: inserting needs no separate sequence grant for tb_gateway.
    Column("id", BigInteger, Identity(), primary_key=True),
    Column("occurred_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("user_name", Text),  # NULL when the caller could not be identified
    Column("role", Text),
    Column("tool", Text),  # NULL for an unauthenticated request (its body is not read)
    Column("access", Text),  # read / write, when the tool is known
    Column("arguments", JSONB),
    Column("decision", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("approval_id", BigInteger),
    Column("latency_ms", Integer, nullable=False),
    Column("error", Text),
    CheckConstraint(f"decision IN ({sql_list(DECISIONS)})", name="audit_log_decision"),
    CheckConstraint(f"status IN ({sql_list(STATUSES)})", name="audit_log_status"),
    CheckConstraint("access IN ('read', 'write')", name="audit_log_access"),
)

# One row per write request. `arguments` are kept unredacted because the approved write
# needs them; `preview` is what the approver looks at before deciding.
approvals = Table(
    "approvals",
    metadata,
    # Identity column: inserting needs no separate sequence grant for tb_gateway.
    Column("id", BigInteger, Identity(), primary_key=True),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("expires_at", DateTime(timezone=True), nullable=False),
    Column("tool", Text, nullable=False),
    Column("arguments", JSONB, nullable=False),
    Column("preview", JSONB, nullable=False),
    Column("requested_by", Text, nullable=False),
    Column("requested_role", Text, nullable=False),
    Column("status", Text, nullable=False, server_default="pending"),
    Column("decided_by", Text),
    Column("decided_at", DateTime(timezone=True)),
    Column("result", JSONB),
    Column("error", Text),
    CheckConstraint(f"status IN ({sql_list(APPROVAL_STATUSES)})", name="approvals_status"),
)


def make_engine(host: str, port: int, user: str, password: str) -> Engine:
    url = URL.create(
        "postgresql+psycopg",
        username=user,
        password=password,
        host=host,
        port=port,
        database=GATEWAY_DB,
    )
    return create_engine(url, pool_pre_ping=True)


def set_up(admin_engine: Engine, gateway_password: str) -> None:
    """Create the tb_gateway role, the tables and the grants. Idempotent; drops nothing."""
    with admin_engine.begin() as connection:
        # ALTER ROLE cannot take bound parameters, so the password is quoted by
        # psycopg.sql.Literal. It comes from our .env, never from a request.
        psycopg_connection = connection.connection.driver_connection
        psycopg_connection.execute(
            f"""
            DO $$
            BEGIN
                IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '{GATEWAY_ROLE}') THEN
                    CREATE ROLE {GATEWAY_ROLE} LOGIN;
                END IF;
            END
            $$;
            """
        )
        psycopg_connection.execute(
            sql.SQL("ALTER ROLE {} WITH LOGIN PASSWORD {}").format(
                sql.Identifier(GATEWAY_ROLE), sql.Literal(gateway_password)
            )
        )

        metadata.create_all(connection)  # creates only the tables that are missing

        for statement in [
            f"GRANT CONNECT ON DATABASE {GATEWAY_DB} TO {GATEWAY_ROLE}",
            "REVOKE ALL ON SCHEMA public FROM PUBLIC",
            f"GRANT USAGE ON SCHEMA public TO {GATEWAY_ROLE}",
            # Append-only audit log: no UPDATE, DELETE or TRUNCATE.
            f"GRANT SELECT, INSERT ON audit_log TO {GATEWAY_ROLE}",
            f"GRANT SELECT, INSERT, UPDATE ON approvals TO {GATEWAY_ROLE}",
        ]:
            psycopg_connection.execute(statement)


def main() -> None:
    settings = load_settings()
    admin_engine = make_engine(
        settings.postgres_host,
        settings.postgres_port,
        require_env("POSTGRES_ADMIN_USER"),
        require_env("POSTGRES_ADMIN_PASSWORD"),
    )
    set_up(admin_engine, settings.gateway_db_password)
    admin_engine.dispose()
    print(f"Database {GATEWAY_DB} is ready: role {GATEWAY_ROLE}, tables audit_log, approvals.")


if __name__ == "__main__":
    main()

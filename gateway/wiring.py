"""Builds the gateway's parts from settings, in one place.

Called by gateway.main (the web app) and the approvals CLI (gateway.approvals), so both
use exactly the same registry, policy, users, connectors and audit log.

Loading the policy and users files happens here, so a malformed file stops the gateway
before it serves anything (fail closed).

Each customer system gets two connectors (ADR 0014): a reader, used for read tools and
write previews, and a writer, used only to run approved writes. Postgres systems use the
tb_reader / tb_writer roles; ERPNext uses two API users with matching permissions.
"""

from dataclasses import dataclass

from sqlalchemy import Engine

from connectors import erpnext
from connectors.base import Connector
from connectors.http import HttpConnector
from connectors.postgres import PostgresConnector
from gateway.approvals import Approvals
from gateway.audit import AuditLog
from gateway.auth import Authenticator
from gateway.db import make_engine
from gateway.pii.masking import PiiMasker
from gateway.pipeline import Pipeline
from gateway.policy import Policy, load_policy
from gateway.registry import Registry, load_registry
from gateway.settings import Settings, load_settings


@dataclass
class Gateway:
    settings: Settings
    registry: Registry
    policy: Policy
    authenticator: Authenticator
    readers: dict[str, Connector]
    writers: dict[str, Connector]
    gateway_engine: Engine
    masker: PiiMasker
    audit: AuditLog
    approvals: Approvals
    pipeline: Pipeline

    def check_systems(self) -> None:
        """Check every connector can reach its system with its service account and run
        its system's tools. Called once at startup; refuses to go on if not."""
        for system in self.registry.systems:
            bindings = [t.binding for t in self.registry.tools.values() if t.system == system]
            for connector in (self.readers[system], self.writers[system]):
                connector.start(bindings)

    def close(self) -> None:
        for connector in [*self.readers.values(), *self.writers.values()]:
            connector.close()
        self.gateway_engine.dispose()


def build_gateway(settings: Settings | None = None) -> Gateway:
    settings = settings or load_settings()
    registry = load_registry(settings.registry_file, settings.systems)
    policy = load_policy(settings.policies_file)
    authenticator = Authenticator.from_file(settings.users_file)

    readers: dict[str, Connector] = {}
    writers: dict[str, Connector] = {}
    for system, info in registry.systems.items():
        readers[system], writers[system] = build_connectors(settings, system, info)

    gateway_engine = make_engine(
        settings.postgres_host,
        settings.postgres_port,
        settings.gateway_db_user,
        settings.gateway_db_password,
    )
    masker = PiiMasker()
    audit = AuditLog(gateway_engine, masker)
    approvals = Approvals(gateway_engine, registry, readers, writers, policy, audit)
    pipeline = Pipeline(registry, readers, policy, approvals, audit, masker)
    return Gateway(
        settings,
        registry,
        policy,
        authenticator,
        readers,
        writers,
        gateway_engine,
        masker,
        audit,
        approvals,
        pipeline,
    )


def build_connectors(settings: Settings, system: str, info: dict) -> tuple[Connector, Connector]:
    """(reader, writer) for one system, each with its own service account from .env."""
    if info["kind"] == "postgres":

        def connect(user: str, password: str) -> PostgresConnector:
            return PostgresConnector.connect(
                settings.postgres_host, settings.postgres_port, user, password, info["database"]
            )

        return (
            connect(settings.reader_user, settings.reader_password),
            connect(settings.writer_user, settings.writer_password),
        )
    if system == "erpnext" and settings.erpnext is not None:
        accounts = settings.erpnext

        def client(key: str, secret: str) -> HttpConnector:
            return HttpConnector(
                accounts.base_url, erpnext.auth_header(key, secret), erpnext.WHOAMI_PATH
            )

        return (
            client(accounts.reader_key, accounts.reader_secret),
            client(accounts.writer_key, accounts.writer_secret),
        )
    raise ValueError(f"No service accounts are configured for system {system}")

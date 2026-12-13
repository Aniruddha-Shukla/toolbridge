"""Builds the gateway's parts from settings, in one place.

Called by gateway.main (the web app) and the approvals CLI (gateway.approvals), so both
use exactly the same registry, policy, users, connectors and audit log.

Loading the policy and users files happens here, so a malformed file stops the gateway
before it serves anything (fail closed).
"""

from dataclasses import dataclass

from sqlalchemy import Engine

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
    reader: PostgresConnector
    writer: PostgresConnector
    gateway_engine: Engine
    masker: PiiMasker
    audit: AuditLog
    approvals: Approvals
    pipeline: Pipeline

    def check_databases(self) -> None:
        """Read both connectors' schemas and refuse to go on if any tool's table or
        column is missing. Called once at startup."""
        bindings = [tool.binding for tool in self.registry.tools.values()]
        for connector in (self.reader, self.writer):
            connector.load_schema()
            connector.check_bindings(bindings)

    def close(self) -> None:
        for engine in (self.reader.engine, self.writer.engine, self.gateway_engine):
            engine.dispose()


def build_gateway(settings: Settings | None = None) -> Gateway:
    settings = settings or load_settings()
    registry = load_registry(settings.registry_file)
    policy = load_policy(settings.policies_file)
    authenticator = Authenticator.from_file(settings.users_file)

    def connector(user: str, password: str) -> PostgresConnector:
        return PostgresConnector.connect(
            settings.postgres_host, settings.postgres_port, user, password, registry.database
        )

    reader = connector(settings.reader_user, settings.reader_password)
    writer = connector(settings.writer_user, settings.writer_password)
    gateway_engine = make_engine(
        settings.postgres_host,
        settings.postgres_port,
        settings.gateway_db_user,
        settings.gateway_db_password,
    )
    masker = PiiMasker()
    audit = AuditLog(gateway_engine, masker)
    approvals = Approvals(gateway_engine, registry, reader, writer, policy, audit)
    pipeline = Pipeline(registry, reader, policy, approvals, audit, masker)
    return Gateway(
        settings,
        registry,
        policy,
        authenticator,
        reader,
        writer,
        gateway_engine,
        masker,
        audit,
        approvals,
        pipeline,
    )

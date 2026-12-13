"""Runs read tools against a Postgres target, using parameterised SQLAlchemy Core queries.

Called by gateway.pipeline. It receives a tool's `binding` (from tools/registry.json)
and arguments the pipeline has already validated. It never sees request headers or the
caller's API key: it connects as the gateway's own SELECT-only role, tb_reader.

How SQL is built safely:
  - Table and column names come only from the binding, and are looked up in tables loaded
    from the live database (`MetaData.reflect`). An unknown name raises an error; names
    are never pasted into SQL text.
  - Values are always bound parameters (SQLAlchemy sends them separately from the SQL).
"""

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import URL, Date, Engine, MetaData, Table, create_engine, func, select


class BindingError(ValueError):
    """The registry refers to a table or column that the database does not have."""


class PostgresConnector:
    def __init__(self, engine: Engine):
        self.engine = engine
        self.metadata = MetaData()
        self.tables: dict[str, Table] = {}

    @classmethod
    def connect(cls, host: str, port: int, user: str, password: str, database: str):
        url = URL.create(
            "postgresql+psycopg",
            username=user,
            password=password,
            host=host,
            port=port,
            database=database,
        )
        return cls(create_engine(url, pool_pre_ping=True))

    def load_schema(self) -> None:
        """Read table definitions from the database once, at startup."""
        self.metadata.reflect(bind=self.engine)
        self.tables = dict(self.metadata.tables)

    def check_bindings(self, bindings: list[dict]) -> None:
        """Fail at startup if any binding names a table or column that doesn't exist."""
        for binding in bindings:
            table = self._table(binding["table"])
            names = [binding["primary_key"], *binding["columns"]]
            names += [search_filter["column"] for search_filter in binding.get("filters", [])]
            for name in names:
                if name not in table.c:
                    raise BindingError(f"{binding['table']} has no column {name}")

    def run_read(self, binding: dict, arguments: dict) -> list[dict]:
        """Run a get_by_id or search binding and return the rows as JSON-ready dicts."""
        table = self._table(binding["table"])
        columns = [table.c[name] for name in binding["columns"]]
        query = select(*columns)

        if binding["operation"] == "get_by_id":
            query = query.where(table.c[binding["primary_key"]] == arguments["id"])
        elif binding["operation"] == "search":
            for search_filter in binding["filters"]:
                if search_filter["param"] in arguments:
                    value = arguments[search_filter["param"]]
                    query = query.where(where_clause(table, search_filter, value))
            limit = min(arguments.get("limit", 20), binding["max_limit"])
            query = query.order_by(table.c[binding["primary_key"]])
            query = query.limit(limit).offset(arguments.get("offset", 0))
        else:
            raise ValueError(f"run_read cannot run a {binding['operation']} binding")

        with self.engine.connect() as connection:
            rows = connection.execute(query).mappings().all()
        return [{key: to_json_value(value) for key, value in row.items()} for row in rows]

    def current_user(self) -> str:
        """Which database role the connector really uses (checked by a test)."""
        with self.engine.connect() as connection:
            return connection.execute(select(func.current_user())).scalar_one()

    def _table(self, name: str) -> Table:
        if name not in self.tables:
            raise BindingError(f"No table called {name} in the target database")
        return self.tables[name]


def where_clause(table: Table, search_filter: dict, value):
    """One filter as a SQLAlchemy condition. `value` always becomes a bound parameter."""
    column = table.c[search_filter["column"]]
    match = search_filter["match"]
    if isinstance(column.type, Date) and isinstance(value, str):
        value = date.fromisoformat(value)  # the pipeline has already checked the format
    if match == "exact":
        return column == value
    if match == "contains":
        # Escape LIKE wildcards so "%" or "_" typed by the agent match literally.
        escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        return column.ilike(f"%{escaped}%", escape="\\")
    if match == "from":
        return column >= value
    if match == "to":
        return column <= value
    raise ValueError(f"Unknown match type {match}")


def to_json_value(value):
    """Turn database values into types JSON can hold."""
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, date | datetime):
        return value.isoformat()
    return value

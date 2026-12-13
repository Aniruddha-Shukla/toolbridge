"""Runs tools against a Postgres target, using parameterised SQLAlchemy Core queries.

Implements connectors.base.Connector. Called by gateway.pipeline (reads, and previews
of writes) and gateway.approvals (approved writes), for tools whose system has
`kind: postgres` in tools/registry.json. It receives a tool's `binding` and
arguments the pipeline has already validated. It never sees request headers or the
caller's API key: it connects as one of the gateway's own roles. The gateway makes two
connectors: one as tb_reader (SELECT only) for reads and previews, and one as tb_writer
(INSERT/UPDATE on customers and orders) used only to run approved writes.

How SQL is built safely:
  - Table and column names come only from the binding, and are looked up in tables loaded
    from the live database (`MetaData.reflect`). An unknown name raises an error; names
    are never pasted into SQL text.
  - Values are always bound parameters (SQLAlchemy sends them separately from the SQL).
"""

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    URL,
    Date,
    Engine,
    MetaData,
    Table,
    create_engine,
    func,
    insert,
    select,
    update,
)

from connectors.base import BindingError, NoSuchRow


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

    def start(self, bindings: list[dict]) -> None:
        """At startup: read the live schema and check every binding against it."""
        self.load_schema()
        self.check_bindings(bindings)

    def close(self) -> None:
        self.engine.dispose()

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

    def build_write(self, binding: dict, arguments: dict):
        """The INSERT or UPDATE statement for a create/update binding. Values are bound."""
        table = self._table(binding["table"])
        values = {
            name: column_value(table, name, arguments[name])
            for name in binding["columns"]
            if name in arguments
        }
        if binding["operation"] == "create":
            return insert(table).values(**values).returning(*table.c)
        if binding["operation"] == "update":
            if not values:
                raise ValueError("An update needs at least one column to change")
            key_column = table.c[binding["primary_key"]]
            statement = update(table).where(key_column == arguments["id"]).values(**values)
            return statement.returning(*table.c)
        raise ValueError(f"build_write cannot build a {binding['operation']} binding")

    def preview_write(self, binding: dict, arguments: dict) -> dict:
        """Dry run: the SQL a write would run, its bound parameters, and the rows it would
        touch now. Only reads the database, so it is safe on the tb_reader connector."""
        statement = self.build_write(binding, arguments)
        compiled = statement.compile(dialect=self.engine.dialect)
        preview = {
            "operation": binding["operation"],
            "table": binding["table"],
            "sql": str(compiled),
            "parameters": {name: to_json_value(v) for name, v in compiled.params.items()},
            "rows_now": [],
        }
        if binding["operation"] == "update":
            table = self._table(binding["table"])
            key_column = table.c[binding["primary_key"]]
            query = select(table).where(key_column == arguments["id"])
            with self.engine.connect() as connection:
                rows = connection.execute(query).mappings().all()
            if not rows:
                raise NoSuchRow(f"No {binding['table']} row with id {arguments['id']}")
            preview["rows_now"] = [
                {key: to_json_value(value) for key, value in row.items()} for row in rows
            ]
        return preview

    def run_write(self, binding: dict, arguments: dict) -> list[dict]:
        """Run an approved write in one transaction; return the changed rows."""
        statement = self.build_write(binding, arguments)
        with self.engine.begin() as connection:
            rows = connection.execute(statement).mappings().all()
        if binding["operation"] == "update" and not rows:
            raise NoSuchRow(f"No {binding['table']} row with id {arguments['id']}")
        return [{key: to_json_value(value) for key, value in row.items()} for row in rows]

    def current_user(self) -> str:
        """Which database role the connector really uses (checked by a test)."""
        with self.engine.connect() as connection:
            return connection.execute(select(func.current_user())).scalar_one()

    def _table(self, name: str) -> Table:
        if name not in self.tables:
            raise BindingError(f"No table called {name} in the target database")
        return self.tables[name]


def column_value(table: Table, column_name: str, value):
    """Turn a JSON argument into the Python type its column needs (dates arrive as text)."""
    if isinstance(table.c[column_name].type, Date) and isinstance(value, str):
        return date.fromisoformat(value)  # the pipeline has already checked the format
    return value


def where_clause(table: Table, search_filter: dict, value):
    """One filter as a SQLAlchemy condition. `value` always becomes a bound parameter."""
    column = table.c[search_filter["column"]]
    match = search_filter["match"]
    value = column_value(table, search_filter["column"], value)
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

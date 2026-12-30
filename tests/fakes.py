"""In-memory stand-ins for the repository layer.

The services take their repository in the constructor precisely so they can
be tested against these: no database, no engine, and the test controls both
what comes back and what gets recorded about the call.
"""

from typing import Any


class FakeCatalogRepository:
    """Returns canned metadata and records every call it receives."""

    def __init__(
        self,
        *,
        schemas: list[str] | None = None,
        tables: list[dict[str, str]] | None = None,
        columns: list[dict[str, Any]] | None = None,
        primary_key: list[str] | None = None,
        foreign_keys: list[dict[str, Any]] | None = None,
        raises: Exception | None = None,
    ):
        self.schemas = schemas if schemas is not None else ["public"]
        self.tables = tables if tables is not None else []
        self.columns = columns if columns is not None else []
        self.primary_key = primary_key if primary_key is not None else []
        self.foreign_keys = foreign_keys if foreign_keys is not None else []
        # when set, every method raises it instead of returning
        self.raises = raises
        self.calls: list[tuple[str, tuple]] = []

    def _record(self, name: str, *args) -> None:
        self.calls.append((name, args))
        if self.raises is not None:
            raise self.raises

    async def list_schemas(self) -> list[str]:
        self._record("list_schemas")
        return self.schemas

    async def list_tables(self, schema: str) -> list[dict[str, str]]:
        self._record("list_tables", schema)
        return self.tables

    async def describe_table(self, schema: str, table: str) -> list[dict[str, Any]]:
        self._record("describe_table", schema, table)
        return self.columns

    async def get_primary_key(self, schema: str, table: str) -> list[str]:
        self._record("get_primary_key", schema, table)
        return self.primary_key

    async def get_foreign_keys(self, schema: str, table: str) -> list[dict[str, Any]]:
        self._record("get_foreign_keys", schema, table)
        return self.foreign_keys


class FakeQueryRepository:
    """Returns canned rows and remembers the SQL it was asked to run."""

    def __init__(self, rows: list[dict[str, Any]] | None = None, raises: Exception | None = None):
        self.rows = rows if rows is not None else []
        self.raises = raises
        self.executed: list[str] = []

    async def run_query(self, sql: str) -> list[dict[str, Any]]:
        self.executed.append(sql)
        if self.raises is not None:
            raise self.raises
        return self.rows


class FakeIntrospectionService:
    """Stand-in for IntrospectionService when testing the API layer."""

    def __init__(self, *, result: Any = None, raises: Exception | None = None):
        self.result = result
        self.raises = raises
        self.calls: list[tuple[str, tuple]] = []

    async def _respond(self, name: str, *args) -> Any:
        self.calls.append((name, args))
        if self.raises is not None:
            raise self.raises
        return self.result

    async def list_schemas(self):
        return await self._respond("list_schemas")

    async def list_tables(self, schema):
        return await self._respond("list_tables", schema)

    async def describe_table(self, schema, table):
        return await self._respond("describe_table", schema, table)


class FakeQueryService:
    """Stand-in for QueryService when testing the API layer."""

    def __init__(self, *, result: Any = None, raises: Exception | None = None):
        self.result = result
        self.raises = raises
        self.calls: list[str] = []

    async def run_query(self, sql: str):
        self.calls.append(sql)
        if self.raises is not None:
            raise self.raises
        return self.result

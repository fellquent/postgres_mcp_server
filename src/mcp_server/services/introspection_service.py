"""Schema browsing rules applied on top of the catalog repository."""

import asyncio
import logging
from typing import Any

from mcp_server.config import Settings
from mcp_server.repositories.catalog_repository import CatalogRepository

logger = logging.getLogger(__name__)


class IntrospectionService:
    """Serves schema metadata, restricted to the configured schemas.

    Two different rules, deliberately: list_schemas filters, so a caller never
    learns a name it may not use, while the table-level methods raise, because
    a caller that names a forbidden schema needs to be told why.
    """

    def __init__(self, catalog_repository: CatalogRepository, settings: Settings):
        self.catalog_repository = catalog_repository
        self.settings = settings

    def _require_allowed_schema(self, schema) -> None:
        """Raise ValueError if `schema` is not in the configured allow-list."""
        if schema not in self.settings.allowed_schemas:
            logger.warning(
                "schema denied: %s | allowed=%s", schema, self.settings.allowed_schemas
            )
            raise ValueError(
                f"Schema '{schema}' is not allowed. Allowed: {self.settings.allowed_schemas}"
            )

    async def list_tables(self, schema: str) -> list[dict[str, str]]:
        """Relations in an allowed schema. Raises ValueError otherwise."""
        self._require_allowed_schema(schema)
        return await self.catalog_repository.list_tables(schema)

    async def list_schemas(self) -> list[str]:
        """Schemas that both exist and are allowed. Never raises."""
        # filter rather than raise
        all_schemas = await self.catalog_repository.list_schemas()
        return [
            schema for schema in all_schemas if schema in self.settings.allowed_schemas
        ]

    async def describe_table(self, schema: str, table: str) -> dict[str, Any]:
        """Columns, primary key and foreign keys of one table, in one object.

        Composed from three repository calls so a caller gets everything it
        needs to write a correct query without further round trips.

        Raises ValueError if the schema is not allowed, or if the table does
        not exist -- an empty column list is the signal, since every real
        relation has at least one column.
        """
        self._require_allowed_schema(schema)
        columns, pk, fks = await asyncio.gather(
            self.catalog_repository.describe_table(schema, table),
            self.catalog_repository.get_primary_key(schema, table),
            self.catalog_repository.get_foreign_keys(schema, table),
        )
        # empty columns means no such table
        if not columns:
            logger.info("table not found: %s.%s", schema, table)
            raise ValueError(
                f"Table {table} not found in schema {schema}. Use list_tables to see what exists."
            )
        return {
            "schema": schema,
            "table": table,
            "columns": columns,
            "primary_key": pk,
            "foreign_keys": fks,
        }

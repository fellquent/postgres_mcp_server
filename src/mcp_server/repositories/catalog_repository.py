"""Schema introspection: what tables, columns and keys the database has."""

import logging
import time
from collections.abc import Callable
from typing import Any

from sqlalchemy import inspect
from sqlalchemy.engine import Connection
from sqlalchemy.engine.reflection import Inspector
from sqlalchemy.exc import DBAPIError, NoSuchTableError
from sqlalchemy.ext.asyncio import AsyncEngine

from mcp_server.exceptions import CatalogError, TableNotFoundError
from mcp_server.repositories.connection import get_connection

logger = logging.getLogger(__name__)


class CatalogRepository:
    """Reads schema metadata out of the database.

    Uses SQLAlchemy's Inspector, which reads pg_catalog under the hood. That
    matters for a read-only role: the information_schema views are filtered by
    ownership and by privileges other than SELECT, so hand-written queries
    against them return nothing at all for mcp_ro.

    Inspector does no privilege filtering of its own, so list_tables checks
    has_table_privilege explicitly -- otherwise the caller is shown tables it
    cannot actually read.

    Every method runs through _run_inspection for pooling, timing, and
    logging. A missing table raises TableNotFoundError at the call site
    (Inspector's NoSuchTableError carries schema and table pre-joined, so
    it's caught where the names are still separate); any other driver
    failure becomes CatalogError.
    """

    def __init__(self, engine: AsyncEngine):
        self._engine = engine

    async def _run_inspection(self, fn: Callable[[Connection], Any]) -> Any:
        """Run a synchronous inspection callable against a pooled connection.

        Inspector has no async API, so `fn` runs inside run_sync. Driver
        errors that aren't already a domain exception become CatalogError —
        something in the inspection machinery broke, not the caller's fault.
        """
        started = time.perf_counter()
        async with get_connection(self._engine) as conn:
            try:
                result = await conn.run_sync(fn)
            except DBAPIError as e:
                duration_ms = (time.perf_counter() - started) * 1000
                logger.error(
                    "catalog inspection failed after %.1f ms: %s", duration_ms, e.orig
                )
                raise CatalogError(str(e.orig)) from e
            logger.debug(
                "catalog inspection ok in %.1f ms",
                (time.perf_counter() - started) * 1000,
            )
            return result

    async def list_schemas(self) -> list[str]:
        """Schema names this connection may use, excluding system schemas."""

        # raw SQL, not Inspector: has_schema_privilege() has no Inspector
        # equivalent, and pg_% is a pattern (pg_temp_N, pg_toast, future
        # extensions) that a hardcoded exclusion list can't keep up with
        def _inspect(sync_conn: Connection):
            result = sync_conn.exec_driver_sql(
                """
                SELECT nspname AS schema_name
                FROM pg_namespace
                WHERE nspname !~ '^pg_'
                AND nspname <> 'information_schema'
                AND has_schema_privilege(nspname, 'USAGE')
                ORDER BY nspname
                """
            )
            return [row["schema_name"] for row in result.mappings().all()]

        return await self._run_inspection(_inspect)

    async def list_tables(self, schema: str) -> list[dict[str, str]]:
        """Relations in a schema, as {"table_name", "table_type"} entries.

        Covers tables, views, materialized views and foreign tables. Results
        are filtered to those the current role may SELECT from, in a single
        query rather than one per relation.
        """

        def _inspect(sync_conn: Connection):
            inspector: Inspector = inspect(sync_conn)
            tables = inspector.get_table_names(schema=schema)
            views = inspector.get_view_names(schema=schema)
            materialized_views = inspector.get_materialized_view_names(schema=schema)
            foreign_tables = inspector.get_foreign_table_names(schema=schema)

            tables_result = [
                {"table_name": name, "table_type": "table"} for name in tables
            ]
            views_result = [
                {"table_name": name, "table_type": "view"} for name in views
            ]
            materialized_views_result = [
                {"table_name": name, "table_type": "materialized view"}
                for name in materialized_views
            ]
            foreign_tables_result = [
                {"table_name": name, "table_type": "foreign table"}
                for name in foreign_tables
            ]

            all_rows = (
                tables_result
                + views_result
                + materialized_views_result
                + foreign_tables_result
            )

            if not all_rows:
                return []

            table_names = [row["table_name"] for row in all_rows]
            result = sync_conn.exec_driver_sql(
                """
                SELECT
                    unnest AS table_name,
                    has_table_privilege(format('%%I.%%I', %s::text, unnest), 'SELECT') AS has_access
                FROM unnest(%s::text[])
                """,
                (schema, table_names),
            )
            access_map = {
                row["table_name"]: row["has_access"] for row in result.mappings().all()
            }

            return [row for row in all_rows if access_map.get(row["table_name"])]

        return await self._run_inspection(_inspect)

    async def describe_table(self, schema: str, table: str) -> list[dict[str, Any]]:
        """Columns of one table, in declared order.

        data_type keeps length and precision (VARCHAR(50), NUMERIC(10, 2)),
        is_nullable is a real bool, and comment carries the column's COMMENT
        text or None.
        """

        def _inspect(sync_conn):
            inspector: Inspector = inspect(sync_conn)
            try:
                result = inspector.get_columns(table, schema=schema)
            except NoSuchTableError as e:
                raise TableNotFoundError(schema, table) from e
            return [
                {
                    "column_name": col["name"],
                    "data_type": str(col["type"]),
                    "is_nullable": col["nullable"],
                    "column_default": col["default"],
                    "comment": col.get("comment"),
                }
                for col in result
            ]

        return await self._run_inspection(_inspect)

    async def get_primary_key(self, schema: str, table: str) -> list[str]:
        """Primary key column names in key order; empty if there is none."""

        def _inspect(sync_conn):
            inspector: Inspector = inspect(sync_conn)
            try:
                result = inspector.get_pk_constraint(table, schema=schema)
            except NoSuchTableError as e:
                raise TableNotFoundError(schema, table) from e
            return result["constrained_columns"]

        return await self._run_inspection(_inspect)

    async def get_foreign_keys(self, schema: str, table: str) -> list[dict[str, Any]]:
        """Foreign keys of a table, one entry per constraint.

        `columns` and `foreign_columns` are parallel lists: position 0
        references position 0, which is what makes composite keys readable.
        """

        def _inspect(sync_conn):
            inspector: Inspector = inspect(sync_conn)
            try:
                result = inspector.get_foreign_keys(table, schema=schema)
            except NoSuchTableError as e:
                raise TableNotFoundError(schema, table) from e
            default_schema = inspector.default_schema_name
            return [
                {
                    "constraint_name": fk["name"],
                    "columns": fk["constrained_columns"],
                    "foreign_schema": fk["referred_schema"] or default_schema,
                    "foreign_table": fk["referred_table"],
                    "foreign_columns": fk["referred_columns"],
                }
                for fk in result
            ]

        return await self._run_inspection(_inspect)

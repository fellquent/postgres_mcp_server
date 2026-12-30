"""Execution of already-validated SELECT statements."""

import logging
from datetime import date, datetime, time
from decimal import Decimal
from time import perf_counter
from typing import Any
from uuid import UUID

import psycopg
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from mcp_server.exceptions import (
    DatabaseUnavailableError,
    QueryFailedError,
    QueryTimeoutError,
    UnexpectedDatabaseError,
)
from mcp_server.repositories.connection import get_connection

logger = logging.getLogger(__name__)


def _coerce_value(value: Any) -> Any:
    """Convert one database value into something JSON can represent."""
    # db types that json can't handle
    if isinstance(value, Decimal):
        # str not float, avoid precision loss
        return str(value)
    if isinstance(value, (datetime, date, time)):
        # datetime is a subclass of date; order!
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, (bytes, memoryview)):
        # don't dump raw binary, just show size
        return f"<{len(value)} bytes>"
    return value


def _coerce_row(row: dict[str, Any]) -> dict[str, Any]:
    """Coerce every value in a row, returning a new dict."""
    # new dict
    return {key: _coerce_value(value) for key, value in row.items()}


def _coerce_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Coerce every value in every row, leaving the input untouched."""
    return [_coerce_row(row) for row in rows]


class QueryRepository:
    """Runs already-validated SQL and makes the results JSON-safe.

    This class performs no safety checks of its own: callers must pass SQL that
    has been through guard.validate_query. The database enforces read-only
    access regardless, so a mistake here is a bug, not a breach.
    """

    def __init__(self, engine: AsyncEngine, timeout_ms: int):
        self._engine = engine
        self._timeout_ms = timeout_ms

    async def run_query(self, sql: str) -> list[dict[str, Any]]:
        """Run `sql` and return its rows, JSON-safe.

        The SQL must already have passed the guard: this method performs no
        checks of its own. exec_driver_sql is used rather than text() so the
        statement reaches the driver unparsed -- text() would treat a bare
        :word in the query as a bind parameter.
        """
        logger.debug("executing: %s", sql)
        started = perf_counter()
        async with get_connection(self._engine) as conn:
            try:
                # SQLAlchemy always passes a parameter set to the driver, so
                # psycopg scans the SQL for placeholders and rejects a bare %
                # (LIKE 'a%', the modulo operator). No parameters are ever
                # bound here, so every % is literal and must be doubled
                result = await conn.exec_driver_sql(sql.replace("%", "%%"))
            except DBAPIError as e:
                duration_ms = (perf_counter() - started) * 1000

                if isinstance(e.orig, psycopg.errors.QueryCanceled):
                    logger.warning(
                        "query timed out after %.1f ms: %s", duration_ms, e.orig
                    )
                    raise QueryTimeoutError(self._timeout_ms) from e

                if isinstance(
                    e.orig, (psycopg.errors.ProgrammingError, psycopg.errors.DataError)
                ):
                    logger.warning(
                        "query failed after %.1f ms: %s", duration_ms, e.orig
                    )
                    raise QueryFailedError(str(e.orig)) from e

                if isinstance(  
                    e.orig,
                    (psycopg.errors.OperationalError, psycopg.errors.InterfaceError),
                ):
                    logger.error(
                        "database unavailable after %.1f ms: %s", duration_ms, e.orig
                    )
                    raise DatabaseUnavailableError(str(e.orig)) from e

                logger.error(
                    "unexpected database error after %.1f ms: %s", duration_ms, e.orig
                )
                raise UnexpectedDatabaseError(str(e.orig)) from e

            rows = [dict(row) for row in result.mappings().all()]
            logger.info(
                "query ok: %d rows in %.1f ms",
                len(rows),
                (perf_counter() - started) * 1000,
            )
            return _coerce_rows(rows)

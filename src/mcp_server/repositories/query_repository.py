import logging
from datetime import date, datetime, time
from decimal import Decimal
from time import perf_counter
from typing import Any
from uuid import UUID

from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from mcp_server.repositories.connection import get_connection

logger = logging.getLogger(__name__)


def _coerce_value(value: Any) -> Any:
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
    # new dict
    return {key: _coerce_value(value) for key, value in row.items()}

def _coerce_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [_coerce_row(row) for row in rows]


class QueryRepository:
    """Executes validated SQL!
    This class does not check the query's safety.
    """
    def __init__(self, engine: AsyncEngine):
        self._engine = engine

    async def run_query(self, sql: str) -> list[dict[str, Any]]:
        logger.debug("executing: %s", sql)
        started = perf_counter()
        async with get_connection(self._engine) as conn:
            try:
                result = await conn.exec_driver_sql(sql)
            except DBAPIError as e:
                logger.warning(
                    "query failed after %.1f ms: %s",
                    (perf_counter() - started) * 1000,
                    e,
                )
                raise ValueError(e.orig) from e
            rows = [dict(row) for row in result.mappings().all()]
            logger.info(
                "query ok: %d rows in %.1f ms",
                len(rows),
                (perf_counter() - started) * 1000,
            )
            return _coerce_rows(rows)
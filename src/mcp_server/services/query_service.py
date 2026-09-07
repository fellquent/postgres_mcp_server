"""Guarding, running and shaping the results of caller-supplied SELECTs."""

import logging
from typing import Any

from mcp_server.config import Settings
from mcp_server.exceptions import UnsafeQueryError
from mcp_server.repositories.query_repository import QueryRepository
from mcp_server.services.guard import apply_limit, validate_select

logger = logging.getLogger(__name__)


class QueryService:
    """Validates a SELECT, runs it, and reports whether results were capped."""

    def __init__(self, query_repository: QueryRepository, settings: Settings):
        self._query_repo = query_repository
        self._settings = settings

    async def run_query(self, sql: str) -> dict[str, Any]:
        """Validate and run `sql`, returning rows plus truncation metadata.

        One row beyond max_rows is fetched so truncation can be detected
        exactly rather than guessed; the extra row is never returned.

        `truncated` means this server's cap was applied. A smaller LIMIT set by
        the caller is honoured as intent and is not reported as truncation,
        even when more rows would have matched.

        Raises UnsafeQueryError if the guard rejects the query or the database
        refuses it.
        """
        # guard first; rejected sql never opens a connection
        try:
            expression = validate_select(sql)
            display_sql = apply_limit(expression, self._settings.max_rows)
            run_sql = apply_limit(expression, self._settings.max_rows + 1)
        except UnsafeQueryError as e:
            logger.warning("query rejected: %s | sql=%s", e, sql)
            raise
        rows = await self._query_repo.run_query(run_sql)
        if len(rows) > self._settings.max_rows:
            truncated = True
            rows = rows[: self._settings.max_rows]
            logger.debug(
                "result hit max_rows=%d, flagged truncated", self._settings.max_rows
            )
        else:
            truncated = False

        return {
            "sql": display_sql,
            "rows": rows,
            "row_count": len(rows),
            "truncated": truncated,
            "max_rows": self._settings.max_rows,
        }

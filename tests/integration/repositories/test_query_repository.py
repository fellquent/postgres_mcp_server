import pytest

from mcp_server.exceptions import (
    QueryFailedError,
    QueryTimeoutError,
    UnexpectedDatabaseError,
)

pytestmark = pytest.mark.integration


# ============================================================================
# happy path
# ============================================================================


class TestRunQuery:
    """Rows come back as plain dicts, in query order, with no extras."""

    async def test_returns_rows_as_dicts(self, query_repo):
        rows = await query_repo.run_query("SELECT title FROM books ORDER BY year")
        assert rows == [{"title": "Forest Song"}, {"title": "A Wizard of Earthsea"}]

    async def test_empty_result_is_empty_list(self, query_repo):
        assert await query_repo.run_query("SELECT * FROM books WHERE 1 = 0") == []

    async def test_literal_percent_is_not_a_placeholder(self, query_repo):
        rows = await query_repo.run_query("SELECT title FROM books WHERE title LIKE 'A%'")
        assert rows == [{"title": "A Wizard of Earthsea"}]

    async def test_bare_colon_is_not_a_bind_parameter(self, query_repo):
        # text() would treat :text as a named parameter and raise
        rows = await query_repo.run_query("SELECT 1::text AS x")
        assert rows == [{"x": "1"}]


# ============================================================================
# coercion of real driver types
# ============================================================================


class TestCoercionEndToEnd:
    """Values psycopg returns as Python objects arrive JSON-safe."""

    async def test_numeric_is_a_string(self, query_repo):
        # Decimal -> str, not float, so 19.99 stays exactly 19.99
        rows = await query_repo.run_query("SELECT price FROM products")
        assert rows[0]["price"] == "19.99"

    async def test_timestamp_is_iso8601_with_offset(self, query_repo):
        rows = await query_repo.run_query("SELECT now() AS ts")
        ts = rows[0]["ts"]
        assert isinstance(ts, str)
        # timestamptz comes back aware; the offset must survive so a reader
        # can't misinterpret the time by hours
        assert ts[-6] in "+-" and ts[-3] == ":"

    async def test_date_is_iso8601(self, query_repo):
        rows = await query_repo.run_query("SELECT DATE '2026-01-15' AS d")
        assert rows[0]["d"] == "2026-01-15"

    async def test_uuid_is_a_string(self, query_repo):
        rows = await query_repo.run_query("SELECT gen_random_uuid() AS u")
        assert isinstance(rows[0]["u"], str)
        assert len(rows[0]["u"]) == 36

    async def test_jsonb_and_arrays_pass_through(self, query_repo):
        rows = await query_repo.run_query("""SELECT '{"a": 1}'::jsonb AS j, ARRAY[1, 2] AS arr""")
        assert rows[0] == {"j": {"a": 1}, "arr": [1, 2]}

    async def test_null_stays_null(self, query_repo):
        rows = await query_repo.run_query("SELECT NULL::text AS n")
        assert rows[0]["n"] is None


# ============================================================================
# error classification
# ============================================================================


class TestErrorClassification:
    """Each kind of Postgres failure maps to the exception the caller needs.

    Caller mistakes become UserError subclasses whose message is safe to show.
    Anything else becomes an InternalError so a broken server is never
    reported to the model as its own fault.
    """

    async def test_unknown_table_is_query_failed(self, query_repo):
        with pytest.raises(QueryFailedError, match="does not exist"):
            await query_repo.run_query("SELECT * FROM nope")

    async def test_unknown_column_is_query_failed(self, query_repo):
        with pytest.raises(QueryFailedError, match="column"):
            await query_repo.run_query("SELECT nope FROM books")

    async def test_data_error_is_query_failed(self, query_repo):
        with pytest.raises(QueryFailedError, match="division by zero"):
            await query_repo.run_query("SELECT 1 / 0")

    async def test_timeout_is_query_timeout(self, short_timeout_repo):
        # this branch shipped with an AttributeError once and nothing caught
        # it: the happy path never reaches it, and it needs a connection
        # whose statement_timeout is short enough to actually fire
        with pytest.raises(QueryTimeoutError, match="100ms"):
            await short_timeout_repo.run_query("SELECT pg_sleep(2)")

    async def test_timeout_message_tells_caller_what_to_do(self, short_timeout_repo):
        with pytest.raises(QueryTimeoutError, match="WHERE"):
            await short_timeout_repo.run_query("SELECT pg_sleep(2)")


# ============================================================================
# read-only enforcement
# ============================================================================


class TestReadOnly:
    """A write that bypasses the guard is still refused by the connection.

    The guard is the usability layer; the read-only transaction and the role's
    grants are the boundary. These tests hit the repository directly, below
    the guard, to prove that boundary holds on its own.
    """

    @pytest.mark.parametrize(
        "sql",
        [
            "DELETE FROM books",
            "UPDATE books SET year = 0",
            "INSERT INTO authors (name) VALUES ('x')",
            "CREATE TABLE evil (x int)",
            "DROP TABLE books",
            # a data-modifying CTE has a SELECT root; only the transaction
            # flag catches it at this layer
            "WITH x AS (DELETE FROM books RETURNING *) SELECT * FROM x",
        ],
        ids=["delete", "update", "insert", "create", "drop", "cte_delete"],
    )
    async def test_write_is_refused(self, query_repo, sql):
        # ReadOnlySqlTransaction is not a ProgrammingError, so it lands in
        # the unexpected bucket. That is correct: a write reaching Postgres
        # means something bypassed the guard, which is a server bug worth an
        # ERROR log rather than a polite message to the model
        with pytest.raises(UnexpectedDatabaseError):
            await query_repo.run_query(sql)

    async def test_data_is_intact_afterwards(self, query_repo):
        rows = await query_repo.run_query("SELECT count(*) AS n FROM books")
        assert rows[0]["n"] == 2


# ============================================================================
# driver failures
# ============================================================================


class TestDriverFailures:
    """Connection-level failures become InternalError, never UserError.

    A healthy database never produces these, so the connection's execute is
    replaced with one that raises what psycopg would raise when the server
    goes away mid-query. That is the one case that must not be reported to
    the model as its own mistake.
    """

    async def test_operational_error_is_database_unavailable(self, query_repo, monkeypatch):
        import psycopg
        from sqlalchemy.exc import DBAPIError
        from sqlalchemy.ext.asyncio import AsyncConnection

        from mcp_server.exceptions import DatabaseUnavailableError

        async def _gone(self, sql, *a, **k):
            raise DBAPIError(sql, None, psycopg.OperationalError("server closed the connection"))

        monkeypatch.setattr(AsyncConnection, "exec_driver_sql", _gone)

        with pytest.raises(DatabaseUnavailableError, match="server closed"):
            await query_repo.run_query("SELECT 1")

    async def test_unknown_driver_error_is_unexpected(self, query_repo, monkeypatch):
        import psycopg
        from sqlalchemy.exc import DBAPIError
        from sqlalchemy.ext.asyncio import AsyncConnection

        async def _weird(self, sql, *a, **k):
            raise DBAPIError(sql, None, psycopg.InternalError("something novel"))

        monkeypatch.setattr(AsyncConnection, "exec_driver_sql", _weird)

        with pytest.raises(UnexpectedDatabaseError, match="something novel"):
            await query_repo.run_query("SELECT 1")

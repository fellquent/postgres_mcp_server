"""Unit tests for QueryService.

Covers the guard-then-execute ordering and the truncation logic, which has
never been unit-tested: it fetches one row beyond max_rows, so the fake
repository controls exactly how many rows come back and the assertions pin
what the service does with them. No database is involved.
"""

import logging

import pytest

from mcp_server.exceptions import QueryFailedError, UnsafeQueryError
from mcp_server.services.query_service import QueryService
from tests.conftest import make_settings
from tests.fakes import FakeQueryRepository


def _rows(n: int) -> list[dict[str, int]]:
    return [{"n": i} for i in range(n)]


# ============================================================================
# guard before execute
# ============================================================================


class TestGuardOrdering:
    """A rejected query never reaches the repository."""

    async def test_unsafe_query_is_rejected_before_execution(self):
        repo = FakeQueryRepository()
        svc = QueryService(repo, make_settings())

        with pytest.raises(UnsafeQueryError):
            await svc.run_query("DELETE FROM books")

        assert repo.executed == []

    async def test_rejection_is_logged_at_warning(self, caplog):
        svc = QueryService(FakeQueryRepository(), make_settings())
        with caplog.at_level(logging.WARNING, logger="mcp_server"), pytest.raises(UnsafeQueryError):
            await svc.run_query("DELETE FROM books")
        assert "query rejected" in caplog.text
        assert "DELETE FROM books" in caplog.text

    async def test_repository_error_propagates(self):
        repo = FakeQueryRepository(raises=QueryFailedError("relation nope does not exist"))
        svc = QueryService(repo, make_settings())
        with pytest.raises(QueryFailedError):
            await svc.run_query("SELECT * FROM nope")


# ============================================================================
# limit rewriting
# ============================================================================


class TestLimitRewriting:
    """The executed SQL and the reported SQL differ by exactly one row."""

    async def test_executes_with_one_extra_row(self):
        repo = FakeQueryRepository(rows=[])
        svc = QueryService(repo, make_settings(max_rows=100))

        await svc.run_query("SELECT * FROM books")

        # max_rows + 1 goes to the database so truncation can be detected
        assert repo.executed == ["SELECT * FROM books LIMIT 101"]

    async def test_reports_the_cap_not_the_probe(self):
        repo = FakeQueryRepository(rows=[])
        svc = QueryService(repo, make_settings(max_rows=100))

        result = await svc.run_query("SELECT * FROM books")

        # the caller must never see the 101 - it is an implementation detail
        # and would contradict max_rows in the same response
        assert result["sql"] == "SELECT * FROM books LIMIT 100"

    async def test_smaller_user_limit_is_kept_in_both(self):
        repo = FakeQueryRepository(rows=_rows(3))
        svc = QueryService(repo, make_settings(max_rows=100))

        result = await svc.run_query("SELECT * FROM books LIMIT 3")

        assert repo.executed == ["SELECT * FROM books LIMIT 3"]
        assert result["sql"] == "SELECT * FROM books LIMIT 3"

    async def test_larger_user_limit_is_capped(self):
        repo = FakeQueryRepository(rows=[])
        svc = QueryService(repo, make_settings(max_rows=100))

        result = await svc.run_query("SELECT * FROM books LIMIT 5000")

        assert repo.executed == ["SELECT * FROM books LIMIT 101"]
        assert result["sql"] == "SELECT * FROM books LIMIT 100"


# ============================================================================
# truncation detection
# ============================================================================


class TestTruncation:
    """truncated is exact: true only when a row beyond max_rows came back."""

    async def test_more_rows_than_cap_is_truncated(self):
        repo = FakeQueryRepository(rows=_rows(101))
        svc = QueryService(repo, make_settings(max_rows=100))

        result = await svc.run_query("SELECT * FROM t")

        assert result["truncated"] is True
        assert result["row_count"] == 100
        # the probe row is sliced off, never returned
        assert len(result["rows"]) == 100
        assert result["rows"][-1] == {"n": 99}

    async def test_exactly_cap_is_not_truncated(self):
        # the old len(rows) == max_rows check flagged this case; fetching
        # max_rows + 1 is what makes it distinguishable
        repo = FakeQueryRepository(rows=_rows(100))
        svc = QueryService(repo, make_settings(max_rows=100))

        result = await svc.run_query("SELECT * FROM t")

        assert result["truncated"] is False
        assert result["row_count"] == 100

    async def test_fewer_rows_than_cap_is_not_truncated(self):
        repo = FakeQueryRepository(rows=_rows(2))
        svc = QueryService(repo, make_settings(max_rows=100))

        result = await svc.run_query("SELECT * FROM t")

        assert result["truncated"] is False
        assert result["row_count"] == 2
        assert result["rows"] == _rows(2)

    async def test_empty_result_is_not_truncated(self):
        svc = QueryService(FakeQueryRepository(rows=[]), make_settings(max_rows=100))
        result = await svc.run_query("SELECT * FROM t")
        assert result["truncated"] is False
        assert result["rows"] == []

    async def test_truncation_is_logged(self, caplog):
        svc = QueryService(FakeQueryRepository(rows=_rows(101)), make_settings(max_rows=100))
        with caplog.at_level(logging.DEBUG, logger="mcp_server"):
            await svc.run_query("SELECT * FROM t")
        assert "flagged truncated" in caplog.text


# ============================================================================
# response shape
# ============================================================================


class TestResponseShape:
    """The result carries exactly the keys the tool docstring promises."""

    async def test_keys(self):
        svc = QueryService(FakeQueryRepository(rows=_rows(1)), make_settings(max_rows=50))
        result = await svc.run_query("SELECT 1")
        assert set(result) == {"sql", "rows", "row_count", "truncated", "max_rows"}

    async def test_max_rows_echoes_configuration(self):
        svc = QueryService(FakeQueryRepository(), make_settings(max_rows=42))
        result = await svc.run_query("SELECT 1")
        assert result["max_rows"] == 42

"""Tests for the run_query tool through FastMCP's in-process client.

Same approach as test_schema_tools: real tool over a real MCP session, fake
service underneath. This is the tool whose error path matters most, since
every guard rejection travels through it.
"""

import pytest
from fastmcp import Client, FastMCP
from fastmcp.exceptions import ToolError

from mcp_server.api.query_tools import register
from mcp_server.exceptions import (
    DatabaseUnavailableError,
    QueryFailedError,
    QueryTimeoutError,
    UnsafeQueryError,
)
from tests.fakes import FakeQueryService

RESULT = {
    "sql": "SELECT 1 LIMIT 100",
    "rows": [{"?column?": 1}],
    "row_count": 1,
    "truncated": False,
    "max_rows": 100,
}


def _client(service: FakeQueryService) -> Client:
    mcp = FastMCP("test")
    register(mcp, service)
    return Client(mcp)


# ============================================================================
# registration and happy path
# ============================================================================


class TestRunQuery:
    """The tool is registered, forwards the query, and returns the result."""

    async def test_is_registered_with_a_docstring(self):
        async with _client(FakeQueryService()) as client:
            tools = {t.name: t for t in await client.list_tools()}
        assert "run_query" in tools
        # the docstring must warn about truncation; that is the single most
        # important thing a model needs to know about this tool
        assert "truncated" in tools["run_query"].description

    async def test_forwards_query_to_service(self):
        svc = FakeQueryService(result=RESULT)
        async with _client(svc) as client:
            await client.call_tool("run_query", {"query": "SELECT 1"})
        assert svc.calls == ["SELECT 1"]

    async def test_returns_service_result(self):
        async with _client(FakeQueryService(result=RESULT)) as client:
            result = await client.call_tool("run_query", {"query": "SELECT 1"})
        assert result.data == RESULT


# ============================================================================
# error translation
# ============================================================================


class TestErrorTranslation:
    """Every UserError subclass reaches the caller with its message intact."""

    @pytest.mark.parametrize(
        "error",
        [
            UnsafeQueryError("DELETE is not allowed.", "DELETE FROM t"),
            QueryFailedError('relation "nope" does not exist'),
            QueryTimeoutError(5000),
        ],
        ids=["unsafe", "failed", "timeout"],
    )
    async def test_user_error_message_is_verbatim(self, error):
        async with _client(FakeQueryService(raises=error)) as client:
            with pytest.raises(ToolError) as exc:
                await client.call_tool("run_query", {"query": "x"})
        assert str(exc.value) == str(error)

    async def test_internal_error_is_not_translated(self):
        # "database unavailable" is not the model's fault and must not be
        # dressed up as if it were
        err = DatabaseUnavailableError("connection refused")
        async with _client(FakeQueryService(raises=err)) as client:
            with pytest.raises(ToolError) as exc:
                await client.call_tool("run_query", {"query": "SELECT 1"})
        assert str(exc.value).startswith("Error calling tool")

"""Tests for the schema tools through FastMCP's in-process client.

Client(mcp) runs the real tool functions over a real MCP session with no
transport, so this covers registration, argument handling, and the
UserError -> ToolError translation exactly as a connected model would see it.
The service underneath is a fake.
"""

import pytest
from fastmcp import Client, FastMCP
from fastmcp.exceptions import ToolError

from mcp_server.api.schema_tools import register
from mcp_server.exceptions import (
    CatalogError,
    SchemaNotAllowedError,
    TableNotFoundError,
)
from tests.fakes import FakeIntrospectionService


def _client(service: FakeIntrospectionService) -> Client:
    mcp = FastMCP("test")
    register(mcp, service)
    return Client(mcp)


# ============================================================================
# registration
# ============================================================================


class TestRegistration:
    """All three schema tools are attached with the names the model expects."""

    async def test_registers_three_tools(self):
        async with _client(FakeIntrospectionService()) as client:
            names = {t.name for t in await client.list_tools()}
        assert names == {"list_schemas", "list_tables", "describe_table"}

    async def test_tools_carry_docstrings(self):
        # the docstring is the prompt: an empty one means the model has no
        # idea when to call the tool
        async with _client(FakeIntrospectionService()) as client:
            for tool in await client.list_tools():
                assert tool.description, f"{tool.name} has no description"


# ============================================================================
# argument passing
# ============================================================================


class TestArguments:
    """Arguments reach the service unchanged, and defaults apply."""

    async def test_list_tables_passes_schema(self):
        svc = FakeIntrospectionService(result=[])
        async with _client(svc) as client:
            await client.call_tool("list_tables", {"schema": "sales"})
        assert svc.calls == [("list_tables", ("sales",))]

    async def test_list_tables_defaults_to_public(self):
        svc = FakeIntrospectionService(result=[])
        async with _client(svc) as client:
            await client.call_tool("list_tables", {})
        assert svc.calls == [("list_tables", ("public",))]

    async def test_describe_table_passes_both_names(self):
        svc = FakeIntrospectionService(result={"columns": []})
        async with _client(svc) as client:
            await client.call_tool("describe_table", {"schema": "public", "table": "Orders"})
        # case must survive the round trip; "Orders" and orders are different tables
        assert svc.calls == [("describe_table", ("public", "Orders"))]

    async def test_list_schemas_takes_no_arguments(self):
        svc = FakeIntrospectionService(result=["public"])
        async with _client(svc) as client:
            result = await client.call_tool("list_schemas", {})
        assert result.data == ["public"]


# ============================================================================
# results
# ============================================================================


class TestResults:
    """Service return values come back through the client intact."""

    async def test_list_tables_result(self):
        tables = [{"table_name": "books", "table_type": "table"}]
        async with _client(FakeIntrospectionService(result=tables)) as client:
            result = await client.call_tool("list_tables", {"schema": "public"})
        assert result.data == tables

    async def test_describe_table_result(self):
        described = {
            "schema": "public",
            "table": "books",
            "columns": [{"column_name": "id", "data_type": "INTEGER", "is_nullable": False}],
            "primary_key": ["id"],
            "foreign_keys": [],
        }
        async with _client(FakeIntrospectionService(result=described)) as client:
            result = await client.call_tool("describe_table", {"schema": "public", "table": "books"})
        assert result.data == described


# ============================================================================
# error translation
# ============================================================================


class TestErrorTranslation:
    """UserError becomes a ToolError carrying the message verbatim.

    Anything else is not translated. The client still sees a ToolError - the
    protocol has only one error shape - but FastMCP prefixes it with the tool
    name, which is how the two cases are told apart here.
    """

    async def test_schema_not_allowed_message_reaches_caller(self):
        err = SchemaNotAllowedError("sales", ["public"])
        async with _client(FakeIntrospectionService(raises=err)) as client:
            with pytest.raises(ToolError) as exc:
                await client.call_tool("list_tables", {"schema": "sales"})
        assert str(exc.value) == str(err)

    async def test_table_not_found_message_reaches_caller(self):
        err = TableNotFoundError("public", "nope")
        async with _client(FakeIntrospectionService(raises=err)) as client:
            with pytest.raises(ToolError, match="Use list_tables"):
                await client.call_tool("describe_table", {"schema": "public", "table": "nope"})

    async def test_internal_error_is_not_translated(self):
        # a CatalogError is the server's fault; the api layer must not
        # present it as a clean user-facing message
        async with _client(FakeIntrospectionService(raises=CatalogError("boom"))) as client:
            with pytest.raises(ToolError) as exc:
                await client.call_tool("list_tables", {"schema": "public"})
        assert str(exc.value).startswith("Error calling tool")

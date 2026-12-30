"""Unit tests for IntrospectionService.

The service holds one rule: the schema allow-list. These tests pin how that
rule is applied differently by each method, and that the service composes
repository calls without touching the data. No database is involved; the
repository is a fake that records what it was asked.
"""

import logging

import pytest

from mcp_server.exceptions import SchemaNotAllowedError, TableNotFoundError
from mcp_server.services.introspection_service import IntrospectionService
from tests.conftest import make_settings
from tests.fakes import FakeCatalogRepository

# ============================================================================
# allow-list: raise for a named schema
# ============================================================================


class TestSchemaAllowList:
    """Naming a schema outside the allow-list raises, before any DB call."""

    async def test_list_tables_rejects_disallowed_schema(self):
        repo = FakeCatalogRepository()
        svc = IntrospectionService(repo, make_settings(allowed_schemas=["public"]))

        with pytest.raises(SchemaNotAllowedError) as exc:
            await svc.list_tables("sales")

        assert exc.value.schema == "sales"
        assert exc.value.allowed == ["public"]
        # the repository must not have been consulted for a forbidden schema
        assert repo.calls == []

    async def test_describe_table_rejects_disallowed_schema(self):
        repo = FakeCatalogRepository()
        svc = IntrospectionService(repo, make_settings(allowed_schemas=["public"]))

        with pytest.raises(SchemaNotAllowedError):
            await svc.describe_table("sales", "orders_x")

        assert repo.calls == []

    async def test_message_names_the_allowed_schemas(self):
        svc = IntrospectionService(
            FakeCatalogRepository(), make_settings(allowed_schemas=["public", "hr"])
        )
        with pytest.raises(SchemaNotAllowedError, match=r"\['public', 'hr'\]"):
            await svc.list_tables("sales")

    async def test_denial_is_logged_at_warning(self, caplog):
        svc = IntrospectionService(FakeCatalogRepository(), make_settings())
        with caplog.at_level(logging.WARNING, logger="mcp_server"), pytest.raises(SchemaNotAllowedError):
            await svc.list_tables("sales")
        assert "schema denied: sales" in caplog.text

    async def test_allowed_schema_passes_through(self):
        repo = FakeCatalogRepository(tables=[{"table_name": "books", "table_type": "table"}])
        svc = IntrospectionService(repo, make_settings(allowed_schemas=["public"]))

        assert await svc.list_tables("public") == [{"table_name": "books", "table_type": "table"}]
        assert repo.calls == [("list_tables", ("public",))]


# ============================================================================
# allow-list: filter a listing
# ============================================================================


class TestListSchemas:
    """list_schemas filters silently rather than raising.

    The two behaviours are deliberately different: a caller asking "what can
    I see?" should get an answer, not an error naming things it can't use.
    """

    async def test_filters_to_allowed(self):
        repo = FakeCatalogRepository(schemas=["hr", "public", "sales"])
        svc = IntrospectionService(repo, make_settings(allowed_schemas=["public", "sales"]))
        assert await svc.list_schemas() == ["public", "sales"]

    async def test_allowed_but_absent_schema_is_omitted(self):
        # configured for a schema the database doesn't have: not an error,
        # it just isn't listed
        repo = FakeCatalogRepository(schemas=["public"])
        svc = IntrospectionService(repo, make_settings(allowed_schemas=["public", "ghost"]))
        assert await svc.list_schemas() == ["public"]

    async def test_nothing_allowed_gives_empty_list(self):
        repo = FakeCatalogRepository(schemas=["public"])
        svc = IntrospectionService(repo, make_settings(allowed_schemas=[]))
        assert await svc.list_schemas() == []

    async def test_preserves_repository_order(self):
        repo = FakeCatalogRepository(schemas=["b", "a", "c"])
        svc = IntrospectionService(repo, make_settings(allowed_schemas=["a", "b", "c"]))
        assert await svc.list_schemas() == ["b", "a", "c"]


# ============================================================================
# describe_table composition
# ============================================================================


class TestDescribeTable:
    """Three repository calls become one object in the documented shape."""

    async def test_composes_columns_key_and_foreign_keys(self):
        columns = [{"column_name": "id", "data_type": "INTEGER"}]
        fks = [{"constraint_name": "fk", "columns": ["a"], "foreign_table": "t", "foreign_columns": ["b"]}]
        repo = FakeCatalogRepository(columns=columns, primary_key=["id"], foreign_keys=fks)
        svc = IntrospectionService(repo, make_settings())

        result = await svc.describe_table("public", "books")

        assert result == {
            "schema": "public",
            "table": "books",
            "columns": columns,
            "primary_key": ["id"],
            "foreign_keys": fks,
        }

    async def test_calls_all_three_repository_methods_for_the_same_table(self):
        repo = FakeCatalogRepository(columns=[{"column_name": "id"}])
        svc = IntrospectionService(repo, make_settings())

        await svc.describe_table("public", "books")

        # gather runs them concurrently, so compare as a set rather than a
        # sequence
        assert set(repo.calls) == {
            ("describe_table", ("public", "books")),
            ("get_primary_key", ("public", "books")),
            ("get_foreign_keys", ("public", "books")),
        }

    async def test_table_not_found_propagates(self):
        repo = FakeCatalogRepository(raises=TableNotFoundError("public", "nope"))
        svc = IntrospectionService(repo, make_settings())

        with pytest.raises(TableNotFoundError) as exc:
            await svc.describe_table("public", "nope")

        assert exc.value.table == "nope"

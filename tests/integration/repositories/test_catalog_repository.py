import pytest
from sqlalchemy import event
from sqlalchemy.engine import Engine

from mcp_server.exceptions import TableNotFoundError

pytestmark = pytest.mark.integration


# ============================================================================
# list_schemas
# ============================================================================


class TestListSchemas:
    """System schemas are hidden; only schemas the role may USE are listed."""

    async def test_returns_user_schemas_in_order(self, catalog_repo):
        assert await catalog_repo.list_schemas() == ["public", "sales"]

    async def test_hides_system_schemas(self, catalog_repo):
        # Inspector's get_schema_names() returns pg_catalog and friends; the
        # repository dropped back to raw SQL specifically to filter them
        schemas = await catalog_repo.list_schemas()
        assert not any(s.startswith("pg_") or s == "information_schema" for s in schemas)


# ============================================================================
# list_tables
# ============================================================================


class TestListTables:
    """Every relation kind is listed, filtered to what the role can SELECT."""

    async def test_lists_all_readable_relations(self, catalog_repo):
        tables = await catalog_repo.list_tables("public")
        # 14 relations in fixtures.sql minus secret_table
        assert len(tables) == 13

    async def test_labels_each_relation_kind(self, catalog_repo):
        kinds = {t["table_name"]: t["table_type"] for t in await catalog_repo.list_tables("public")}
        assert kinds["books"] == "table"
        assert kinds["recent_books"] == "view"
        # information_schema.tables omits materialized views entirely
        assert kinds["book_stats"] == "materialized view"

    async def test_hides_table_without_select_grant(self, catalog_repo):
        # Inspector lists every relation regardless of privileges; only the
        # explicit has_table_privilege check keeps this out
        names = {t["table_name"] for t in await catalog_repo.list_tables("public")}
        assert "secret_table" not in names

    async def test_survives_embedded_quote_in_name(self, catalog_repo):
        # hand-quoting f'"{name}"' broke on this and poisoned the transaction,
        # taking every table after it down too
        names = {t["table_name"] for t in await catalog_repo.list_tables("public")}
        assert 'weird "name' in names

    async def test_does_not_mix_schemas(self, catalog_repo):
        names = {t["table_name"] for t in await catalog_repo.list_tables("public")}
        assert "customers" not in names

    async def test_unknown_schema_is_empty(self, catalog_repo):
        assert await catalog_repo.list_tables("nope") == []

    async def test_statement_count_does_not_scale_with_table_count(self, catalog_repo):
        # the privilege check used to be one round trip per relation; it is
        # now one query over an array, so the total stays constant:
        # 4 Inspector calls (tables, views, matviews, foreign tables) + 1
        statements = []

        def _count(conn, cursor, statement, parameters, context, executemany):
            statements.append(statement)

        event.listen(Engine, "before_cursor_execute", _count)
        try:
            await catalog_repo.list_tables("public")
        finally:
            event.remove(Engine, "before_cursor_execute", _count)

        assert len(statements) == 5


# ============================================================================
# get_primary_key
# ============================================================================


class TestGetPrimaryKey:
    """Key columns come back in key order, for exactly the table asked for."""

    async def test_composite_key_preserves_order(self, catalog_repo):
        # conkey is a positional array; an earlier ANY(indkey) join returned
        # these in arbitrary order
        assert await catalog_repo.get_primary_key("public", "orders") == ["region", "order_no"]

    async def test_name_lookup_is_case_sensitive(self, catalog_repo):
        # "Orders" and orders are different tables. A ::regclass cast folds
        # the case and silently returns the other table's key
        assert await catalog_repo.get_primary_key("public", "Orders") == ["id"]
        assert await catalog_repo.get_primary_key("public", "orders") != ["id"]

    async def test_table_without_key_is_empty(self, catalog_repo):
        assert await catalog_repo.get_primary_key("public", "no_pk") == []

    async def test_unknown_table_raises(self, catalog_repo):
        with pytest.raises(TableNotFoundError):
            await catalog_repo.get_primary_key("public", "nope")


# ============================================================================
# get_foreign_keys
# ============================================================================


class TestGetForeignKeys:
    """One entry per constraint, with local and foreign columns paired."""

    async def test_composite_key_is_one_entry(self, catalog_repo):
        # joining key_column_usage to constraint_column_usage produced four
        # rows here, three of them invented pairs
        fks = await catalog_repo.get_foreign_keys("public", "order_lines")
        assert len(fks) == 1

    async def test_composite_key_columns_are_paired(self, catalog_repo):
        fk = (await catalog_repo.get_foreign_keys("public", "order_lines"))[0]
        assert fk["columns"] == ["region", "order_no"]
        assert fk["foreign_columns"] == ["region", "order_no"]
        assert fk["foreign_table"] == "orders"

    async def test_same_schema_reference_names_its_schema(self, catalog_repo):
        fk = (await catalog_repo.get_foreign_keys("public", "order_lines"))[0]
        assert fk["foreign_schema"] == "public"

    async def test_cross_schema_reference_names_target_schema(self, catalog_repo):
        # Inspector reports referred_schema=None when the target is on the
        # search_path; the fallback must be the default schema, not the
        # schema of the referencing table
        fk = (await catalog_repo.get_foreign_keys("sales", "orders_x"))[0]
        assert fk["foreign_schema"] == "public"
        assert fk["foreign_table"] == "books"

    async def test_two_constraints_give_two_entries(self, catalog_repo):
        fks = await catalog_repo.get_foreign_keys("public", "reviews")
        assert len(fks) == 2
        assert {fk["foreign_table"] for fk in fks} == {"books", "authors"}

    async def test_self_reference(self, catalog_repo):
        fk = (await catalog_repo.get_foreign_keys("public", "employees"))[0]
        assert fk["foreign_table"] == "employees"
        assert fk["columns"] == ["manager_id"]

    async def test_table_without_keys_is_empty(self, catalog_repo):
        assert await catalog_repo.get_foreign_keys("public", "authors") == []

    async def test_unknown_table_raises(self, catalog_repo):
        with pytest.raises(TableNotFoundError):
            await catalog_repo.get_foreign_keys("public", "nope")


# ============================================================================
# describe_table
# ============================================================================


class TestDescribeTable:
    """Columns carry full types, real booleans, comments, and no tombstones."""

    @pytest.fixture
    async def products(self, catalog_repo):
        cols = await catalog_repo.describe_table("public", "products")
        return {c["column_name"]: c for c in cols}

    async def test_columns_in_declared_order(self, catalog_repo):
        names = [c["column_name"] for c in await catalog_repo.describe_table("public", "products")]
        assert names == ["id", "sku", "price", "note"]

    async def test_type_keeps_length(self, products):
        # information_schema.data_type drops the (50); a model needs the limit
        assert products["sku"]["data_type"] == "VARCHAR(50)"

    async def test_type_keeps_precision(self, products):
        assert products["price"]["data_type"] == "NUMERIC(10, 2)"

    async def test_nullable_is_a_real_bool(self, products):
        # information_schema gives the strings 'YES' / 'NO'
        assert products["sku"]["is_nullable"] is False
        assert products["note"]["is_nullable"] is True

    async def test_comment_is_surfaced(self, products):
        assert products["sku"]["comment"] == "Stock keeping unit, uppercase"
        assert products["note"]["comment"] is None

    async def test_default_is_surfaced(self, products):
        assert products["price"]["column_default"] is not None

    async def test_dropped_column_is_hidden(self, catalog_repo):
        # pg_attribute keeps a tombstone named ........pg.dropped.N........
        names = [c["column_name"] for c in await catalog_repo.describe_table("public", "with_dropped")]
        assert names == ["id", "keep"]

    async def test_view_has_columns(self, catalog_repo):
        names = [c["column_name"] for c in await catalog_repo.describe_table("public", "recent_books")]
        assert names == ["id", "title", "author_id", "year"]

    async def test_unknown_table_raises(self, catalog_repo):
        with pytest.raises(TableNotFoundError):
            await catalog_repo.describe_table("public", "nope")


# ============================================================================
# error translation
# ============================================================================


class TestErrorTranslation:
    """Driver failures inside an inspection become CatalogError.

    Cannot be provoked through the public methods against a healthy database,
    so _run_inspection is exercised directly with a callable that raises what
    SQLAlchemy would raise.
    """

    async def test_driver_error_becomes_catalog_error(self, catalog_repo):
        from sqlalchemy.exc import DBAPIError

        from mcp_server.exceptions import CatalogError

        def _boom(sync_conn):
            raise DBAPIError("SELECT 1", None, Exception("disk on fire"))

        with pytest.raises(CatalogError, match="disk on fire"):
            await catalog_repo._run_inspection(_boom)

    async def test_no_such_table_becomes_table_not_found(self, catalog_repo):
        # the branch the public methods do reach; pinned here too so the two
        # translations sit side by side
        with pytest.raises(TableNotFoundError) as exc:
            await catalog_repo.describe_table("public", "nope")
        assert exc.value.table == "nope"

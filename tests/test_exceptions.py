"""Tests for the exception hierarchy.

Two things matter about these classes: which side of the UserError /
InternalError line each one sits on, and the exact message it builds, since
that message is what a model reads.
"""

import pytest

from mcp_server import exceptions as exc

# ============================================================================
# classification
# ============================================================================


class TestHierarchy:
    """The UserError / InternalError split is what the api layer relies on."""

    @pytest.mark.parametrize(
        "cls",
        [
            exc.SchemaNotAllowedError,
            exc.TableNotFoundError,
            exc.UnsafeQueryError,
            exc.QueryFailedError,
            exc.QueryTimeoutError,
        ],
    )
    def test_user_errors_are_user_errors(self, cls):
        assert issubclass(cls, exc.UserError)
        assert not issubclass(cls, exc.InternalError)

    @pytest.mark.parametrize(
        "cls",
        [exc.CatalogError, exc.DatabaseUnavailableError, exc.UnexpectedDatabaseError],
    )
    def test_internal_errors_are_not_user_errors(self, cls):
        assert issubclass(cls, exc.InternalError)
        assert not issubclass(cls, exc.UserError)
        # nor ValueError: a leftover `except ValueError` must not catch these
        assert not issubclass(cls, ValueError)

    def test_user_error_is_still_a_value_error(self):
        # migration compatibility: existing except ValueError handlers keep working
        assert issubclass(exc.UserError, ValueError)

    def test_everything_shares_one_base(self):
        for cls in (exc.UserError, exc.InternalError):
            assert issubclass(cls, exc.McpServerError)


# ============================================================================
# messages and attributes
# ============================================================================


class TestMessages:
    """Each constructor stores its inputs and builds the message from them."""

    def test_schema_not_allowed(self):
        e = exc.SchemaNotAllowedError("sales", ["public", "hr"])
        assert e.schema == "sales"
        assert e.allowed == ["public", "hr"]
        assert str(e) == "Schema 'sales' is not allowed. Allowed: ['public', 'hr']"

    def test_table_not_found(self):
        e = exc.TableNotFoundError("public", "nope")
        assert (e.schema, e.table) == ("public", "nope")
        assert "public.nope" in str(e)
        # the message tells the caller what to do next
        assert "list_tables" in str(e)

    def test_unsafe_query_keeps_sql_out_of_message(self):
        e = exc.UnsafeQueryError("DELETE is not allowed.", "DELETE FROM secret_stuff")
        assert e.reason == "DELETE is not allowed."
        assert e.sql == "DELETE FROM secret_stuff"
        # sql is for logging only; echoing a large query back is noise
        assert str(e) == "DELETE is not allowed."

    def test_query_failed(self):
        e = exc.QueryFailedError("division by zero")
        assert e.detail == "division by zero"
        assert str(e) == "Query failed: division by zero"

    def test_query_timeout_names_limit_and_remedy(self):
        e = exc.QueryTimeoutError(5000)
        assert e.timeout_ms == 5000
        assert "5000ms" in str(e)
        assert "WHERE" in str(e)

    def test_catalog_error(self):
        e = exc.CatalogError("boom")
        assert e.detail == "boom"
        assert str(e) == "Catalog inspection failed: boom"

    def test_database_unavailable(self):
        e = exc.DatabaseUnavailableError("connection refused")
        assert e.detail == "connection refused"
        assert str(e) == "Database unavailable: connection refused"

    def test_unexpected_database_error(self):
        e = exc.UnexpectedDatabaseError("weird")
        assert e.detail == "weird"
        assert "weird" in str(e)

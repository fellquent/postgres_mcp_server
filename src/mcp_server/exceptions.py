class McpServerError(Exception):
    """Base class for every exception this application raises."""


class UserError(McpServerError, ValueError):
    """Raised when the caller (the model) made a mistake.

    The message is safe and useful to show back to the caller.
    """


class SchemaNotAllowedError(UserError):
    """A requested schema is not in the configured allow-list.

    Note the asymmetry: list_schemas silently filters schemas the
    caller isn't allowed to see, while requesting a specific
    disallowed schema (list_tables, describe_table, ...) raises this
    instead. Filtering a listing and rejecting a direct request are
    deliberately different behaviours.
    """

    def __init__(self, schema: str, allowed: list[str]):
        self.schema = schema
        self.allowed = allowed
        super().__init__(f"Schema '{schema}' is not allowed. Allowed: {allowed}")


class TableNotFoundError(UserError):
    """The requested table or view does not exist in the given schema."""

    def __init__(self, schema: str, table: str):
        self.schema = schema
        self.table = table
        super().__init__(
            f"Table '{schema}.{table}' does not exist. Use list_tables to see available tables."
        )


class UnsafeQueryError(UserError):
    """guard.py rejected the query: it isn't a single read-only SELECT.

    reason is the complete, model-facing sentence explaining what's
    wrong (e.g. "DELETE is not allowed."); sql is kept as an attribute
    only, for logging, so it never gets echoed back into the message.
    """

    def __init__(self, reason: str, sql: str):
        self.reason = reason
        self.sql = sql
        super().__init__(reason)


class QueryFailedError(UserError):
    """Postgres rejected the query itself — bad SQL, bad types, etc.

    Covers ProgrammingError and DataError specifically. Connection or
    driver-level failures are not the caller's fault and must not
    raise this — see DatabaseUnavailableError.
    """

    def __init__(self, detail: str):
        self.detail = detail
        super().__init__(f"Query failed: {detail}")


class QueryTimeoutError(UserError):
    """statement_timeout fired — the query was too slow to finish."""

    def __init__(self, timeout_ms: int):
        self.timeout_ms = timeout_ms
        super().__init__(
            f"Query exceeded the {timeout_ms}ms time limit. "
            "Add a WHERE clause or narrow the result set and try again."
        )


class InternalError(McpServerError):
    """Raised when something in the server itself is broken.

    The message may contain implementation details and must never be
    shown to the caller directly. Raise sites must log at ERROR before
    this escapes.
    """


class CatalogError(InternalError):
    """Schema introspection (Inspector) failed for a reason unrelated
    to the caller's request — not a missing table, not bad SQL."""

    def __init__(self, detail: str):
        self.detail = detail
        super().__init__(f"Catalog inspection failed: {detail}")


class DatabaseUnavailableError(InternalError):
    """The database connection failed or Postgres is unreachable —
    OperationalError / InterfaceError, not a query problem."""

    def __init__(self, detail: str):
        self.detail = detail
        super().__init__(f"Database unavailable: {detail}")

class UnexpectedDatabaseError(InternalError):
    """A driver-level failure that isn't a known connection or query
    problem — the catch-all when nothing more specific applies."""

    def __init__(self, detail: str):
        self.detail = detail
        super().__init__(f"Unexpected database error: {detail}")
import sqlglot
from sqlglot import exp, parse

from mcp_server.exceptions import UnsafeQueryError

FORBIDDEN_NODE_TYPES = {
    exp.Insert: "INSERT",
    exp.Update: "UPDATE",
    exp.Delete: "DELETE",
    exp.Create: "CREATE",
    exp.Drop: "DROP",
    exp.Alter: "ALTER",
    exp.Command: "this statement type",
    exp.Into: "SELECT ... INTO (it creates a table)",
    exp.Lock: "FOR UPDATE / FOR SHARE (it takes row locks)",
}
FORBIDDEN_TYPES = tuple(FORBIDDEN_NODE_TYPES)

def validate_select(sql_query: str) -> exp.Expression:
    """Validate and return the parsed expression. No LIMIT applied."""
    try:
        statements = parse(sql=sql_query, dialect="postgres")
    except sqlglot.ParseError as e:
        raise UnsafeQueryError(f"Could not parse SQL: {e}", sql_query) from e

    if len(statements) != 1:
        raise UnsafeQueryError(
            f"SQL query contains {len(statements)} statements, which is forbidden. "
            "Only a single SELECT statement is allowed.",
            sql_query,
        )

    root_node = statements[0]

    if not isinstance(root_node, (exp.Select, exp.Union)):
        raise UnsafeQueryError(
            f"Only SELECT queries are allowed; got {type(root_node).__name__.upper()}.",
            sql_query,
        )

    for node in root_node.walk():
        if isinstance(node, FORBIDDEN_TYPES):
            label = next(
                lbl
                for cls, lbl in FORBIDDEN_NODE_TYPES.items()
                if isinstance(node, cls)
            )
            raise UnsafeQueryError(
                f"{label} is not allowed. This server runs a single read-only SELECT.",
                sql_query,
            )

    return root_node

def apply_limit(expression: exp.Expression, max_rows: int) -> str:
    """Render with a LIMIT of at most max_rows. Does not mutate the input."""
    existing = expression.args.get("limit")
    current = int(existing.expression.name) if existing else None
    if current is None or current > max_rows:
        expression = expression.limit(max_rows)
    return expression.sql(dialect="postgres")

def validate_query(sql_query: str, max_rows: int) -> str:
    """Check that `sql_query` is a single read-only SELECT and cap its LIMIT.

    Returns the query re-rendered from its parse tree, with a LIMIT of at most
    `max_rows`. A smaller limit set by the caller is left alone.

    Raises UnsafeQueryError, with a message naming what was rejected, if the
    query fails to parse, contains more than one statement, is not a SELECT
    or UNION, or contains a write anywhere in its tree -- including inside a
    CTE, and including SELECT ... INTO and FOR UPDATE, which have a SELECT
    root and no write node of their own.
    """
    return apply_limit(validate_select(sql_query), max_rows)

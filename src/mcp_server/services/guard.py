"""Validation of caller-supplied SQL before it reaches the database.

This is a usability layer, not the security boundary. The database role has
SELECT only and every connection runs in a read-only transaction, so a write
that slipped past this guard would still be refused. What the guard adds is a
clear, actionable message instead of a Postgres permission error.
"""

import sqlglot
from sqlglot import exp, parse

FORBIDDEN_NODE_TYPES = {
    exp.Insert : "INSERT",
    exp.Update : "UPDATE",
    exp.Delete : "DELETE",
    exp.Create : "CREATE",
    exp.Drop : "DROP",
    exp.Alter : "ALTER",
    exp.Command : "this statement type",
    exp.Into : "SELECT ... INTO (it creates a table)",
    exp.Lock : "FOR UPDATE / FOR SHARE (it takes row locks)"
}
FORBIDDEN_TYPES = tuple(FORBIDDEN_NODE_TYPES)


def validate_query(sql_query: str, max_rows: int) -> str:
    """Check that `sql_query` is a single read-only SELECT and cap its LIMIT.

    Returns the query re-rendered from its parse tree, with a LIMIT of at most
    `max_rows`. A smaller limit set by the caller is left alone.

    Raises ValueError, with a message naming what was rejected, if the query
    fails to parse, contains more than one statement, is not a SELECT or UNION,
    or contains a write anywhere in its tree -- including inside a CTE, and
    including SELECT ... INTO and FOR UPDATE, which have a SELECT root and no
    write node of their own.
    """

    try:
        statements = parse(sql=sql_query, dialect="postgres")
    except sqlglot.ParseError as e:
        raise ValueError(e) from e
    
    if len(statements) != 1:
        raise ValueError(
            f"SQL query contains {len(statements)} statements, which is forbidden. Only a single SELECT statement is allowed."
        )
    
    root_node = statements[0]

    if not isinstance(root_node, (exp.Select, exp.Union)):
        raise ValueError(  # noqa: TRY004 - domain validation, not a type error
            f"Only SELECT queries are allowed; got {type(root_node).__name__.upper()}."
        )

    for node in root_node.walk():
        if isinstance(node, FORBIDDEN_TYPES):
            label = next(
                lbl for cls, lbl in FORBIDDEN_NODE_TYPES.items() if isinstance(node, cls)
            )
            raise ValueError(  # noqa: TRY004 - domain validation, not a type error
                f"{label} is not allowed. This server runs a single read-only SELECT."
            )

    existing_limit = root_node.args.get("limit")
    current = int(existing_limit.expression.name) if existing_limit else None
    if current is None or current > max_rows:
        root_node = root_node.limit(max_rows)

    return root_node.sql(dialect="postgres")
    
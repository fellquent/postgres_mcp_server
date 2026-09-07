"""Logging setup, called once from each entry point.

Logs go to stderr, never stdout: under the stdio transport stdout carries the
JSON-RPC stream, and a single stray line there breaks the protocol.
"""

import logging
import sys


def configure_logging(level: str) -> None:
    """Send logs to stderr and set the application log level.

    Third-party loggers stay at WARNING; `level` applies only to the
    mcp_server tree, so raising it to DEBUG does not drown the output in
    SQLAlchemy and HTTP internals.
    """
    # root logger stays quiet — avoiding third-party libs
    logging.basicConfig(
        level=logging.WARNING,
        stream=sys.stderr,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )

    # level from config
    logging.getLogger("mcp_server").setLevel(level)

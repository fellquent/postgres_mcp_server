"""Database engine and connection handling.

Everything this server does is read-only, and that is enforced at connect time
rather than by convention: see build_engine.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

from mcp_server.config import DbSettings


def build_engine(db_settings: DbSettings) -> AsyncEngine:
    """Create the pooled async engine for this process.

    The read-only flag and statement timeout are passed as libpq connect
    options, so every connection the pool hands out carries them and no caller
    can forget. pool_size=5 with no overflow suits a tool answering occasional
    questions: a sixth concurrent request waits rather than opening more
    connections.
    """
    # one engine per process, built once in server.py, never per request
    return create_async_engine(
        db_settings.sqlalchemy_url,
        connect_args={
            "options": (
                "-c default_transaction_read_only=on "
                f"-c statement_timeout={db_settings.statement_timeout_ms}"
            )
        },
        pool_size=5,
        max_overflow=0,
    )


@asynccontextmanager
async def get_connection(engine: AsyncEngine) -> AsyncGenerator[AsyncConnection]:
    """Yield a pooled connection, always rolling back on exit.

    SQLAlchemy would roll back anyway when the block exits; doing it explicitly
    states the intent, which is that this server never commits.
    """
    # same shape as the old get_cursor — caller gets a connection, rollback always
    async with engine.connect() as conn:
        try:
            yield conn
        finally:
            await conn.rollback()

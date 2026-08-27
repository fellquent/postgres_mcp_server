from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

from mcp_server.config import DbSettings


def build_engine(db_settings: DbSettings) -> AsyncEngine:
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
    # same shape as the old get_cursor — caller gets a connection, rollback always
    async with engine.connect() as conn:
        try:
            yield conn
        finally:
            await conn.rollback()
"""FastAPI application serving the MCP server over HTTP.

The MCP app is mounted at the root, not under a prefix: RFC 9728 requires the
OAuth .well-known documents to live at the host root, and a mounted app never
sees requests outside its own prefix.
"""

from contextlib import asynccontextmanager

from fastapi import FastAPI

from mcp_server.logging_config import configure_logging
from mcp_server.server import engine, mcp, settings

configure_logging(settings.log_level)

# path="/" avoids doubling: the mcp app's own default path is /mcp, so mounting
# it at /mcp would expose it at /mcp/mcp/. stateless_http keeps sessions out of
# process memory, so more than one uvicorn worker still works.
mcp_app = mcp.http_app(path="/", stateless_http=True)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Start the MCP session manager, and dispose the engine on shutdown."""
    # fastapi does not run the lifespan of mounted apps, so delegate explicitly
    async with mcp_app.lifespan(app):
        yield
    await engine.dispose()


app = FastAPI(lifespan=lifespan, title="Postgres MCP Server")


@app.get("/health")
async def health() -> dict[str, str]:
    """Liveness probe. Deliberately does not touch the database."""
    return {"status": "ok"}


app.mount("/", mcp_app)

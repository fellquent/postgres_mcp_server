"""Tests for the wiring modules: server.py, app.py and the stdio entry point.

server.py builds every object at import time, so importing it is the test of
the composition root. The environment is set explicitly before the import so
this passes on a machine with no .env at all. Nothing here touches Postgres:
the engine is lazy and only connects on first use.
"""

import importlib
import sys
from unittest.mock import AsyncMock
from uuid import uuid4

import httpx
import pytest

REQUIRED_ENV = {
    "DB_PASSWORD": "test",
    "MCP_AZURE_CLIENT_ID": str(uuid4()),
    "MCP_AZURE_CLIENT_SECRET": "test-secret",
    "MCP_AZURE_TENANT_ID": str(uuid4()),
}


@pytest.fixture
def wired(monkeypatch):
    """Import server.py and app.py under a controlled environment.

    Both modules are evicted from sys.modules first so the import really runs
    the composition code rather than returning a cached module built from
    whatever a previous test, or the developer's .env, happened to set.
    """
    for key, value in REQUIRED_ENV.items():
        monkeypatch.setenv(key, value)
    for name in ("mcp_server.app", "mcp_server.server"):
        sys.modules.pop(name, None)

    server = importlib.import_module("mcp_server.server")
    app = importlib.import_module("mcp_server.app")
    yield server, app

    for name in ("mcp_server.app", "mcp_server.server"):
        sys.modules.pop(name, None)


# ============================================================================
# composition root
# ============================================================================


class TestServer:
    """server.py builds the object graph and registers every tool."""

    async def test_registers_all_four_tools(self, wired):
        server, _ = wired
        names = {t.name for t in await server.mcp.list_tools()}
        assert names == {"list_schemas", "list_tables", "describe_table", "run_query"}

    def test_repositories_share_one_engine(self, wired):
        server, _ = wired
        # one pool per process; two engines would mean two pools
        assert server.catalog_repository._engine is server.engine
        assert server.query_repository._engine is server.engine

    def test_main_runs_the_stdio_transport(self, wired, monkeypatch):
        server, _ = wired
        calls = []
        monkeypatch.setattr(server.mcp, "run", lambda *a, **k: calls.append((a, k)))

        server.main()

        assert len(calls) == 1


# ============================================================================
# http wrapper
# ============================================================================


class TestApp:
    """app.py exposes /health and mounts the MCP app at the root."""

    async def test_health(self, wired):
        _, app = wired
        transport = httpx.ASGITransport(app=app.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.get("/health")
        assert response.status_code == 200
        assert response.json() == {"status": "ok"}

    async def test_mcp_endpoint_is_at_the_root(self, wired):
        _, app = wired
        transport = httpx.ASGITransport(app=app.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # no token: the auth provider must answer 401 with discovery
            # information, not 404 - that proves the mount is at /
            response = await client.post("/")
        assert response.status_code == 401
        assert "www-authenticate" in response.headers

    async def test_lifespan_disposes_engine_on_shutdown(self, wired, monkeypatch):
        server, app = wired
        dispose = AsyncMock()
        monkeypatch.setattr(server.engine, "dispose", dispose)

        async with app.app.router.lifespan_context(app.app):
            dispose.assert_not_called()

        # the pool is released exactly once, and only after shutdown
        dispose.assert_awaited_once()

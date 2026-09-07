"""Composition root: builds every object and wires the tools together.

This is the only module that sees all three layers. Both api modules export a
function named register, hence the aliased imports.
"""

import logging

from fastmcp import FastMCP
from fastmcp.server.auth.providers.azure import AzureProvider
from fastmcp.server.middleware.logging import LoggingMiddleware

from mcp_server.api.query_tools import register as query_register
from mcp_server.api.schema_tools import register as schema_register
from mcp_server.config import DbSettings, Settings
from mcp_server.logging_config import configure_logging
from mcp_server.repositories.catalog_repository import CatalogRepository
from mcp_server.repositories.connection import build_engine
from mcp_server.repositories.query_repository import QueryRepository
from mcp_server.services.introspection_service import IntrospectionService
from mcp_server.services.query_service import QueryService

settings = Settings()
db_settings = DbSettings()

auth_provider = AzureProvider(
    client_id=str(settings.azure_client_id),
    client_secret=settings.azure_client_secret.get_secret_value(),
    tenant_id=str(settings.azure_tenant_id),
    base_url=settings.base_url,
    required_scopes=[settings.azure_scope],
)

# composition root
mcp = FastMCP("MCP Server", auth=auth_provider)

mcp.add_middleware(
    LoggingMiddleware(
        logger=logging.getLogger("mcp_server.tools"),
        log_level=logging.INFO,
        include_payloads=True,
        max_payload_length=500,
    )
)

engine = build_engine(db_settings=db_settings)

catalog_repository = CatalogRepository(engine)
query_repository = QueryRepository(engine, db_settings.statement_timeout_ms)

introspection_service = IntrospectionService(catalog_repository, settings)
query_service = QueryService(query_repository, settings)

schema_register(mcp, introspection_service)
query_register(mcp, query_service)


def main():
    """Entry point for the stdio transport (`python -m mcp_server`)."""
    configure_logging(settings.log_level)
    mcp.run()

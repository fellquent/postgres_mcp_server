"""Fixtures shared by every test module, unit and integration alike."""

from uuid import uuid4

import pytest

from mcp_server.config import Settings


def make_settings(**overrides) -> Settings:
    """Build a Settings with the required Azure fields filled in.

    Reads nothing from .env, so a test's behaviour cannot depend on what the
    developer happens to have configured locally.
    """
    values = {
        "azure_client_id": uuid4(),
        "azure_client_secret": "test-secret",
        "azure_tenant_id": uuid4(),
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


@pytest.fixture
def settings() -> Settings:
    return make_settings()

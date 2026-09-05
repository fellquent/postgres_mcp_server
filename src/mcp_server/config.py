"""Application settings, loaded from environment variables and .env.

Two independent classes with separate prefixes: DbSettings (DB_) is what the
repository layer needs, Settings (MCP_) is what the services and API layer
need. Keeping them apart means the repositories never see the Azure secret and
the API layer never sees the database password.
"""

import uuid
from pathlib import Path
from urllib.parse import quote_plus

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

# absolute, not ".env": a stdio server is spawned with an unpredictable cwd
env_path = Path(__file__).resolve().parents[2] / ".env"


class DbSettings(BaseSettings):
    """Database connection settings, read from DB_* environment variables.

    Only `password` is required; a server that starts without one would connect
    somewhere unintended rather than failing loudly.
    """

    model_config = SettingsConfigDict(
        env_file=env_path,
        env_file_encoding="utf-8",
        env_prefix="DB_",
        extra="ignore",
    )

    user: str = Field(default="mcp_ro")
    # no default: a missing password should fail at startup, not connect somewhere else
    password: SecretStr
    host: str = Field(default="localhost")
    port: int = Field(default=5432)
    name: str = Field(default="playground")
    statement_timeout_ms: int = Field(default=5000)

    @property
    def url(self) -> str:
        """libpq connection string. Contains the password in clear text."""
        # Return the UNSAFE database URL in the format: postgresql://user:password@host:port/name
        # quote_plus: a / # or ? in the password would otherwise corrupt the url
        user = quote_plus(self.user)
        password = quote_plus(self.password.get_secret_value())
        return f"postgresql://{user}:{password}@{self.host}:{self.port}/{self.name}"

    @property
    def sqlalchemy_url(self) -> str:
        """Same URL with the psycopg 3 driver named explicitly.

        Without the +psycopg suffix SQLAlchemy defaults to the psycopg2
        dialect, which this project does not install.
        """
        return (self.url).replace("postgresql://", "postgresql+psycopg://", 1)


class Settings(BaseSettings):
    """Server behaviour and auth settings, read from MCP_* environment variables.

    The Azure fields have no defaults: without them the server would start and
    serve the database with no authentication at all.
    """

    model_config = SettingsConfigDict(
        env_file=env_path,
        env_file_encoding="utf-8",
        env_prefix="MCP_",
        extra="ignore",
    )

    max_rows: int = Field(default=100)
    allowed_schemas: list[str] = Field(default_factory=lambda: ["public"])
    log_level: str = "INFO"

    # auth
    azure_client_id: uuid.UUID
    azure_client_secret: SecretStr
    azure_tenant_id: uuid.UUID
    azure_scope: str = "mcp-access"
    base_url: str = "http://localhost:8000"

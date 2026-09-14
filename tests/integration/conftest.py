import logging
import os
import uuid
from collections.abc import Generator
from time import perf_counter

import pytest
import pytest_asyncio
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError

from mcp_server.config import DbSettings
from mcp_server.repositories.catalog_repository import CatalogRepository
from mcp_server.repositories.connection import build_engine
from mcp_server.repositories.query_repository import QueryRepository

# own logger name so `-o log_cli_level=INFO` can show fixture activity without
# turning on the whole mcp_server tree
logger = logging.getLogger("tests.integration.db")


def _redact(url: str) -> str:
    # the admin DSN carries a password; never let it into the log
    return make_url(url).render_as_string(hide_password=True)


def _admin_dsn(dbname: str = "postgres") -> str:
    username = os.environ.get("TEST_DB_ADMIN_USER", "admin")
    password = os.environ.get("TEST_DB_ADMIN_PASSWORD", "admin")
    host = os.environ.get("TEST_DB_HOST", "localhost")
    port = os.environ.get("TEST_DB_PORT", "5432")
    return f"postgresql+psycopg://{username}:{password}@{host}:{port}/{dbname}"


def _test_role_dsn(dbname: str) -> str:
    host = os.environ.get("TEST_DB_HOST", "localhost")
    port = os.environ.get("TEST_DB_PORT", "5432")
    return f"postgresql+psycopg://mcp_ro_test:test@{host}:{port}/{dbname}"


@pytest.fixture(scope="session")
def admin_url() -> str:
    url = _admin_dsn()
    try:
        engine = create_engine(url)
        with engine.connect():
            pass
        engine.dispose()
    except SQLAlchemyError as e:
        logger.warning("skipping integration tests: cannot reach %s: %s", _redact(url), e)
        pytest.skip(f"Failed to connect to the DB at {_redact(url)}")
    logger.info("admin connection ok: %s", _redact(url))
    return url


@pytest.fixture(scope="session")
def test_database(admin_url: str, test_role: str) -> Generator[str]:
    db_name = f"mcp_test_{uuid.uuid4().hex[:8]}"

    admin_engine = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    with admin_engine.connect() as conn:
        conn.exec_driver_sql(f"CREATE DATABASE {db_name}")
    admin_engine.dispose()
    logger.info("created database %s", db_name)

    yield db_name

    # WITH (FORCE) kicks any connection still open; without it a leaked engine
    # would leave this database behind on every run
    admin_engine = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    with admin_engine.connect() as conn:
        conn.exec_driver_sql(f"DROP DATABASE {db_name} WITH (FORCE)")
    admin_engine.dispose()
    logger.info("dropped database %s", db_name)


@pytest.fixture(scope="session")
def test_role(admin_url: str) -> Generator[str]:
    admin_engine = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    with admin_engine.connect() as conn:
        # roles are cluster-wide, so one can survive a crashed previous run
        conn.exec_driver_sql("DROP ROLE IF EXISTS mcp_ro_test")
        conn.exec_driver_sql("CREATE ROLE mcp_ro_test LOGIN PASSWORD 'test'")
    admin_engine.dispose()
    logger.info("created role mcp_ro_test")

    yield "mcp_ro_test"

    admin_engine = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    with admin_engine.connect() as conn:
        conn.exec_driver_sql("DROP ROLE IF EXISTS mcp_ro_test")
    admin_engine.dispose()
    logger.info("dropped role mcp_ro_test")


@pytest.fixture(scope="session")
def schema(admin_url: str, test_database: str, test_role: str) -> None:
    dsn = _admin_dsn(test_database)
    admin_engine = create_engine(dsn, isolation_level="AUTOCOMMIT")

    sql_path = os.path.join(os.path.dirname(__file__), "fixtures.sql")
    with open(sql_path) as f:
        sql_text = f.read()

    started = perf_counter()
    with admin_engine.connect() as conn:
        conn.exec_driver_sql(sql_text)
        conn.exec_driver_sql(f"GRANT SELECT ON ALL TABLES IN SCHEMA public TO {test_role}")
        conn.exec_driver_sql(f"REVOKE SELECT ON secret_table FROM {test_role}")
        conn.exec_driver_sql(f"GRANT USAGE ON SCHEMA sales TO {test_role}")

        # count what actually landed so a silently truncated fixtures.sql
        # shows up here rather than as a confusing test failure later
        relations = conn.exec_driver_sql(
            "SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname IN ('public', 'sales') AND c.relkind IN ('r', 'v', 'm', 'f')"
        ).scalar()

    admin_engine.dispose()
    logger.info(
        "loaded fixtures.sql into %s: %d relations, grants applied to %s, %.0f ms",
        test_database,
        relations,
        test_role,
        (perf_counter() - started) * 1000,
    )


@pytest.fixture(scope="session")
def ro_settings(test_database: str) -> DbSettings:
    return DbSettings(
        _env_file=None,
        user="mcp_ro_test",
        password="test",
        name=test_database,
        host=os.environ.get("TEST_DB_HOST", "localhost"),
        port=int(os.environ.get("TEST_DB_PORT", "5432")),
    )


@pytest_asyncio.fixture(scope="session")
async def engine(schema: None, ro_settings: DbSettings):
    eng = build_engine(ro_settings)
    logger.info(
        "read-only engine ready: %s@%s timeout=%dms",
        ro_settings.user,
        ro_settings.name,
        ro_settings.statement_timeout_ms,
    )
    yield eng
    await eng.dispose()
    logger.info("read-only engine disposed")

@pytest.fixture
def catalog_repo(engine):
    return CatalogRepository(engine)


@pytest.fixture
def query_repo(engine, ro_settings: DbSettings):
    return QueryRepository(engine, timeout_ms=ro_settings.statement_timeout_ms)


@pytest_asyncio.fixture(scope="session")
async def short_timeout_repo(schema: None, ro_settings: DbSettings):
    # statement_timeout is a connect-time option, so a different timeout means
    # a different engine - it can't be changed on the shared one per test
    settings = ro_settings.model_copy(update={"statement_timeout_ms": 100})
    eng = build_engine(settings)
    logger.info("short-timeout engine ready: timeout=%dms", settings.statement_timeout_ms)
    yield QueryRepository(eng, timeout_ms=settings.statement_timeout_ms)
    await eng.dispose()
    logger.info("short-timeout engine disposed")
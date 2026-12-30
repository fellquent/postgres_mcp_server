"""Tests for configure_logging.

The one property that matters: the configured level applies to the
mcp_server tree only. Third-party loggers stay at WARNING so DEBUG does not
flood the output with SQLAlchemy and HTTP internals.
"""

import logging

import pytest

from mcp_server.logging_config import configure_logging


@pytest.fixture(autouse=True)
def _restore_logging():
    # basicConfig mutates global state; put it back so other tests that use
    # caplog are not affected by whatever level this module set
    root = logging.getLogger()
    app = logging.getLogger("mcp_server")
    saved = (root.level, list(root.handlers), app.level)
    yield
    root.setLevel(saved[0])
    root.handlers[:] = saved[1]
    app.setLevel(saved[2])


class TestConfigureLogging:
    """Levels land on the right loggers and nowhere else."""

    def test_sets_application_level(self):
        configure_logging("DEBUG")
        assert logging.getLogger("mcp_server").level == logging.DEBUG

    def test_child_loggers_inherit(self):
        configure_logging("DEBUG")
        child = logging.getLogger("mcp_server.repositories.query_repository")
        assert child.getEffectiveLevel() == logging.DEBUG

    def test_third_party_loggers_stay_at_warning(self):
        configure_logging("DEBUG")
        # a logger outside the mcp_server tree resolves to the root's level
        assert logging.getLogger("sqlalchemy.engine").getEffectiveLevel() == logging.WARNING

    def test_accepts_level_name(self):
        configure_logging("ERROR")
        assert logging.getLogger("mcp_server").level == logging.ERROR

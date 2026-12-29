"""
Pytest configuration for tests.

Provides fixtures for database, settings, and async session management.
"""

import os
import sys

import pytest
import pytest_asyncio
from unittest.mock import patch, MagicMock
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine, async_sessionmaker

from _db_guard import TestDatabaseRefused, resolve_test_database_url

# A-00: tests only ever run against an explicit, dedicated *_test database.
# This runs before any app module is imported, so settings, the app engine and
# Alembic subprocesses (which inherit os.environ) all point at the test DB.
try:
    os.environ["DATABASE_URL"] = resolve_test_database_url(os.environ)
except TestDatabaseRefused as exc:
    pytest.exit(str(exc), returncode=pytest.ExitCode.USAGE_ERROR)

# Set required environment variables before importing settings
os.environ.setdefault("SECRET_KEY", "test-secret-key-for-testing-only")
os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("DEBUG", "False")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379")
# A-41: the app refuses to start without an integration master key, so the suite supplies a fixed,
# test-only key unless the environment exports one (a key file or key). This also keeps the tests
# from picking up a developer's real key from backend/.env.
if not (os.environ.get("INTEGRATION_MASTER_KEY") or os.environ.get("INTEGRATION_MASTER_KEY_FILE")):
    os.environ["INTEGRATION_MASTER_KEY"] = "hms-test-suite-integration-master-key-not-a-secret"

# Now safe to import app config
from app.core.config import settings


@pytest.fixture(autouse=True)
def _no_connection_from_another_test():
    """Every test has its own event loop, and a database connection works only in the loop that opened it."""
    yield
    engine_module = sys.modules.get("app.db.engine")
    if engine_module is not None:
        engine_module.engine.sync_engine.dispose(close=False)


@pytest_asyncio.fixture
async def async_engine():
    """Create async engine for test database."""
    engine = create_async_engine(
        settings.DATABASE_URL,
        echo=False,
        pool_pre_ping=True,
        pool_recycle=3600,
    )
    yield engine
    await engine.dispose()


@pytest.fixture
def async_session_maker(async_engine):
    """Create async session factory."""
    return async_sessionmaker(
        async_engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
    )


@pytest_asyncio.fixture
async def async_session(async_session_maker):
    """Provide a test async session."""
    async with async_session_maker() as session:
        yield session


@pytest.fixture
def settings_fixture():
    """Provide application settings."""
    return settings


@pytest.fixture
def mock_session():
    """Provide a mock async session for unit tests."""
    from unittest.mock import AsyncMock
    return AsyncMock(spec=AsyncSession)

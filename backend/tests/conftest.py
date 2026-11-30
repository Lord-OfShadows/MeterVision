"""
Test configuration.

Unit tests (tests/unit) need nothing external.

API / integration tests (tests/api) need a THROWAWAY PostgreSQL 14+ server.
They create their own database, apply every migration + seed data, and run
each test inside a transaction that is rolled back. Point them at a server
with MV_TEST_PG_DSN, e.g.

    MV_TEST_PG_DSN="host=/var/run/postgresql port=5432 user=postgres" pytest

Never point MV_TEST_PG_DSN at a production server. When it is not set the
API tests are skipped.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

# Settings are read at import time - provide safe test values first.
os.environ.setdefault("SUPABASE_URL", "http://supabase.test")
os.environ.setdefault("SUPABASE_SERVICE_KEY", "test-service-key")
os.environ.setdefault("JWT_SECRET", "test-secret-" + "x" * 40)
os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("PRELOAD_MODELS", "false")
os.environ.setdefault("LOG_LEVEL", "WARNING")

TEST_DB = "metervision_pytest"

ADMIN_ID = "11111111-1111-4111-8111-111111111111"
OFFICER_ID = "22222222-2222-4222-8222-222222222222"
LCR_ID = "33333333-3333-4333-8333-333333333333"


def _dsn() -> str | None:
    return os.environ.get("MV_TEST_PG_DSN")


@pytest.fixture(scope="session")
def pg_database():
    dsn = _dsn()
    if not dsn:
        pytest.skip("MV_TEST_PG_DSN not set - skipping database-backed API tests")
    import psycopg

    with psycopg.connect(dsn + " dbname=postgres", autocommit=True) as admin:
        admin.execute(f'DROP DATABASE IF EXISTS "{TEST_DB}"')
        admin.execute(f'CREATE DATABASE "{TEST_DB}"')

    migrations = sorted((BACKEND / "database" / "migrations").glob("*.sql"))
    with psycopg.connect(dsn + f" dbname={TEST_DB}", autocommit=True) as conn:
        for path in migrations + [BACKEND / "database" / "seed_data.sql"]:
            conn.execute(path.read_text())
    yield dsn + f" dbname={TEST_DB}"


@pytest.fixture
def db(pg_database):
    import psycopg

    from tests.fakes.pg_client import PgClient

    conn = psycopg.connect(pg_database)  # autocommit off: one transaction per test
    client = PgClient(conn)
    try:
        yield client
    finally:
        conn.rollback()
        conn.close()


@pytest.fixture
def app_client(db):
    from fastapi.testclient import TestClient

    from app.core.deps import get_supabase
    from app.main import app

    app.dependency_overrides[get_supabase] = lambda: db
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client
    app.dependency_overrides.clear()


def token_for(user_id: str, role: str, email: str = "user@test", version: int = 0) -> str:
    from app.core.security import create_access_token

    return create_access_token(user_id, email, role, version)


def auth(user_id: str, role: str, version: int = 0) -> dict:
    return {"Authorization": f"Bearer {token_for(user_id, role, version=version)}"}


@pytest.fixture
def admin_h():
    return auth(ADMIN_ID, "admin")


@pytest.fixture
def officer_h():
    return auth(OFFICER_ID, "officer")


@pytest.fixture
def lcr_h():
    return auth(LCR_ID, "lcr")

"""Runs tests/sql/test_workflow_functions.sql (rolled back) against the test DB."""

from pathlib import Path

import psycopg


def test_workflow_functions_sql(pg_database):
    script = (Path(__file__).resolve().parents[1] / "sql" / "test_workflow_functions.sql").read_text()
    with psycopg.connect(pg_database, autocommit=True) as conn:
        # The script manages its own BEGIN/ROLLBACK and raises on failure.
        conn.execute(script)

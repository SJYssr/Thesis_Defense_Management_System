"""Run concurrency tests in a disposable schema inside an explicitly supplied PostgreSQL database."""
import os
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from sqlalchemy import create_engine
from sqlalchemy.engine import make_url


@contextmanager
def postgres_schema():
    url = make_url(os.environ["TEST_POSTGRES_URL"])
    if url.get_backend_name() != "postgresql":
        raise ValueError("TEST_POSTGRES_URL must select PostgreSQL")
    name = "test_graduation_" + uuid4().hex
    admin = create_engine(url)
    scoped = url.update_query_dict({"options": f"-csearch_path={name}"})
    engine = create_engine(scoped)
    try:
        with admin.begin() as connection:
            connection.exec_driver_sql(f"CREATE SCHEMA {name}")
        try:
            subprocess.run(
                [sys.executable, "-m", "alembic", "upgrade", "head"],
                cwd=Path(__file__).resolve().parents[1],
                env={**os.environ, "ALEMBIC_DATABASE_URL": scoped.render_as_string(hide_password=False)},
                check=True, capture_output=True,
            )
            yield engine
        finally:
            engine.dispose()
            with admin.begin() as connection:
                connection.exec_driver_sql(f"DROP SCHEMA {name} CASCADE")
    finally:
        admin.dispose()

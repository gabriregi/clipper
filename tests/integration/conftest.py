"""Fixture per i test di integrazione: richiedono i servizi di docker compose."""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import psycopg
import pytest
from sqlalchemy.engine import make_url

from clipper.doctor import libpq_dsn
from clipper.settings import Settings


@pytest.fixture
def empty_database_url() -> Iterator[str]:
    """Crea un database vuoto e temporaneo sullo stesso server di DATABASE_URL."""
    base = make_url(Settings().database_url)
    name = f"clipper_test_{uuid.uuid4().hex[:12]}"
    admin_dsn = libpq_dsn(base.render_as_string(hide_password=False))
    with psycopg.connect(admin_dsn, autocommit=True) as conn:
        conn.execute(f'CREATE DATABASE "{name}"')
    try:
        yield base.set(database=name).render_as_string(hide_password=False)
    finally:
        with psycopg.connect(admin_dsn, autocommit=True) as conn:
            conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')

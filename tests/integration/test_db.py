"""Migrazioni e repository su Postgres vero (`docker compose up -d`)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from clipper.contracts import ClipState, IllegalTransitionError, SourceVideo
from clipper.db import migrate
from clipper.db import repository as repo
from clipper.db.models import Base

pytestmark = pytest.mark.integration

TABLES = {"sources", "source_videos", "clips", "reviews", "posts", "metrics", "jobs"}
NOW = datetime(2026, 9, 26, 12, 0, tzinfo=UTC)


def tables(url: str) -> set[str]:
    engine = create_engine(url)
    try:
        return set(inspect(engine).get_table_names())
    finally:
        engine.dispose()


def test_migration_up_down_on_empty_db(empty_database_url: str) -> None:
    assert tables(empty_database_url) == set()
    migrate.upgrade(empty_database_url)
    assert tables(empty_database_url) == TABLES | {"alembic_version"}
    migrate.downgrade(empty_database_url, "base")
    assert tables(empty_database_url) == {"alembic_version"}
    migrate.upgrade(empty_database_url)  # di nuovo su, dopo il giro completo
    assert tables(empty_database_url) >= TABLES


def test_migrations_match_models(empty_database_url: str) -> None:
    """Nessuna differenza tra i modelli SQLAlchemy e lo schema prodotto da alembic."""
    migrate.upgrade(empty_database_url)
    engine = create_engine(empty_database_url)
    try:
        with engine.connect() as conn:
            diff: list[Any] = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    finally:
        engine.dispose()
    assert diff == []


@pytest.fixture
def session(empty_database_url: str) -> Iterator[Session]:
    migrate.upgrade(empty_database_url)
    engine = create_engine(empty_database_url)
    with sessionmaker(engine)() as s:
        yield s
    engine.dispose()


def test_upsert_source_video_idempotent_on_postgres(session: Session) -> None:
    repo.upsert_source(session, "UC1")
    video = SourceVideo(video_id="vid1", source_id="UC1", ingested_at=NOW)
    results = [repo.upsert_source_video(session, video) for _ in range(3)]
    session.commit()
    assert results == [True, False, False]
    count = session.execute(text("SELECT count(*) FROM source_videos")).scalar_one()
    assert count == 1
    stored = repo.get_source_video(session, "vid1")
    assert stored is not None
    assert stored.ingested_at == NOW


def test_transitions_on_postgres(session: Session) -> None:
    repo.upsert_source(session, "UC1")
    repo.upsert_source_video(session, SourceVideo(video_id="v", source_id="UC1", ingested_at=NOW))
    repo.transition_source_video(session, "v", ClipState.ACQUIRED)
    session.commit()
    with pytest.raises(IllegalTransitionError):
        repo.transition_source_video(session, "v", ClipState.DISCOVERED)


def test_check_constraint_rejects_unknown_state(session: Session) -> None:
    repo.upsert_source(session, "UC1")
    session.commit()
    with pytest.raises(IntegrityError):
        session.execute(
            text(
                "INSERT INTO source_videos (video_id, source_id, ingested_at, state) "
                "VALUES ('x', 'UC1', now(), 'BOGUS')"
            )
        )

"""Migrazioni e repository su Postgres vero (`docker compose up -d`)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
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


def test_enrich_source_video_updates_fields_without_touching_state(session: Session) -> None:
    repo.upsert_source(session, "UC1")
    repo.upsert_source_video(session, SourceVideo(video_id="v", source_id="UC1", ingested_at=NOW))
    session.commit()
    repo.enrich_source_video(session, "v", title="Real title", duration_s=725.0, is_live=False)
    session.commit()
    stored = repo.get_source_video(session, "v")
    assert stored is not None
    assert (stored.title, stored.duration_s, stored.state) == (
        "Real title",
        725.0,
        ClipState.DISCOVERED,
    )


def test_enrich_missing_video_raises(session: Session) -> None:
    with pytest.raises(repo.NotFoundError):
        repo.enrich_source_video(session, "ghost", title="x", duration_s=1.0, is_live=False)


def test_websub_subscription_bookkeeping_and_renewal_query(session: Session) -> None:
    repo.upsert_source(session, "UC1")
    repo.upsert_source(session, "UC2")
    session.commit()

    # UC1 mai sottoscritto, UC2 sottoscritto di recente: solo UC1 è da rinnovare.
    repo.record_websub_subscription(session, "UC2", NOW, lease_seconds=345600)
    session.commit()
    due = repo.sources_due_for_websub_renewal(session, NOW, renew_margin_s=43200)
    assert {s.source_id for s in due} == {"UC1"}

    # Rinnovando UC1, sparisce dai "da rinnovare"; se poi la lease sta per scadere, ricompare.
    repo.record_websub_subscription(session, "UC1", NOW, lease_seconds=345600)
    session.commit()
    assert repo.sources_due_for_websub_renewal(session, NOW, renew_margin_s=43200) == []
    almost_expired = NOW + timedelta(seconds=345600 - 43200 + 1)
    due_later = repo.sources_due_for_websub_renewal(session, almost_expired, renew_margin_s=43200)
    assert {s.source_id for s in due_later} == {"UC1", "UC2"}


def test_review_requested_at_and_timeout_query(session: Session) -> None:
    from clipper.contracts import Candidate, ScoredClip, SubScores

    repo.upsert_source(session, "UC1")
    repo.upsert_source_video(session, SourceVideo(video_id="v", source_id="UC1", ingested_at=NOW))
    repo.insert_clip(
        session,
        ScoredClip(
            clip_id="c1",
            source_video_id="v",
            candidate=Candidate(start_ms=0, end_ms=20_000, text="x"),
            score=80,
            sub_scores=SubScores(),
            state=ClipState.SCORED,
        ),
    )
    repo.transition_clip(session, "c1", ClipState.IN_REVIEW)
    repo.set_review_requested_at(session, "c1", NOW)
    session.commit()

    assert (
        repo.clips_due_for_review_timeout(session, timeout_s=3600, now=NOW + timedelta(minutes=30))
        == []
    )
    due = repo.clips_due_for_review_timeout(session, timeout_s=3600, now=NOW + timedelta(hours=2))
    assert [c.clip_id for c in due] == ["c1"]


def test_record_review_with_note(session: Session) -> None:
    from clipper.contracts import Candidate, ScoredClip, SubScores
    from clipper.db.models import ReviewDecision

    repo.upsert_source(session, "UC1")
    repo.upsert_source_video(session, SourceVideo(video_id="v", source_id="UC1", ingested_at=NOW))
    repo.insert_clip(
        session,
        ScoredClip(
            clip_id="c1",
            source_video_id="v",
            candidate=Candidate(start_ms=0, end_ms=20_000, text="x"),
            score=80,
            sub_scores=SubScores(),
        ),
    )
    session.commit()
    review = repo.record_review(
        session,
        "c1",
        ReviewDecision.EDIT_TITLE,
        machine_score=80,
        reviewer="gio",
        note="Nuovo titolo",
    )
    session.commit()
    assert review.note == "Nuovo titolo"

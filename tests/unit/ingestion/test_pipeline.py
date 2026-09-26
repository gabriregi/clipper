from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
import respx
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from clipper.contracts import ClipState
from clipper.db.models import Base, SourceVideoRow
from clipper.db.repository import get_source_video, upsert_source
from clipper.ingestion.filters import IngestionFilters
from clipper.ingestion.pipeline import ENRICHMENT_STAGE, ingest_entries, run_enrichment_job
from clipper.ingestion.websub import AtomEntry
from clipper.ingestion.youtube import YouTubeDataClient
from clipper.queue.backoff import BackoffPolicy, Jitter
from clipper.queue.broker import JobQueue
from tests.unit.queue.fake_redis import FakeRedis

NOW = datetime(2026, 9, 26, 12, 0, tzinfo=UTC)
POLICY = BackoffPolicy(max_attempts=3, base_delay_s=1.0, max_delay_s=60.0, jitter=Jitter.NONE)
VIDEOS_URL = "https://www.googleapis.com/youtube/v3/videos"


@pytest.fixture
def session() -> Iterator[Session]:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with sessionmaker(engine)() as s:
        upsert_source(s, "UC1")
        yield s


@pytest.fixture
def queue() -> JobQueue:
    return JobQueue(FakeRedis(), POLICY)


def entry(video_id: str = "vid1", channel_id: str = "UC1") -> AtomEntry:
    return AtomEntry(video_id, channel_id, f"Title {video_id}", NOW, NOW)


# --- ingest_entries ------------------------------------------------------------------


def test_new_video_is_upserted_and_enqueued(session: Session, queue: JobQueue) -> None:
    new_count = ingest_entries(session, queue, [entry()], now=NOW)
    session.commit()
    assert new_count == 1
    stored = get_source_video(session, "vid1")
    assert stored is not None
    assert stored.state is ClipState.DISCOVERED
    assert queue.pending_count(ENRICHMENT_STAGE) == 1


def test_same_notification_received_three_times_creates_one_video(
    session: Session, queue: JobQueue
) -> None:
    for _ in range(3):
        ingest_entries(session, queue, [entry()], now=NOW)
        session.commit()
    assert queue.pending_count(ENRICHMENT_STAGE) == 1  # non tre
    assert session.query(SourceVideoRow).count() == 1


def test_multiple_distinct_entries_all_enqueued(session: Session, queue: JobQueue) -> None:
    new_count = ingest_entries(session, queue, [entry("a"), entry("b"), entry("a")], now=NOW)
    session.commit()
    assert new_count == 2
    assert queue.pending_count(ENRICHMENT_STAGE) == 2


# --- run_enrichment_job ----------------------------------------------------------------


def youtube_client() -> YouTubeDataClient:
    return YouTubeDataClient("key", "https://www.googleapis.com/youtube/v3")


def mock_video(video_id: str, duration: str, *, live: bool = False) -> None:
    respx.get(VIDEOS_URL).respond(
        200,
        json={
            "items": [
                {
                    "id": video_id,
                    "snippet": {"title": "T", "liveBroadcastContent": "live" if live else "none"},
                    "contentDetails": {"duration": duration},
                }
            ]
        },
    )


@respx.mock
def test_enrichment_accepts_a_long_video(session: Session, queue: JobQueue) -> None:
    ingest_entries(session, queue, [entry()], now=NOW)
    session.commit()
    mock_video("vid1", "PT10M")
    state = run_enrichment_job(session, "vid1", youtube_client(), IngestionFilters(180))
    session.commit()
    assert state is ClipState.DISCOVERED
    stored = get_source_video(session, "vid1")
    assert stored is not None
    assert stored.state is ClipState.DISCOVERED
    assert stored.duration_s == 600.0


@respx.mock
def test_enrichment_rejects_a_short(session: Session, queue: JobQueue) -> None:
    ingest_entries(session, queue, [entry()], now=NOW)
    session.commit()
    mock_video("vid1", "PT45S")
    state = run_enrichment_job(session, "vid1", youtube_client(), IngestionFilters(180))
    session.commit()
    assert state is ClipState.REJECTED
    assert get_source_video(session, "vid1").state is ClipState.REJECTED  # type: ignore[union-attr]


@respx.mock
def test_enrichment_rejects_a_live(session: Session, queue: JobQueue) -> None:
    ingest_entries(session, queue, [entry()], now=NOW)
    session.commit()
    mock_video("vid1", "PT0S", live=True)
    state = run_enrichment_job(session, "vid1", youtube_client(), IngestionFilters(180))
    assert state is ClipState.REJECTED


@respx.mock
def test_enrichment_missing_video_raises(session: Session, queue: JobQueue) -> None:
    ingest_entries(session, queue, [entry()], now=NOW)
    session.commit()
    respx.get(VIDEOS_URL).respond(200, json={"items": []})
    with pytest.raises(LookupError, match="vid1"):
        run_enrichment_job(session, "vid1", youtube_client(), IngestionFilters(180))

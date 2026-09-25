from __future__ import annotations

from collections.abc import Iterable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from clipper.contracts import (
    Candidate,
    ClipState,
    Platform,
    PublishMode,
    PublishRequest,
    PublishResult,
    PublishStatus,
    ScoredClip,
    SourceVideo,
    SubScores,
)
from clipper.db import repository as repo
from clipper.db.models import Base
from clipper.storage.retention import (
    RetentionFacts,
    RetentionPolicy,
    collect_facts,
    run_retention,
    select_expired,
)
from clipper.storage.s3 import StoredObject

ROOT = Path(__file__).resolve().parents[3]
NOW = datetime(2026, 9, 26, 12, 0, tzinfo=UTC)
POLICY = RetentionPolicy(
    render_days_after_publish=14,
    raw_release_states=frozenset({ClipState.REJECTED, ClipState.PUBLISHED, ClipState.MEASURED}),
)


def obj(key: str) -> StoredObject:
    return StoredObject(key=key, size=1, last_modified=NOW - timedelta(days=100))


def test_policy_loaded_from_repo_config() -> None:
    assert RetentionPolicy.from_config(ROOT / "config") == POLICY


def test_raw_deleted_only_for_released_videos() -> None:
    facts = RetentionFacts(raw_releasable_videos=frozenset({"done"}))
    objects = [obj("raw/done/v1/src.mp4"), obj("raw/busy/v1/src.mp4")]
    assert select_expired(objects, facts, POLICY, NOW) == ["raw/done/v1/src.mp4"]


@pytest.mark.parametrize(("age_days", "expired"), [(13, False), (14, True), (30, True)])
def test_render_deleted_after_n_days_from_publish(age_days: int, expired: bool) -> None:
    facts = RetentionFacts(clip_first_published_at={"c1": NOW - timedelta(days=age_days)})
    result = select_expired([obj("render/vid/v1/c1.mp4")], facts, POLICY, NOW)
    assert result == (["render/vid/v1/c1.mp4"] if expired else [])


def test_unpublished_render_is_kept() -> None:
    assert select_expired([obj("render/vid/v1/c2.mp4")], RetentionFacts(), POLICY, NOW) == []


def test_training_data_is_never_deleted() -> None:
    facts = RetentionFacts(
        raw_releasable_videos=frozenset({"vid"}),
        clip_first_published_at={"c1": NOW - timedelta(days=365)},
    )
    keep = [
        "transcript/vid/v1/transcript.json",
        "metadata/vid/v1/c1.json",
        "captions/vid/v1/c1.ass",
        "candidates/vid/v1/candidates.json",
        "unknown-layout.txt",
    ]
    assert select_expired([obj(k) for k in keep], facts, POLICY, NOW) == []


# --- collect_facts sul DB --------------------------------------------------------


@pytest.fixture
def session() -> Iterator[Session]:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with sessionmaker(engine)() as s:
        repo.upsert_source(s, "UC1")
        yield s


def add_video(session: Session, video_id: str, state: ClipState = ClipState.CLIPPED) -> None:
    repo.upsert_source_video(
        session, SourceVideo(video_id=video_id, source_id="UC1", ingested_at=NOW, state=state)
    )


def add_clip(session: Session, clip_id: str, video_id: str, state: ClipState) -> None:
    repo.insert_clip(
        session,
        ScoredClip(
            clip_id=clip_id,
            source_video_id=video_id,
            candidate=Candidate(start_ms=0, end_ms=20_000, text="x"),
            score=90,
            sub_scores=SubScores(),
            state=state,
        ),
    )


def publish(session: Session, clip_id: str, video_id: str, when: datetime) -> None:
    req = PublishRequest(
        clip_id=clip_id,
        source_video_id=video_id,
        platform=Platform.YOUTUBE,
        account_id="acc",
        publish_mode=PublishMode.API,
        video_key=f"render/{video_id}/v1/{clip_id}.mp4",
        title="t",
    )
    repo.reserve_post(session, req)
    repo.record_publish_result(
        session,
        PublishResult(
            clip_id=clip_id,
            platform=Platform.YOUTUBE,
            account_id="acc",
            idempotency_key=req.idempotency_key,
            status=PublishStatus.PUBLISHED,
            platform_post_id="p",
            published_at=when,
        ),
    )


def test_collect_facts(session: Session) -> None:
    add_video(session, "done")
    add_clip(session, "d1", "done", ClipState.PUBLISHED)
    add_clip(session, "d2", "done", ClipState.REJECTED)
    add_video(session, "busy")
    add_clip(session, "b1", "busy", ClipState.PUBLISHED)
    add_clip(session, "b2", "busy", ClipState.SCHEDULED)
    add_video(session, "filtered", ClipState.REJECTED)  # scartato in ingestion, senza clip
    add_video(session, "fresh", ClipState.ACQUIRED)  # ancora in lavorazione, senza clip
    publish(session, "d1", "done", NOW - timedelta(days=20))
    session.commit()

    facts = collect_facts(session, POLICY)
    assert facts.raw_releasable_videos == {"done", "filtered"}
    assert facts.clip_first_published_at == {"d1": NOW - timedelta(days=20)}


# --- run_retention ----------------------------------------------------------------


class FakeTarget:
    def __init__(self, keys: list[str]) -> None:
        self.keys = keys
        self.deleted: list[str] = []

    def list_objects(self, prefix: str = "") -> Iterable[StoredObject]:
        return [obj(k) for k in self.keys if k.startswith(prefix)]

    def delete(self, keys: Iterable[str]) -> int:
        self.deleted.extend(keys)
        return len(self.deleted)


FACTS = RetentionFacts(
    raw_releasable_videos=frozenset({"done"}),
    clip_first_published_at={"c1": NOW - timedelta(days=15)},
)
KEYS = ["raw/done/v1/s.mp4", "raw/busy/v1/s.mp4", "render/done/v1/c1.mp4", "transcript/done/v1/t"]


def test_run_retention_dry_run_deletes_nothing() -> None:
    target = FakeTarget(KEYS)
    expired = run_retention(target, FACTS, POLICY, NOW)
    assert expired == ["raw/done/v1/s.mp4", "render/done/v1/c1.mp4"]
    assert target.deleted == []


def test_run_retention_deletes_only_expired() -> None:
    target = FakeTarget(KEYS)
    run_retention(target, FACTS, POLICY, NOW, dry_run=False)
    assert target.deleted == ["raw/done/v1/s.mp4", "render/done/v1/c1.mp4"]

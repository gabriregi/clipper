"""Repository su SQLite in memoria: stessa logica, nessun servizio richiesto."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from clipper.contracts import (
    Candidate,
    CheckResult,
    ClipState,
    IllegalTransitionError,
    MetricSnapshot,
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
from clipper.db.models import Base, ClipRow, JobStatus, ReviewDecision, SourceVideoRow

NOW = datetime(2026, 9, 26, 12, 0, tzinfo=UTC)


@pytest.fixture
def session() -> Iterator[Session]:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    factory = sessionmaker(engine, expire_on_commit=True)
    with factory() as s:
        yield s


def video(video_id: str = "vid1", **kw: object) -> SourceVideo:
    data: dict[str, object] = {"video_id": video_id, "source_id": "UC1", "ingested_at": NOW}
    return SourceVideo.model_validate(data | kw)


def clip(clip_id: str = "c1", state: ClipState = ClipState.SCORED) -> ScoredClip:
    return ScoredClip(
        clip_id=clip_id,
        source_video_id="vid1",
        candidate=Candidate(start_ms=0, end_ms=30_000, text="ciao"),
        score=80,
        sub_scores=SubScores(hook_score=70),
        check_results=(CheckResult(name="duration", passed=True, value=30.0),),
        state=state,
    )


@pytest.fixture
def seeded(session: Session) -> Session:
    repo.upsert_source(session, "UC1", name="MrBeast", rights_confirmed=False)
    repo.upsert_source_video(session, video())
    repo.insert_clip(session, clip())
    session.commit()
    return session


def test_upsert_source_updates_in_place(session: Session) -> None:
    repo.upsert_source(session, "UC1", priority=1)
    repo.upsert_source(session, "UC1", priority=5, rules={"min_duration_s": 20})
    session.commit()
    src = repo.upsert_source(session, "UC1", priority=5, rules={"min_duration_s": 20})
    assert src.priority == 5
    assert src.rules == {"min_duration_s": 20}
    assert src.rights_confirmed is False


def test_upsert_source_video_idempotent(session: Session) -> None:
    repo.upsert_source(session, "UC1")
    results = [repo.upsert_source_video(session, video(title=f"t{i}")) for i in range(3)]
    session.commit()
    assert results == [True, False, False]
    assert session.query(SourceVideoRow).count() == 1
    stored = repo.get_source_video(session, "vid1")
    assert stored is not None
    assert stored.title == "t0"  # le notifiche ripetute non sovrascrivono
    assert stored.ingested_at == NOW
    assert stored.state is ClipState.DISCOVERED


def test_get_missing_video(session: Session) -> None:
    assert repo.get_source_video(session, "nope") is None


def test_source_video_transitions(seeded: Session) -> None:
    repo.transition_source_video(seeded, "vid1", ClipState.ACQUIRED)
    seeded.commit()
    with pytest.raises(IllegalTransitionError):
        repo.transition_source_video(seeded, "vid1", ClipState.PUBLISHED)
    with pytest.raises(repo.NotFoundError):
        repo.transition_source_video(seeded, "nope", ClipState.ACQUIRED)


def test_insert_clip_idempotent_and_json_roundtrip(seeded: Session) -> None:
    assert repo.insert_clip(seeded, clip()) is False
    row = seeded.get(ClipRow, "c1")
    assert row is not None
    assert row.sub_scores["hook_score"] == 70
    assert row.check_results[0]["name"] == "duration"


def test_clip_transitions_through_repository(seeded: Session) -> None:
    repo.transition_clip(seeded, "c1", ClipState.IN_REVIEW)
    repo.transition_clip(seeded, "c1", ClipState.APPROVED)
    seeded.commit()
    assert [c.clip_id for c in repo.clips_in_state(seeded, ClipState.APPROVED)] == ["c1"]
    with pytest.raises(IllegalTransitionError):
        repo.transition_clip(seeded, "c1", ClipState.MEASURED)


def test_direct_state_write_is_validated_even_after_expiry(seeded: Session) -> None:
    """Anche scrivendo l'attributo a mano la transizione deve essere legale."""
    row = seeded.get(ClipRow, "c1")
    assert row is not None
    seeded.commit()  # expire_on_commit=True: lo stato va ricaricato dal DB
    with pytest.raises(IllegalTransitionError):
        row.state = ClipState.PUBLISHED
    row.state = ClipState.APPROVED
    seeded.commit()
    assert repo.clips_in_state(seeded, ClipState.APPROVED)[0].clip_id == "c1"


def test_initial_state_is_free_for_new_rows(seeded: Session) -> None:
    seeded.add(ClipRow(clip_id="c9", source_video_id="vid1", start_ms=0, end_ms=1, state="CLIPPED"))
    seeded.commit()
    with pytest.raises(ValueError, match="BOGUS"):
        ClipRow(clip_id="c10", source_video_id="vid1", start_ms=0, end_ms=1, state="BOGUS")


def test_record_review(seeded: Session) -> None:
    review = repo.record_review(
        seeded, "c1", ReviewDecision.APPROVE, machine_score=80, reviewer="gio"
    )
    assert review.id is not None
    assert review.decision == "approve"


def publish_request(**kw: object) -> PublishRequest:
    data: dict[str, object] = {
        "clip_id": "c1",
        "source_video_id": "vid1",
        "platform": Platform.YOUTUBE,
        "account_id": "acc1",
        "publish_mode": PublishMode.API,
        "video_key": "render/vid1/v1/c1.mp4",
        "title": "t",
    }
    return PublishRequest.model_validate(data | kw)


def test_reserve_post_only_once_per_clip_platform_account(seeded: Session) -> None:
    post, created = repo.reserve_post(seeded, publish_request())
    again, created_again = repo.reserve_post(seeded, publish_request(variant_id="B"))
    other, created_other = repo.reserve_post(seeded, publish_request(platform=Platform.TIKTOK))
    assert (created, created_again, created_other) == (True, False, True)
    assert again.id == post.id
    assert other.id != post.id


def test_record_publish_result(seeded: Session) -> None:
    req = publish_request()
    repo.reserve_post(seeded, req)
    post = repo.record_publish_result(
        seeded,
        PublishResult(
            clip_id="c1",
            platform=Platform.YOUTUBE,
            account_id="acc1",
            idempotency_key=req.idempotency_key,
            status=PublishStatus.PUBLISHED,
            platform_post_id="yt123",
            published_at=NOW,
        ),
    )
    assert (post.status, post.platform_post_id) == ("published", "yt123")
    with pytest.raises(repo.NotFoundError):
        repo.record_publish_result(
            seeded,
            PublishResult(
                clip_id="c1",
                platform=Platform.YOUTUBE,
                account_id="acc1",
                idempotency_key="publish:missing",
                status=PublishStatus.DRY_RUN,
            ),
        )


def test_metric_snapshot_dedup(seeded: Session) -> None:
    post, _ = repo.reserve_post(seeded, publish_request())
    snap = MetricSnapshot(post_id=str(post.id), platform=Platform.YOUTUBE, ts=NOW, views=10)
    assert repo.insert_metric_snapshot(seeded, post.id, snap) is True
    assert repo.insert_metric_snapshot(seeded, post.id, snap) is False


def test_jobs(session: Session) -> None:
    assert repo.register_job(session, "processing:abc", "processing") is True
    assert repo.register_job(session, "processing:abc", "processing") is False
    job = repo.update_job(
        session, "processing:abc", JobStatus.FAILED, error="HTTP 429", count_attempt=True
    )
    assert (job.status, job.attempts, job.last_error) == ("failed", 1, "HTTP 429")
    with pytest.raises(repo.NotFoundError):
        repo.update_job(session, "nope", JobStatus.RUNNING)

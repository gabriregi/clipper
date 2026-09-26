from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from clipper.db.models import Base, Job, JobStatus
from clipper.queue.backoff import BackoffPolicy, Jitter
from clipper.queue.broker import JobOutcome, JobQueue, QueuedJob
from tests.unit.queue.fake_redis import FakeRedis

NOW = datetime(2026, 9, 26, 12, 0, tzinfo=UTC)
POLICY = BackoffPolicy(max_attempts=3, base_delay_s=1.0, max_delay_s=60.0, jitter=Jitter.NONE)


@pytest.fixture
def session() -> Iterator[Session]:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with sessionmaker(engine)() as s:
        yield s


@pytest.fixture
def queue() -> JobQueue:
    return JobQueue(FakeRedis(), POLICY)


def job(key: str = "processing:abc", stage: str = "processing") -> QueuedJob:
    return QueuedJob(idempotency_key=key, stage=stage, payload={"video_id": "vid1"})


def db_status(session: Session, key: str) -> str:
    row = session.get(Job, key)
    assert row is not None
    return row.status


def test_enqueue_is_idempotent(queue: JobQueue, session: Session) -> None:
    first = queue.enqueue(session, job())
    session.commit()
    second = queue.enqueue(session, job())  # stessa idempotency_key
    session.commit()

    assert (first, second) == (True, False)
    assert queue.pending_count("processing") == 1  # non due


def test_claim_returns_fifo_and_then_none(queue: JobQueue, session: Session) -> None:
    queue.enqueue(session, job("processing:a"))
    queue.enqueue(session, job("processing:b"))
    session.commit()

    assert queue.claim("processing") == job("processing:a")
    assert queue.claim("processing") == job("processing:b")
    assert queue.claim("processing") is None


def test_claim_on_empty_stage_is_none(queue: JobQueue) -> None:
    assert queue.claim("nope") is None


def test_mark_running_updates_db(queue: JobQueue, session: Session) -> None:
    queue.enqueue(session, job())
    session.commit()
    claimed = queue.claim("processing")  # come farebbe un worker prima di eseguirlo
    assert claimed is not None
    queue.mark_running(session, claimed)
    session.commit()
    assert db_status(session, "processing:abc") == JobStatus.RUNNING.value


def test_success_updates_db_and_counts_attempt(queue: JobQueue, session: Session) -> None:
    queue.enqueue(session, job())
    session.commit()
    claimed = queue.claim("processing")
    assert claimed is not None
    queue.report_success(session, claimed)
    session.commit()
    row = session.get(Job, "processing:abc")
    assert row is not None
    assert (row.status, row.attempts) == (JobStatus.SUCCEEDED.value, 1)


def test_failure_schedules_a_retry_with_increasing_delay(queue: JobQueue, session: Session) -> None:
    queue.enqueue(session, job())
    session.commit()
    claimed = queue.claim("processing")  # svuota la coda pendente, come un worker
    assert claimed is not None

    outcome = queue.report_failure(session, claimed, "HTTP 429", NOW)
    assert outcome is JobOutcome.RETRY_SCHEDULED
    assert db_status(session, "processing:abc") == JobStatus.FAILED.value
    assert queue.retry_count("processing") == 1
    assert queue.claim("processing") is None  # non ancora pronto

    promoted = queue.promote_due_retries("processing", NOW + timedelta(seconds=0.5))
    assert promoted == 0  # il primo retry è a +1s (base_delay_s), non ancora scaduto

    promoted = queue.promote_due_retries("processing", NOW + timedelta(seconds=1))
    assert promoted == 1
    retried = queue.claim("processing")
    assert retried is not None
    assert retried.attempts == 1


def test_repeated_failures_move_to_dlq_after_max_attempts(
    queue: JobQueue, session: Session
) -> None:
    queue.enqueue(session, job())
    session.commit()

    current = queue.claim("processing")  # svuota la coda pendente, come un worker
    assert current is not None
    now = NOW
    outcomes = []
    for _ in range(POLICY.max_attempts):
        outcomes.append(queue.report_failure(session, current, "500", now))
        session.commit()
        queue.promote_due_retries("processing", now + timedelta(hours=1))
        current = queue.claim("processing") or current
        now += timedelta(hours=1)

    assert outcomes == [
        JobOutcome.RETRY_SCHEDULED,
        JobOutcome.RETRY_SCHEDULED,
        JobOutcome.DEAD_LETTERED,
    ]
    assert db_status(session, "processing:abc") == JobStatus.DEAD.value
    assert queue.retry_count("processing") == 0
    assert queue.dlq_count("processing") == 1
    dead = queue.dead_letters("processing")
    assert dead[0].idempotency_key == "processing:abc"
    assert dead[0].attempts == POLICY.max_attempts


def test_report_failure_on_unknown_job_raises(queue: JobQueue, session: Session) -> None:
    from clipper.db.repository import NotFoundError

    with pytest.raises(NotFoundError):
        queue.report_failure(session, job("processing:ghost"), "boom", NOW)


def test_stages_do_not_interfere(queue: JobQueue, session: Session) -> None:
    queue.enqueue(session, job("processing:a", "processing"))
    queue.enqueue(session, job("publish:a", "publish"))
    session.commit()
    assert queue.pending_count("processing") == 1
    assert queue.pending_count("publish") == 1
    assert queue.claim("processing") is not None
    assert queue.pending_count("publish") == 1  # non svuotata dal claim sull'altro stadio


def test_payload_is_preserved_through_enqueue_claim_and_retry(
    queue: JobQueue, session: Session
) -> None:
    original = QueuedJob("processing:x", "processing", {"video_id": "v1", "version": "v2"})
    queue.enqueue(session, original)
    session.commit()
    claimed = queue.claim("processing")
    assert claimed == original

    queue.report_failure(session, claimed, "timeout", NOW)
    session.commit()
    queue.promote_due_retries("processing", NOW + timedelta(seconds=POLICY.base_delay_s))
    retried = queue.claim("processing")
    assert retried is not None
    assert retried.payload == original.payload


def test_all_jobs_registered_exactly_once_in_db(queue: JobQueue, session: Session) -> None:
    for _ in range(3):
        queue.enqueue(session, job())
    session.commit()
    assert session.scalar(select(Job).where(Job.idempotency_key == "processing:abc")) is not None
    assert session.query(Job).count() == 1

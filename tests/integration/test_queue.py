"""Coda, kill switch, token bucket e semaforo contro un Redis vero (`docker compose up -d`).

I nomi di stage/bucket/semaforo sono generati con un uuid per test, così i test possono
girare in parallelo o essere ripetuti senza ripulire Redis a mano.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest
from redis import Redis

from clipper.queue.backoff import BackoffPolicy, Jitter
from clipper.queue.broker import JobOutcome, JobQueue, QueuedJob
from clipper.queue.client import make_redis_client
from clipper.queue.kill_switch import KillSwitch
from clipper.queue.limits import (
    ConcurrencyLimitReachedError,
    RateLimitConfig,
    Semaphore,
    TokenBucket,
)
from clipper.settings import Settings

pytestmark = pytest.mark.integration

NOW = datetime(2026, 9, 26, 12, 0, tzinfo=UTC)


@pytest.fixture
def redis() -> Iterator[Redis]:
    client = make_redis_client(Settings())
    client.ping()
    yield client
    client.close()


def unique(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


# --- JobQueue contro Redis vero (le stesse operazioni di FakeRedis, ma sul serio) ---------


def test_broker_roundtrip_on_real_redis(redis: Redis) -> None:
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from clipper.db.models import Base

    stage = unique("processing")
    policy = BackoffPolicy(max_attempts=2, base_delay_s=1.0, max_delay_s=10.0, jitter=Jitter.NONE)
    queue = JobQueue(redis, policy)
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with sessionmaker(engine)() as session:
        job = QueuedJob(f"{stage}:v1", stage, {"video_id": "vid1"})
        assert queue.enqueue(session, job) is True
        assert queue.enqueue(session, job) is False  # idempotente anche su Redis vero
        session.commit()

        claimed = queue.claim(stage)
        assert claimed == job

        outcome = queue.report_failure(session, claimed, "429 Too Many Requests", NOW)
        session.commit()
        assert outcome is JobOutcome.RETRY_SCHEDULED
        assert queue.claim(stage) is None  # non ancora scaduto

        queue.promote_due_retries(stage, NOW + timedelta(seconds=policy.base_delay_s))
        retried = queue.claim(stage)
        assert retried is not None
        assert retried.attempts == 1

        outcome = queue.report_failure(session, retried, "429 Too Many Requests", NOW)
        session.commit()
        assert outcome is JobOutcome.DEAD_LETTERED
        assert [j.idempotency_key for j in queue.dead_letters(stage)] == [job.idempotency_key]


# --- KillSwitch --------------------------------------------------------------------------


def test_kill_switch_on_real_redis(redis: Redis) -> None:
    switch = KillSwitch(redis, default_active=True)
    key_backup = switch.redis.get("clipper:kill_switch")
    try:
        assert switch.is_active() in (True, False)  # non solleva su valori reali già presenti
        switch.deactivate()
        assert switch.is_active() is False
        switch.activate()
        assert switch.is_active() is True
    finally:
        if key_backup is None:
            switch.reset_to_default()
        else:
            redis.set("clipper:kill_switch", key_backup)


# --- TokenBucket -------------------------------------------------------------------------


def test_token_bucket_allows_up_to_capacity_then_blocks(redis: Redis) -> None:
    bucket = TokenBucket(redis, unique("tb"), RateLimitConfig(capacity=3, refill_per_day=3))
    results = [bucket.try_acquire(now=1000.0) for _ in range(4)]
    assert results == [True, True, True, False]


def test_token_bucket_refills_over_time(redis: Redis) -> None:
    config = RateLimitConfig(capacity=1, refill_per_day=86400)  # 1 token/s
    bucket = TokenBucket(redis, unique("tb"), config)
    assert bucket.try_acquire(now=1000.0) is True
    assert bucket.try_acquire(now=1000.5) is False  # non ancora rifornito
    assert bucket.try_acquire(now=1001.1) is True  # >= 1s dopo: un token disponibile


def test_token_bucket_is_shared_across_instances(redis: Redis) -> None:
    name = unique("tb")
    config = RateLimitConfig(capacity=1, refill_per_day=1)
    first = TokenBucket(redis, name, config)
    second = TokenBucket(redis, name, config)
    assert first.try_acquire(now=1000.0) is True
    assert second.try_acquire(now=1000.0) is False  # stesso bucket, token già speso


# --- Semaphore ---------------------------------------------------------------------------


def test_semaphore_blocks_after_capacity(redis: Redis) -> None:
    sem = Semaphore(redis, unique("sem"), capacity=2)
    a = sem.try_acquire("a", now=1000.0)
    b = sem.try_acquire("b", now=1000.0)
    c = sem.try_acquire("c", now=1000.0)
    assert (a, b, c) == ("a", "b", None)
    assert sem.current_count(now=1000.0) == 2


def test_semaphore_release_frees_a_slot(redis: Redis) -> None:
    sem = Semaphore(redis, unique("sem"), capacity=1)
    holder = sem.try_acquire("a", now=1000.0)
    assert holder is not None
    assert sem.try_acquire("b", now=1000.0) is None
    sem.release(holder)
    assert sem.try_acquire("b", now=1000.0) == "b"


def test_semaphore_expired_holder_is_reclaimed(redis: Redis) -> None:
    sem = Semaphore(redis, unique("sem"), capacity=1, ttl_s=10)
    sem.try_acquire("dead-worker", now=1000.0)
    assert sem.try_acquire("new-worker", now=1005.0) is None  # ttl non ancora scaduto
    assert sem.try_acquire("new-worker", now=1011.0) == "new-worker"  # oltre il ttl


def test_semaphore_context_manager_releases_on_exit(redis: Redis) -> None:
    sem = Semaphore(redis, unique("sem"), capacity=1)
    with sem.acquire("a") as holder:
        assert holder == "a"
        assert sem.try_acquire("b") is None
    assert sem.try_acquire("b") == "b"


def test_semaphore_context_manager_raises_when_full(redis: Redis) -> None:
    sem = Semaphore(redis, unique("sem"), capacity=1)
    sem.try_acquire("a", now=1000.0)
    with pytest.raises(ConcurrencyLimitReachedError), sem.acquire("b", now=1000.0):
        pass  # pragma: no cover

"""Coda su Redis: enqueue idempotente, retry con backoff+jitter e dead-letter queue.

La deduplica usa la tabella `jobs` (WP-02, `idempotency_key` come chiave primaria): un job
è "nuovo" solo se `register_job` lo inserisce per la prima volta nel DB. Redis porta solo il
payload da eseguire (liste per la coda pendente e la DLQ, uno zset per i retry ritardati);
lo stato autorevole resta nel DB, che `clipper.db.repository` aggiorna in parallelo.

Promuovere i retry scaduti (`promote_due_retries`) non è atomico tra processi concorrenti:
due worker potrebbero rimettere in coda lo stesso job due volte. Non è un problema perché,
come ogni stadio della pipeline (AGENTS.md), l'esecuzione di un job dev'essere idempotente
di suo; vedi ADR 0009.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any, Protocol

import structlog
from sqlalchemy.orm import Session

from clipper.db.models import JobStatus
from clipper.db.repository import register_job, update_job
from clipper.queue._util import to_str
from clipper.queue.backoff import BackoffPolicy, compute_delay

log = structlog.get_logger(__name__)


class RedisLike(Protocol):
    """Il sottoinsieme di redis-py che la coda usa (implementato anche da FakeRedis nei test)."""

    def lpush(self, key: str, value: str) -> int: ...
    def rpop(self, key: str) -> str | None: ...
    def llen(self, key: str) -> int: ...
    def lrange(self, key: str, start: int, end: int) -> list[str]: ...
    def zadd(self, key: str, mapping: dict[str, float]) -> int: ...
    def zrangebyscore(self, key: str, min: Any, max: Any) -> list[str]: ...
    def zremrangebyscore(self, key: str, min: Any, max: Any) -> int: ...
    def zcard(self, key: str) -> int: ...
    def pipeline(self) -> Any: ...


def _pending_key(stage: str) -> str:
    return f"clipper:queue:{stage}:pending"


def _retry_key(stage: str) -> str:
    return f"clipper:queue:{stage}:retry"


def _dlq_key(stage: str) -> str:
    return f"clipper:queue:{stage}:dlq"


@dataclass(frozen=True, slots=True)
class QueuedJob:
    idempotency_key: str
    stage: str
    payload: dict[str, Any]
    attempts: int = 0

    def to_json(self) -> str:
        return json.dumps(
            {
                "idempotency_key": self.idempotency_key,
                "stage": self.stage,
                "payload": self.payload,
                "attempts": self.attempts,
            },
            sort_keys=True,
        )

    @classmethod
    def from_json(cls, raw: str) -> QueuedJob:
        data = json.loads(raw)
        return cls(**data)


class JobOutcome(StrEnum):
    RETRY_SCHEDULED = "retry_scheduled"
    DEAD_LETTERED = "dead_lettered"


class JobQueue:
    def __init__(self, redis: RedisLike, policy: BackoffPolicy) -> None:
        self.redis = redis
        self.policy = policy

    def enqueue(self, session: Session, job: QueuedJob) -> bool:
        """Registra il job nel DB e lo accoda solo se non esisteva già.

        Restituisce True solo se il job è nuovo: accodare due volte la stessa
        `idempotency_key` lo esegue una volta sola.
        """
        created = register_job(session, job.idempotency_key, job.stage)
        if created:
            self.redis.lpush(_pending_key(job.stage), job.to_json())
        return created

    def promote_due_retries(self, stage: str, now: datetime) -> int:
        """Sposta nella coda pendente i job il cui ritardo di retry è scaduto."""
        key = _retry_key(stage)
        due = self.redis.zrangebyscore(key, "-inf", now.timestamp())
        if not due:
            return 0
        pipe = self.redis.pipeline()
        for raw in due:
            pipe.lpush(_pending_key(stage), raw)
        pipe.zremrangebyscore(key, "-inf", now.timestamp())
        pipe.execute()
        return len(due)

    def claim(self, stage: str) -> QueuedJob | None:
        raw = self.redis.rpop(_pending_key(stage))
        return QueuedJob.from_json(to_str(raw)) if raw else None

    def mark_running(self, session: Session, job: QueuedJob) -> None:
        update_job(session, job.idempotency_key, JobStatus.RUNNING)

    def report_success(self, session: Session, job: QueuedJob) -> None:
        update_job(session, job.idempotency_key, JobStatus.SUCCEEDED, count_attempt=True)

    def report_failure(
        self, session: Session, job: QueuedJob, error: str, now: datetime
    ) -> JobOutcome:
        """Ritenta con backoff crescente finché non si superano i tentativi massimi.

        Oltre `policy.max_attempts` il job va nella dead-letter queue (lista Redis, per
        ispezione manuale) e nel DB come `DEAD`; l'evento è loggato come alert (PLAN §8).
        """
        attempts = job.attempts + 1
        dead = attempts >= self.policy.max_attempts
        update_job(
            session,
            job.idempotency_key,
            JobStatus.DEAD if dead else JobStatus.FAILED,
            error=error,
            count_attempt=True,
        )
        retried = QueuedJob(job.idempotency_key, job.stage, job.payload, attempts)
        if dead:
            self.redis.lpush(_dlq_key(job.stage), retried.to_json())
            log.error(
                "job_dead_lettered",
                idempotency_key=job.idempotency_key,
                stage=job.stage,
                attempts=attempts,
                error=error,
            )
            return JobOutcome.DEAD_LETTERED
        delay = compute_delay(attempts, self.policy)
        self.redis.zadd(_retry_key(job.stage), {retried.to_json(): now.timestamp() + delay})
        log.warning(
            "job_retry_scheduled",
            idempotency_key=job.idempotency_key,
            stage=job.stage,
            attempts=attempts,
            delay_s=round(delay, 2),
            error=error,
        )
        return JobOutcome.RETRY_SCHEDULED

    def dead_letters(self, stage: str) -> list[QueuedJob]:
        return [
            QueuedJob.from_json(to_str(raw)) for raw in self.redis.lrange(_dlq_key(stage), 0, -1)
        ]

    def pending_count(self, stage: str) -> int:
        return self.redis.llen(_pending_key(stage))

    def retry_count(self, stage: str) -> int:
        return self.redis.zcard(_retry_key(stage))

    def dlq_count(self, stage: str) -> int:
        return self.redis.llen(_dlq_key(stage))

"""Accesso ai dati per gli stadi. Funzioni su `Session`: il commit lo decide il chiamante.

Gli insert idempotenti usano `ON CONFLICT DO NOTHING`, disponibile sia su Postgres sia su
SQLite (usato dai test unitari).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import inspect, select
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.orm import Session

from clipper.contracts import (
    ClipState,
    MetricSnapshot,
    PublishRequest,
    PublishResult,
    ScoredClip,
    SourceVideo,
    transition,
)
from clipper.db.models import (
    Base,
    ClipRow,
    Job,
    JobStatus,
    Metric,
    Post,
    Review,
    ReviewDecision,
    Source,
    SourceVideoRow,
)


class NotFoundError(LookupError):
    pass


def ensure_aware(dt: datetime | None) -> datetime | None:
    """SQLite non conserva il fuso: i valori salvati sono sempre UTC."""
    if dt is None or dt.tzinfo is not None:
        return dt
    return dt.replace(tzinfo=UTC)


def _insert_ignore(session: Session, model: type[Base], values: dict[str, Any]) -> bool:
    """INSERT ... ON CONFLICT DO NOTHING. Restituisce True se la riga è stata creata."""
    dialect = session.get_bind().dialect.name
    if dialect == "postgresql":
        stmt: Any = postgresql.insert(model).values(**values).on_conflict_do_nothing()
    elif dialect == "sqlite":
        stmt = sqlite.insert(model).values(**values).on_conflict_do_nothing()
    else:  # pragma: no cover - dialetti non supportati
        raise NotImplementedError(f"dialetto non supportato: {dialect}")
    # RETURNING invece di rowcount: con psycopg rowcount non distingue il conflitto.
    pk = inspect(model).primary_key
    return session.execute(stmt.returning(*pk)).first() is not None


# --- sources -------------------------------------------------------------------


def upsert_source(
    session: Session,
    source_id: str,
    *,
    name: str | None = None,
    priority: int = 0,
    campaign: str | None = None,
    rules: dict[str, Any] | None = None,
    footage_source: str | None = None,
    rights_confirmed: bool = False,
) -> Source:
    """Crea o aggiorna una sorgente (seed da `config/sources.yaml`)."""
    source = session.get(Source, source_id) or Source(source_id=source_id)
    source.name = name
    source.priority = priority
    source.campaign = campaign
    source.rules = rules or {}
    source.footage_source = footage_source
    source.rights_confirmed = rights_confirmed
    session.add(source)
    session.flush()
    return source


# --- source_videos -------------------------------------------------------------


def upsert_source_video(session: Session, video: SourceVideo) -> bool:
    """Registra un video la prima volta che lo si vede; le notifiche ripetute non cambiano nulla.

    Restituisce True solo se il video è nuovo.
    """
    return _insert_ignore(
        session,
        SourceVideoRow,
        {
            "video_id": video.video_id,
            "source_id": video.source_id,
            "title": video.title,
            "duration_s": video.duration_s,
            "is_live": video.is_live,
            "published_at": video.published_at,
            "ingested_at": video.ingested_at,
            "state": video.state.value,
        },
    )


def get_source_video(session: Session, video_id: str) -> SourceVideo | None:
    row = session.get(SourceVideoRow, video_id)
    if row is None:
        return None
    ingested_at = ensure_aware(row.ingested_at)
    assert ingested_at is not None
    return SourceVideo(
        video_id=row.video_id,
        source_id=row.source_id,
        title=row.title,
        duration_s=row.duration_s,
        is_live=row.is_live,
        published_at=ensure_aware(row.published_at),
        ingested_at=ingested_at,
        state=ClipState(row.state),
    )


def transition_source_video(session: Session, video_id: str, target: ClipState) -> ClipState:
    row = session.get(SourceVideoRow, video_id, with_for_update=True)
    if row is None:
        raise NotFoundError(f"source_video {video_id} inesistente")
    row.state = transition(ClipState(row.state), target).value
    session.flush()
    return target


# --- clips ---------------------------------------------------------------------


def insert_clip(session: Session, clip: ScoredClip) -> bool:
    """Registra una clip; se `clip_id` esiste già non la sovrascrive. True se nuova."""
    return _insert_ignore(
        session,
        ClipRow,
        {
            "clip_id": clip.clip_id,
            "source_video_id": clip.source_video_id,
            "start_ms": clip.candidate.start_ms,
            "end_ms": clip.candidate.end_ms,
            "text": clip.candidate.text,
            "score": clip.score,
            "sub_scores": clip.sub_scores.model_dump(mode="json"),
            "check_results": [c.model_dump(mode="json") for c in clip.check_results],
            "state": clip.state.value,
            "storage_path": clip.storage_path,
        },
    )


def transition_clip(session: Session, clip_id: str, target: ClipState) -> ClipState:
    row = session.get(ClipRow, clip_id, with_for_update=True)
    if row is None:
        raise NotFoundError(f"clip {clip_id} inesistente")
    row.state = transition(ClipState(row.state), target).value
    session.flush()
    return target


def clips_in_state(session: Session, state: ClipState) -> list[ClipRow]:
    return list(session.scalars(select(ClipRow).where(ClipRow.state == state.value)))


# --- reviews -------------------------------------------------------------------


def record_review(
    session: Session,
    clip_id: str,
    decision: ReviewDecision,
    *,
    machine_score: float | None,
    reviewer: str | None,
) -> Review:
    review = Review(
        clip_id=clip_id,
        decision=decision.value,
        machine_score=machine_score,
        reviewer=reviewer,
    )
    session.add(review)
    session.flush()
    return review


# --- posts ---------------------------------------------------------------------


def reserve_post(session: Session, req: PublishRequest) -> tuple[Post, bool]:
    """Riserva il post per `(clip, platform, account)` prima di pubblicare.

    Restituisce `(post, created)`: con `created=False` il publish è già stato tentato e
    non va ripetuto.
    """
    created = _insert_ignore(
        session,
        Post,
        {
            "idempotency_key": req.idempotency_key,
            "clip_id": req.clip_id,
            "platform": req.platform.value,
            "account_id": req.account_id,
            "variant_id": req.variant_id,
            "publish_mode": req.publish_mode.value,
            "scheduled_at": req.scheduled_at,
        },
    )
    post = session.scalars(select(Post).where(Post.idempotency_key == req.idempotency_key)).one()
    return post, created


def record_publish_result(session: Session, result: PublishResult) -> Post:
    post = session.scalars(
        select(Post).where(Post.idempotency_key == result.idempotency_key).with_for_update()
    ).one_or_none()
    if post is None:
        raise NotFoundError(f"post {result.idempotency_key} non riservato")
    post.status = result.status.value
    post.platform_post_id = result.platform_post_id
    post.permalink = result.permalink
    post.published_at = result.published_at
    post.error = result.error
    session.flush()
    return post


# --- metrics -------------------------------------------------------------------


def insert_metric_snapshot(session: Session, post_id: int, snap: MetricSnapshot) -> bool:
    """Uno snapshot per `(post, ts)`: ripetere la raccolta non crea duplicati."""
    return _insert_ignore(
        session,
        Metric,
        {
            "post_id": post_id,
            "ts": snap.ts,
            "views": snap.views,
            "avg_watch_time_s": snap.avg_watch_time_s,
            "completion_rate": snap.completion_rate,
            "likes": snap.likes,
            "shares": snap.shares,
            "comments": snap.comments,
        },
    )


# --- jobs ----------------------------------------------------------------------


def register_job(session: Session, idempotency_key: str, stage: str) -> bool:
    """Registra un job in coda. False se la stessa chiave esiste già (job duplicato)."""
    return _insert_ignore(
        session,
        Job,
        {"idempotency_key": idempotency_key, "stage": stage, "status": JobStatus.QUEUED.value},
    )


def update_job(
    session: Session,
    idempotency_key: str,
    status: JobStatus,
    *,
    error: str | None = None,
    count_attempt: bool = False,
) -> Job:
    job = session.get(Job, idempotency_key, with_for_update=True)
    if job is None:
        raise NotFoundError(f"job {idempotency_key} inesistente")
    job.status = status.value
    if count_attempt:
        job.attempts += 1
    if error is not None:
        job.last_error = error
    session.flush()
    return job

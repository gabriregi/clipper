"""Schema Postgres (PLAN §8). Il DB conserva stato e puntatori, gli artifact stanno su storage.

Lo stato di `source_videos` e `clips` si cambia solo con una transizione ammessa da
`ALLOWED_TRANSITIONS`: il validatore di `StatefulMixin` lo impone anche a livello ORM.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    MetaData,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, validates
from sqlalchemy.orm.attributes import instance_state

from clipper.contracts import ClipState, transition

# JSONB su Postgres, JSON generico altrove (SQLite nei test unitari).
JsonType = JSON().with_variant(JSONB(), "postgresql")

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

CLIP_STATE_VALUES = tuple(s.value for s in ClipState)


def _in_values(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(f"'{v}'" for v in values)})"


class ReviewDecision(StrEnum):
    APPROVE = "approve"
    REJECT = "reject"
    EDIT_TITLE = "edit_title"
    TIMEOUT_DEFAULT = "timeout_default"


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    DEAD = "dead"


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)
    type_annotation_map = {dict[str, Any]: JsonType, list[Any]: JsonType}  # noqa: RUF012


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class StatefulMixin:
    state: Mapped[str] = mapped_column(String(16), index=True)

    @validates("state")
    def _validate_state(self, _key: str, value: str) -> str:
        target = ClipState(value)
        insp = instance_state(self)
        if insp.transient or insp.pending:  # oggetto nuovo: lo stato iniziale è libero
            return target.value
        # Su un oggetto persistente `self.state` ricarica il valore dal DB se è scaduto.
        return transition(ClipState(self.state), target).value


class Source(TimestampMixin, Base):
    __tablename__ = "sources"

    source_id: Mapped[str] = mapped_column(String(64), primary_key=True)  # channel_id
    name: Mapped[str | None] = mapped_column(Text)
    priority: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    campaign: Mapped[str | None] = mapped_column(Text)
    rules: Mapped[dict[str, Any]] = mapped_column(default=dict, server_default="{}")
    footage_source: Mapped[str | None] = mapped_column(Text)
    rights_confirmed: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    # Bookkeeping della subscription WebSub (WP-06, PLAN §3): quando rinnovata e per quanto.
    websub_subscribed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    websub_lease_seconds: Mapped[int | None] = mapped_column(Integer)


class SourceVideoRow(StatefulMixin, TimestampMixin, Base):
    __tablename__ = "source_videos"
    __table_args__ = (CheckConstraint(_in_values("state", CLIP_STATE_VALUES), name="state"),)

    video_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    source_id: Mapped[str] = mapped_column(ForeignKey("sources.source_id"), index=True)
    title: Mapped[str | None] = mapped_column(Text)
    duration_s: Mapped[float | None] = mapped_column(Float)
    is_live: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ClipRow(StatefulMixin, TimestampMixin, Base):
    __tablename__ = "clips"
    __table_args__ = (
        CheckConstraint(_in_values("state", CLIP_STATE_VALUES), name="state"),
        CheckConstraint("end_ms > start_ms", name="bounds"),
    )

    clip_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    source_video_id: Mapped[str] = mapped_column(ForeignKey("source_videos.video_id"), index=True)
    start_ms: Mapped[int] = mapped_column(Integer)
    end_ms: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text, default="", server_default="")
    score: Mapped[float | None] = mapped_column(Float)
    sub_scores: Mapped[dict[str, Any]] = mapped_column(default=dict, server_default="{}")
    check_results: Mapped[list[Any]] = mapped_column(default=list, server_default="[]")
    storage_path: Mapped[str | None] = mapped_column(Text)
    # Quando la card di review è stata inviata (WP-12): serve a calcolare il timeout.
    review_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Review(Base):
    __tablename__ = "reviews"
    __table_args__ = (
        CheckConstraint(_in_values("decision", tuple(ReviewDecision)), name="decision"),
    )

    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True)
    clip_id: Mapped[str] = mapped_column(ForeignKey("clips.clip_id"), index=True)
    decision: Mapped[str] = mapped_column(String(16))
    machine_score: Mapped[float | None] = mapped_column(Float)
    reviewer: Mapped[str | None] = mapped_column(Text)
    # Testo libero (WP-12): il titolo corretto per "Modifica titolo", un motivo di scarto.
    note: Mapped[str | None] = mapped_column(Text)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Post(TimestampMixin, Base):
    __tablename__ = "posts"
    __table_args__ = (
        UniqueConstraint(
            "clip_id", "platform", "account_id", name="uq_posts_clip_platform_account"
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True)
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True)
    clip_id: Mapped[str] = mapped_column(ForeignKey("clips.clip_id"), index=True)
    platform: Mapped[str] = mapped_column(String(16))
    account_id: Mapped[str] = mapped_column(String(128))
    variant_id: Mapped[str | None] = mapped_column(String(64))
    publish_mode: Mapped[str] = mapped_column(String(16))
    status: Mapped[str | None] = mapped_column(String(16))
    platform_post_id: Mapped[str | None] = mapped_column(Text)
    permalink: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Metric(Base):
    __tablename__ = "metrics"
    __table_args__ = (UniqueConstraint("post_id", "ts", name="uq_metrics_post_ts"),)

    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True)
    post_id: Mapped[int] = mapped_column(ForeignKey("posts.id"), index=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    views: Mapped[int] = mapped_column(BigInteger)
    avg_watch_time_s: Mapped[float | None] = mapped_column(Float)
    completion_rate: Mapped[float | None] = mapped_column(Float)
    likes: Mapped[int | None] = mapped_column(BigInteger)
    shares: Mapped[int | None] = mapped_column(BigInteger)
    comments: Mapped[int | None] = mapped_column(BigInteger)


class Job(TimestampMixin, Base):
    __tablename__ = "jobs"
    __table_args__ = (CheckConstraint(_in_values("status", tuple(JobStatus)), name="status"),)

    idempotency_key: Mapped[str] = mapped_column(String(128), primary_key=True)
    stage: Mapped[str] = mapped_column(String(32), index=True)
    status: Mapped[str] = mapped_column(String(16), index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    last_error: Mapped[str | None] = mapped_column(Text)

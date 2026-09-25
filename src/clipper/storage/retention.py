"""Retention dello storage (PLAN §8), per restare nei 10 GB gratuiti di R2.

- `raw/`: cancellato quando tutte le clip del video sono in uno stato di rilascio
  (o il video stesso è stato scartato);
- `render/`: cancellato N giorni dopo la prima pubblicazione della clip;
- tutto il resto (transcript, metadata, caption...) non si cancella mai.

La scelta di cosa cancellare è una funzione pura; I/O solo in `collect_facts` e `run_retention`.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from clipper.contracts import ClipState
from clipper.db.models import ClipRow, Post, SourceVideoRow
from clipper.db.repository import ensure_aware
from clipper.settings import load_yaml_config
from clipper.storage.keys import ArtifactKind, parse_key
from clipper.storage.s3 import StoredObject


class RetentionPolicy(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    render_days_after_publish: int = Field(gt=0)
    raw_release_states: frozenset[ClipState]

    @classmethod
    def from_config(cls, config_dir: Path | None = None) -> RetentionPolicy:
        return cls.model_validate(load_yaml_config("storage", config_dir)["retention"])


@dataclass(frozen=True)
class RetentionFacts:
    """Ciò che serve sapere dal DB per decidere."""

    raw_releasable_videos: frozenset[str] = frozenset()
    clip_first_published_at: dict[str, datetime] = field(default_factory=dict)


def select_expired(
    objects: Iterable[StoredObject],
    facts: RetentionFacts,
    policy: RetentionPolicy,
    now: datetime,
) -> list[str]:
    render_ttl = timedelta(days=policy.render_days_after_publish)
    expired: list[str] = []
    for obj in objects:
        key = parse_key(obj.key)
        if key is None:
            continue  # layout sconosciuto: mai toccarlo
        if key.kind is ArtifactKind.RAW and key.video_id in facts.raw_releasable_videos:
            expired.append(obj.key)
        elif key.kind is ArtifactKind.RENDER:
            clip_id = key.name.rsplit(".", 1)[0]
            published = facts.clip_first_published_at.get(clip_id)
            if published is not None and now - published >= render_ttl:
                expired.append(obj.key)
    return expired


def collect_facts(session: Session, policy: RetentionPolicy) -> RetentionFacts:
    release = [s.value for s in policy.raw_release_states]
    # Video con almeno una clip e nessuna clip fuori dagli stati di rilascio...
    blocking = func.sum(case((ClipRow.state.in_(release), 0), else_=1))
    released = (
        select(ClipRow.source_video_id).group_by(ClipRow.source_video_id).having(blocking == 0)
    )
    videos = set(session.scalars(released))
    # ...più i video scartati prima di produrre clip (filtri di ingestion).
    videos |= set(
        session.scalars(
            select(SourceVideoRow.video_id).where(SourceVideoRow.state == ClipState.REJECTED.value)
        )
    )
    published = session.execute(
        select(Post.clip_id, func.min(Post.published_at))
        .where(Post.published_at.is_not(None))
        .group_by(Post.clip_id)
    ).all()
    return RetentionFacts(
        raw_releasable_videos=frozenset(videos),
        clip_first_published_at={
            clip_id: aware for clip_id, ts in published if (aware := ensure_aware(ts)) is not None
        },
    )


class RetentionTarget(Protocol):
    def list_objects(self, prefix: str = "") -> Iterable[StoredObject]: ...

    def delete(self, keys: Iterable[str]) -> int: ...


def run_retention(
    storage: RetentionTarget,
    facts: RetentionFacts,
    policy: RetentionPolicy,
    now: datetime,
    *,
    dry_run: bool = True,
) -> list[str]:
    """Cancella gli oggetti scaduti (solo `raw/` e `render/`). Con `dry_run` li elenca soltanto."""
    candidates = [
        *storage.list_objects(f"{ArtifactKind.RAW}/"),
        *storage.list_objects(f"{ArtifactKind.RENDER}/"),
    ]
    expired = select_expired(candidates, facts, policy, now)
    if not dry_run and expired:
        storage.delete(expired)
    return expired

"""Orchestrazione dell'ingestion (PLAN §3): notifiche -> upsert idempotente -> arricchimento
in coda -> filtri.

`ingest_entries` è la parte veloce, chiamata dal webhook: fa solo l'upsert (mai due volte lo
stesso video, PLAN §3 "ignorate gli eventi già visti") e accoda un job per ognuno dei video
nuovi. `run_enrichment_job` è la parte lenta (una chiamata a YouTube Data API), pensata per
girare in un worker che consuma lo stage `ENRICHMENT_STAGE` dalla coda (WP-04).
"""

from __future__ import annotations

from datetime import UTC, datetime

import structlog
from sqlalchemy.orm import Session

from clipper.contracts import ClipState, SourceVideo, idempotency_key
from clipper.db import repository as repo
from clipper.ingestion.filters import IngestionFilters
from clipper.ingestion.websub import AtomEntry
from clipper.ingestion.youtube import YouTubeDataClient
from clipper.queue import JobQueue, QueuedJob

log = structlog.get_logger(__name__)

ENRICHMENT_STAGE = "ingestion_enrich"
_KEY_VERSION = "1"


def ingest_entries(
    session: Session, queue: JobQueue, entries: list[AtomEntry], now: datetime | None = None
) -> int:
    """Upsert idempotente di ogni entry; accoda l'arricchimento solo per i video nuovi.

    Restituisce quanti video sono nuovi: una notifica ricevuta più volte per lo stesso video
    non ne accoda mai più di uno (PLAN §3).
    """
    now = now or datetime.now(UTC)
    new_count = 0
    for entry in entries:
        video = SourceVideo(
            video_id=entry.video_id,
            source_id=entry.channel_id,
            title=entry.title or None,
            published_at=entry.published,
            ingested_at=now,
        )
        created = repo.upsert_source_video(session, video)
        log.info(
            "source_video_notified",
            video_id=entry.video_id,
            channel_id=entry.channel_id,
            created=created,
        )
        if created:
            new_count += 1
            key = idempotency_key(entry.video_id, ENRICHMENT_STAGE, _KEY_VERSION)
            queue.enqueue(session, QueuedJob(key, ENRICHMENT_STAGE, {"video_id": entry.video_id}))
    return new_count


def run_enrichment_job(
    session: Session, video_id: str, youtube: YouTubeDataClient, filters: IngestionFilters
) -> ClipState:
    """Un job `ingestion_enrich`: arricchisce con `videos.list` e applica i filtri.

    Restituisce `DISCOVERED` se il video passa (pronto per WP-07) o `REJECTED` altrimenti.
    """
    details = youtube.get_video_details([video_id]).get(video_id)
    if details is None:
        raise LookupError(f"YouTube non ha restituito dettagli per {video_id}")
    repo.enrich_source_video(
        session,
        video_id,
        title=details.title,
        duration_s=details.duration_s,
        is_live=details.is_live,
    )
    reason = filters.rejection_reason(details.duration_s, details.is_live)
    if reason is None:
        log.info("source_video_accepted", video_id=video_id, duration_s=details.duration_s)
        return ClipState.DISCOVERED
    log.info("source_video_rejected", video_id=video_id, reason=reason)
    return repo.transition_source_video(session, video_id, ClipState.REJECTED)

"""Orchestrazione dell'acquisition (PLAN §3): un file locale completo -> storage -> ACQUIRED.

La chiave su storage è deterministica (`raw/{video_id}/source/{nome file}`, WP-03): non serve
tenerla anche nel DB, come non serve per `transcript/` o `render/`. `ACQUIRED` significa
solo "il raw file di questo video è su storage a quella chiave".
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import structlog
from sqlalchemy.orm import Session

from clipper.acquisition.dropfolder import (
    DropFolderConfig,
    scan_stable_files,
    video_id_for_file,
)
from clipper.contracts import ClipState, SourceVideo, Storage
from clipper.db import repository as repo
from clipper.storage.keys import ArtifactKind, artifact_key

log = structlog.get_logger(__name__)

# Il raw footage non ha un "numero di versione del motore" come i derivati: è la sorgente.
RAW_VERSION = "source"


def acquire_file(
    session: Session,
    storage: Storage,
    source_id: str,
    video_id: str,
    local_path: Path,
    now: datetime | None = None,
) -> str:
    """Carica `local_path` su storage e porta il video ad ACQUIRED. Idempotente: rieseguirla
    sullo stesso file non ricarica né ritenta la transizione. Restituisce la chiave storage.
    """
    now = now or datetime.now(UTC)
    if repo.get_source_video(session, video_id) is None:
        repo.upsert_source_video(
            session, SourceVideo(video_id=video_id, source_id=source_id, ingested_at=now)
        )
    key = artifact_key(ArtifactKind.RAW, video_id, RAW_VERSION, local_path.name)
    storage.put(local_path, key)
    video = repo.get_source_video(session, video_id)
    assert video is not None
    if video.state is ClipState.DISCOVERED:
        repo.transition_source_video(session, video_id, ClipState.ACQUIRED)
        log.info("source_video_acquired", video_id=video_id, key=key)
    return key


def scan_and_acquire_drop_folder(
    session: Session,
    storage: Storage,
    source_id: str,
    directory: Path,
    config: DropFolderConfig,
    now: float | None = None,
) -> list[str]:
    """Acquisisce ogni file stabile della drop folder di `source_id`. PLAN §3: un file
    scritto a metà (mtime recente) non viene mai preso."""
    return [
        acquire_file(session, storage, source_id, video_id_for_file(source_id, path), path)
        for path in scan_stable_files(directory, config, now)
    ]

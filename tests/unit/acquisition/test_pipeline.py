from __future__ import annotations

import os
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from clipper.acquisition.dropfolder import DropFolderConfig
from clipper.acquisition.pipeline import acquire_file, scan_and_acquire_drop_folder
from clipper.contracts import ClipState
from clipper.db.models import Base
from clipper.db.repository import get_source_video, upsert_source
from clipper.storage.keys import artifact_key

CONFIG = DropFolderConfig(stable_seconds=30, patterns=("*.mp4",))


class MemoryStorage:
    """Stesso doppio usato in WP-08: put/get/presigned_url in un dict, per il Protocol Storage."""

    def __init__(self) -> None:
        self.blobs: dict[str, bytes] = {}

    def put(self, local: Path, key: str) -> str:
        data = local.read_bytes()
        if key in self.blobs and self.blobs[key] != data:
            raise RuntimeError("conflitto")
        self.blobs[key] = data
        return key

    def get(self, key: str, local: Path) -> Path:
        local.write_bytes(self.blobs[key])
        return local

    def presigned_url(self, key: str, ttl_s: int) -> str:
        return key


@pytest.fixture
def session() -> Iterator[Session]:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with sessionmaker(engine)() as s:
        upsert_source(s, "campaignA")
        yield s


@pytest.fixture
def storage() -> MemoryStorage:
    return MemoryStorage()


def touch(path: Path, mtime: float, data: bytes = b"raw-bytes") -> Path:
    path.write_bytes(data)
    os.utime(path, (mtime, mtime))
    return path


# --- acquire_file ------------------------------------------------------------------------


def test_acquire_uploads_and_transitions_to_acquired(
    session: Session, storage: MemoryStorage, tmp_path: Path
) -> None:
    local = touch(tmp_path / "ep42.mp4", mtime=time.time())
    key = acquire_file(session, storage, "campaignA", "campaignA__ep42", local)
    session.commit()

    assert key == artifact_key("raw", "campaignA__ep42", "source", "ep42.mp4")
    assert storage.blobs[key] == b"raw-bytes"
    video = get_source_video(session, "campaignA__ep42")
    assert video is not None
    assert video.state is ClipState.ACQUIRED


def test_acquire_is_idempotent(session: Session, storage: MemoryStorage, tmp_path: Path) -> None:
    local = touch(tmp_path / "ep42.mp4", mtime=time.time())
    acquire_file(session, storage, "campaignA", "campaignA__ep42", local)
    session.commit()
    # Rieseguirla non deve tentare una seconda transizione ACQUIRED -> ACQUIRED (illegale).
    acquire_file(session, storage, "campaignA", "campaignA__ep42", local)
    session.commit()
    assert get_source_video(session, "campaignA__ep42").state is ClipState.ACQUIRED  # type: ignore[union-attr]


# --- scan_and_acquire_drop_folder ---------------------------------------------------------


def test_scan_and_acquire_skips_files_still_being_written(
    session: Session, storage: MemoryStorage, tmp_path: Path
) -> None:
    now = time.time()
    touch(tmp_path / "done.mp4", mtime=now - 60)
    touch(tmp_path / "writing.mp4", mtime=now)

    keys = scan_and_acquire_drop_folder(session, storage, "campaignA", tmp_path, CONFIG, now=now)
    session.commit()

    assert keys == [artifact_key("raw", "campaignA__done", "source", "done.mp4")]
    assert get_source_video(session, "campaignA__done").state is ClipState.ACQUIRED  # type: ignore[union-attr]
    assert get_source_video(session, "campaignA__writing") is None


def test_scan_finds_the_writing_file_once_it_settles(
    session: Session, storage: MemoryStorage, tmp_path: Path
) -> None:
    now = time.time()
    touch(tmp_path / "clip.mp4", mtime=now)

    assert (
        scan_and_acquire_drop_folder(session, storage, "campaignA", tmp_path, CONFIG, now=now) == []
    )
    session.commit()

    keys = scan_and_acquire_drop_folder(
        session, storage, "campaignA", tmp_path, CONFIG, now=now + CONFIG.stable_seconds
    )
    session.commit()
    assert len(keys) == 1
    assert get_source_video(session, "campaignA__clip").state is ClipState.ACQUIRED  # type: ignore[union-attr]


def test_scan_twice_does_not_reacquire(
    session: Session, storage: MemoryStorage, tmp_path: Path
) -> None:
    now = time.time()
    touch(tmp_path / "done.mp4", mtime=now - 60)
    first = scan_and_acquire_drop_folder(session, storage, "campaignA", tmp_path, CONFIG, now=now)
    session.commit()
    second = scan_and_acquire_drop_folder(session, storage, "campaignA", tmp_path, CONFIG, now=now)
    session.commit()
    assert first == second  # stessa chiave, nessun errore né duplicato

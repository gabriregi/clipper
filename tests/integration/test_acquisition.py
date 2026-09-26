"""Acquisition contro Postgres e MinIO veri (`docker compose up -d`)."""

from __future__ import annotations

import os
import time
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from clipper.acquisition.dropfolder import DropFolderConfig
from clipper.acquisition.pipeline import acquire_file, scan_and_acquire_drop_folder
from clipper.contracts import ClipState
from clipper.db import migrate
from clipper.db import repository as repo
from clipper.settings import Settings
from clipper.storage.s3 import S3Storage, make_client

pytestmark = pytest.mark.integration

CONFIG = DropFolderConfig(stable_seconds=30, patterns=("*.mp4",))


@pytest.fixture
def session(empty_database_url: str) -> Iterator[Session]:
    migrate.upgrade(empty_database_url)
    engine = create_engine(empty_database_url)
    with sessionmaker(engine)() as s:
        yield s
    engine.dispose()


@pytest.fixture
def storage() -> Iterator[S3Storage]:
    settings = Settings()
    s = S3Storage(make_client(settings), f"clipper-test-{uuid.uuid4().hex[:8]}")
    s.ensure_bucket()
    yield s
    s.delete(o.key for o in s.list_objects())
    s.client.delete_bucket(Bucket=s.bucket)


def touch(path: Path, mtime: float, data: bytes = b"raw-bytes-from-a-real-campaign") -> Path:
    path.write_bytes(data)
    os.utime(path, (mtime, mtime))
    return path


def test_acquire_file_lands_on_real_storage(
    session: Session, storage: S3Storage, tmp_path: Path
) -> None:
    repo.upsert_source(session, "campaignA")
    local = touch(tmp_path / "ep42.mp4", mtime=time.time())

    key = acquire_file(session, storage, "campaignA", "campaignA__ep42", local)
    session.commit()

    assert storage.exists(key)
    fetched = storage.get(key, tmp_path / "out.mp4")
    assert fetched.read_bytes() == b"raw-bytes-from-a-real-campaign"
    video = repo.get_source_video(session, "campaignA__ep42")
    assert video is not None
    assert video.state is ClipState.ACQUIRED


def test_scan_drop_folder_end_to_end(session: Session, storage: S3Storage, tmp_path: Path) -> None:
    repo.upsert_source(session, "campaignA")
    now = time.time()
    touch(tmp_path / "done.mp4", mtime=now - 60)
    touch(tmp_path / "writing.mp4", mtime=now)

    keys = scan_and_acquire_drop_folder(session, storage, "campaignA", tmp_path, CONFIG, now=now)
    session.commit()

    assert len(keys) == 1
    assert storage.exists(keys[0])
    assert repo.get_source_video(session, "campaignA__done").state is ClipState.ACQUIRED  # type: ignore[union-attr]
    assert repo.get_source_video(session, "campaignA__writing") is None


def test_reacquiring_the_same_content_is_a_no_op(
    session: Session, storage: S3Storage, tmp_path: Path
) -> None:
    repo.upsert_source(session, "campaignA")
    local = touch(tmp_path / "ep42.mp4", mtime=time.time())
    acquire_file(session, storage, "campaignA", "campaignA__ep42", local)
    session.commit()

    # Stesso file, stesso contenuto: niente ArtifactConflictError, niente doppia transizione.
    acquire_file(session, storage, "campaignA", "campaignA__ep42", local)
    session.commit()
    assert repo.get_source_video(session, "campaignA__ep42").state is ClipState.ACQUIRED  # type: ignore[union-attr]

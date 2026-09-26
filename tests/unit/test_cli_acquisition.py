"""Comandi `clipper acquisition *`: DB e storage sostituiti da doppi in memoria, il download
da un URL da `respx` — nessun servizio vero, nessuna rete (AGENTS.md)."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest
import respx
from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from typer.testing import CliRunner

import clipper.db.engine as db_engine_module
from clipper import cli
from clipper.db.models import Base
from clipper.db.repository import get_source_video, upsert_source
from clipper.storage.s3 import S3Storage


class MemoryStorage:
    def __init__(self) -> None:
        self.blobs: dict[str, bytes] = {}

    def put(self, local: Path, key: str) -> str:
        self.blobs[key] = local.read_bytes()
        return key

    def get(self, key: str, local: Path) -> Path:
        local.write_bytes(self.blobs[key])
        return local

    def presigned_url(self, key: str, ttl_s: int) -> str:
        return key


@pytest.fixture
def sqlite_engine(monkeypatch: pytest.MonkeyPatch) -> Engine:
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    monkeypatch.setattr(db_engine_module, "make_engine", lambda url: engine)
    return engine


@pytest.fixture
def storage(monkeypatch: pytest.MonkeyPatch) -> MemoryStorage:
    fake = MemoryStorage()
    monkeypatch.setattr(S3Storage, "from_settings", classmethod(lambda cls, settings: fake))
    return fake


def add_source(engine: Engine, source_id: str, footage_source: str | None = None) -> None:
    with sessionmaker(engine)() as session, session.begin():
        upsert_source(session, source_id, footage_source=footage_source)


def touch(path: Path, mtime: float, data: bytes = b"raw-bytes") -> Path:
    path.write_bytes(data)
    os.utime(path, (mtime, mtime))
    return path


# --- acquisition scan ------------------------------------------------------------------


def test_scan_acquires_stable_files_for_one_source(
    sqlite_engine: Engine, storage: MemoryStorage, tmp_path: Path
) -> None:
    add_source(sqlite_engine, "campaignA", footage_source=f"dropfolder:{tmp_path}")
    touch(tmp_path / "ep42.mp4", mtime=time.time() - 60)

    result = CliRunner().invoke(cli.app, ["acquisition", "scan", "campaignA"])
    assert result.exit_code == 0, result.output
    assert "1 file acquisiti" in result.output

    with sessionmaker(sqlite_engine)() as session:
        video = get_source_video(session, "campaignA__ep42")
    assert video is not None
    assert video.state.value == "ACQUIRED"


def test_scan_ignores_sources_without_a_drop_folder(
    sqlite_engine: Engine, storage: MemoryStorage
) -> None:
    add_source(sqlite_engine, "campaignA", footage_source="https://example.com/brief")
    result = CliRunner().invoke(cli.app, ["acquisition", "scan"])
    assert result.exit_code == 0
    assert "0 file acquisiti" in result.output


def test_scan_all_sources_when_no_argument_given(
    sqlite_engine: Engine, storage: MemoryStorage, tmp_path: Path
) -> None:
    dir_a, dir_b = tmp_path / "a", tmp_path / "b"
    dir_a.mkdir()
    dir_b.mkdir()
    add_source(sqlite_engine, "campaignA", footage_source=f"dropfolder:{dir_a}")
    add_source(sqlite_engine, "campaignB", footage_source=f"dropfolder:{dir_b}")
    touch(dir_a / "one.mp4", mtime=time.time() - 60)
    touch(dir_b / "two.mp4", mtime=time.time() - 60)

    result = CliRunner().invoke(cli.app, ["acquisition", "scan"])
    assert result.exit_code == 0, result.output
    assert "2 file acquisiti" in result.output


def test_scan_leaves_a_freshly_written_file_alone(
    sqlite_engine: Engine, storage: MemoryStorage, tmp_path: Path
) -> None:
    add_source(sqlite_engine, "campaignA", footage_source=f"dropfolder:{tmp_path}")
    touch(tmp_path / "ep42.mp4", mtime=time.time())  # appena scritto

    result = CliRunner().invoke(cli.app, ["acquisition", "scan", "campaignA"])
    assert "0 file acquisiti" in result.output
    with sessionmaker(sqlite_engine)() as session:
        assert get_source_video(session, "campaignA__ep42") is None


# --- acquisition download-url ------------------------------------------------------------


@respx.mock
def test_download_url_acquires_the_file(
    sqlite_engine: Engine, storage: MemoryStorage, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    add_source(sqlite_engine, "campaignA")
    monkeypatch.chdir(tmp_path)
    respx.get("https://campaign.example.com/raw/ep42.mp4").respond(200, content=b"video-bytes")

    result = CliRunner().invoke(
        cli.app,
        ["acquisition", "download-url", "campaignA", "campaignA__ep42",
         "https://campaign.example.com/raw/ep42.mp4"],
    )  # fmt: skip
    assert result.exit_code == 0, result.output
    with sessionmaker(sqlite_engine)() as session:
        video = get_source_video(session, "campaignA__ep42")
    assert video is not None
    assert video.state.value == "ACQUIRED"
    assert any(b == b"video-bytes" for b in storage.blobs.values())

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from clipper.acquisition.dropfolder import (
    DropFolderConfig,
    drop_folder_path,
    file_sha256,
    is_stable,
    list_candidate_files,
    scan_stable_files,
    video_id_for_file,
)

ROOT = Path(__file__).resolve().parents[3]
CONFIG = DropFolderConfig(stable_seconds=30, patterns=("*.mp4", "*.mov", "*.mkv"))


def touch(path: Path, mtime: float, data: bytes = b"x") -> Path:
    path.write_bytes(data)
    os.utime(path, (mtime, mtime))
    return path


def test_config_from_repo() -> None:
    assert DropFolderConfig.from_config(ROOT / "config") == CONFIG


# --- drop_folder_path ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("footage_source", "expected"),
    [
        ("dropfolder:/data/incoming/campaignA", Path("/data/incoming/campaignA")),
        (None, None),
        ("https://example.com/brief", None),
        ("", None),
    ],
)
def test_drop_folder_path(footage_source: str | None, expected: Path | None) -> None:
    assert drop_folder_path(footage_source) == expected


# --- video_id_for_file ----------------------------------------------------------------


def test_video_id_is_scoped_by_source() -> None:
    assert video_id_for_file("campaignA", Path("ep42.mp4")) == "campaignA__ep42"
    assert video_id_for_file("campaignB", Path("ep42.mp4")) == "campaignB__ep42"


# --- file_sha256 ------------------------------------------------------------------------


def test_file_sha256_matches_hashlib(tmp_path: Path) -> None:
    import hashlib

    path = tmp_path / "a.bin"
    path.write_bytes(b"hello world" * 1000)
    assert file_sha256(path) == hashlib.sha256(b"hello world" * 1000).hexdigest()


def test_file_sha256_differs_for_different_content(tmp_path: Path) -> None:
    a = tmp_path / "a"
    b = tmp_path / "b"
    a.write_bytes(b"one")
    b.write_bytes(b"two")
    assert file_sha256(a) != file_sha256(b)


# --- list_candidate_files ---------------------------------------------------------------


def test_lists_only_matching_patterns(tmp_path: Path) -> None:
    (tmp_path / "clip.mp4").write_bytes(b"x")
    (tmp_path / "clip.mov").write_bytes(b"x")
    (tmp_path / "notes.txt").write_bytes(b"x")
    (tmp_path / "sub").mkdir()
    files = list_candidate_files(tmp_path, CONFIG.patterns)
    assert {p.name for p in files} == {"clip.mp4", "clip.mov"}


def test_missing_directory_yields_no_files(tmp_path: Path) -> None:
    assert list_candidate_files(tmp_path / "nope", CONFIG.patterns) == []


# --- is_stable / scan_stable_files -------------------------------------------------------


def test_recently_written_file_is_not_stable(tmp_path: Path) -> None:
    """PLAN §3: un file scritto a metà non viene preso."""
    now = time.time()
    path = touch(tmp_path / "clip.mp4", mtime=now)
    assert is_stable(path, now, stable_seconds=30) is False


def test_untouched_file_becomes_stable_after_the_threshold(tmp_path: Path) -> None:
    now = time.time()
    path = touch(tmp_path / "clip.mp4", mtime=now - 30)
    assert is_stable(path, now, stable_seconds=30) is True
    assert is_stable(path, now, stable_seconds=31) is False


def test_scan_stable_files_excludes_files_still_being_written(tmp_path: Path) -> None:
    now = time.time()
    touch(tmp_path / "done.mp4", mtime=now - 60)
    touch(tmp_path / "writing.mp4", mtime=now)
    stable = scan_stable_files(tmp_path, CONFIG, now=now)
    assert [p.name for p in stable] == ["done.mp4"]


def test_scan_stable_files_picks_up_the_file_once_it_settles(tmp_path: Path) -> None:
    now = time.time()
    path = touch(tmp_path / "clip.mp4", mtime=now)
    assert scan_stable_files(tmp_path, CONFIG, now=now) == []
    assert scan_stable_files(tmp_path, CONFIG, now=now + CONFIG.stable_seconds) == [path]

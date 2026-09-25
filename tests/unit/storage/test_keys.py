from __future__ import annotations

import pytest

from clipper.storage.keys import ArtifactKey, ArtifactKind, artifact_key, parse_key


def test_layout() -> None:
    key = artifact_key(ArtifactKind.TRANSCRIPT, "dQw4w9WgXcQ", "v1", "transcript.json")
    assert key == "transcript/dQw4w9WgXcQ/v1/transcript.json"


def test_roundtrip() -> None:
    key = artifact_key("render", "vid", "asr=v2", "clip-01.mp4")
    assert parse_key(key) == ArtifactKey(ArtifactKind.RENDER, "vid", "asr=v2", "clip-01.mp4")


@pytest.mark.parametrize(
    ("video_id", "version", "name"),
    [
        ("a/b", "v1", "x"),
        ("vid", "..", "x"),
        ("vid", "v1", ""),
        ("vid", "v 1", "x"),
        ("-", "v1", "x"),
    ],
)
def test_rejects_unsafe_segments(video_id: str, version: str, name: str) -> None:
    with pytest.raises(ValueError, match="non valido"):
        artifact_key(ArtifactKind.RAW, video_id, version, name)


def test_unknown_kind_rejected() -> None:
    with pytest.raises(ValueError, match="thumbnails"):
        artifact_key("thumbnails", "vid", "v1", "x")


@pytest.mark.parametrize("key", ["raw/vid/v1", "other/vid/v1/x", "raw/vid/v1/x/y", "raw//v1/x"])
def test_parse_foreign_keys(key: str) -> None:
    assert parse_key(key) is None

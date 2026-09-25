"""Chiavi versionate degli artifact: `{kind}/{video_id}/{version}/{name}`.

Una chiave identifica un artifact immutabile: una nuova versione del motore scrive
sotto un nuovo `version`, non sovrascrive.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum

_SEGMENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._=-]*$")


class ArtifactKind(StrEnum):
    RAW = "raw"
    AUDIO = "audio"
    TRANSCRIPT = "transcript"
    CANDIDATES = "candidates"
    RENDER = "render"
    CAPTIONS = "captions"
    METADATA = "metadata"


@dataclass(frozen=True, slots=True)
class ArtifactKey:
    kind: ArtifactKind
    video_id: str
    version: str
    name: str

    def __str__(self) -> str:
        return f"{self.kind}/{self.video_id}/{self.version}/{self.name}"


def _check_segment(label: str, value: str) -> str:
    if not _SEGMENT.fullmatch(value) or value in {".", ".."}:
        raise ValueError(f"{label} non valido per una chiave di storage: {value!r}")
    return value


def artifact_key(kind: ArtifactKind | str, video_id: str, version: str, name: str) -> str:
    return str(
        ArtifactKey(
            ArtifactKind(kind),
            _check_segment("video_id", video_id),
            _check_segment("version", version),
            _check_segment("name", name),
        )
    )


def parse_key(key: str) -> ArtifactKey | None:
    """Inverso di `artifact_key`; None per chiavi che non seguono il layout."""
    parts = key.split("/")
    if len(parts) != 4:
        return None
    kind, video_id, version, name = parts
    try:
        artifact_key(kind, video_id, version, name)
    except ValueError:
        return None
    return ArtifactKey(ArtifactKind(kind), video_id, version, name)

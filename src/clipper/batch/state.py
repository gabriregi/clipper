"""Stato del batch su file: quali video sono già stati processati (ADR 0020).

Un video si identifica per lo SHA-256 del contenuto, così rinominarlo o spostarlo non lo
fa rifare. Per non rileggere ogni ora gigabyte di video, si calcola l'hash solo per i
file la cui impronta (percorso, dimensione, mtime) non è già nello stato.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, replace
from enum import StrEnum
from pathlib import Path
from typing import Any

STATE_NAME = "batch_state.json"
STATE_VERSION = 1


class VideoStatus(StrEnum):
    RUNNING = "running"  # un run lo sta processando (o è morto a metà)
    DONE = "done"
    NO_CLIPS = "no_clips"  # processato, nessun candidato nei limiti: non si riprova
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class Fingerprint:
    path: str
    size: int
    mtime_ns: int

    @classmethod
    def of(cls, path: Path) -> Fingerprint:
        stat = path.stat()
        return cls(str(path.resolve()), stat.st_size, stat.st_mtime_ns)


@dataclass(frozen=True, slots=True)
class VideoEntry:
    sha256: str
    name: str
    fingerprint: Fingerprint
    status: VideoStatus
    attempts: int = 0
    out_dir: str | None = None
    clips: int = 0
    llm_used: bool | None = None
    started_at: str | None = None
    finished_at: str | None = None
    error: str | None = None

    def to_json(self) -> dict[str, Any]:
        data = asdict(self)
        data["status"] = self.status.value
        return data

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> VideoEntry:
        return cls(
            **(
                data
                | {
                    "fingerprint": Fingerprint(**data["fingerprint"]),
                    "status": VideoStatus(data["status"]),
                }
            )
        )


class BatchState:
    """Mappa sha256 → `VideoEntry`, salvata in modo atomico dopo ogni cambiamento."""

    def __init__(self, path: Path, entries: dict[str, VideoEntry] | None = None) -> None:
        self.path = path
        self.entries: dict[str, VideoEntry] = dict(entries or {})

    @classmethod
    def load(cls, path: Path) -> BatchState:
        if not path.exists():
            return cls(path)
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("version") != STATE_VERSION:
            raise ValueError(f"{path}: versione dello stato non supportata: {data.get('version')}")
        entries = {sha: VideoEntry.from_json(e) for sha, e in data["videos"].items()}
        return cls(path, entries)

    def save(self) -> None:
        """Scrive su un file temporaneo e lo sostituisce: mai uno stato scritto a metà."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": STATE_VERSION,
            "videos": {sha: e.to_json() for sha, e in sorted(self.entries.items())},
        }
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)

    def by_fingerprint(self, fingerprint: Fingerprint) -> VideoEntry | None:
        for entry in self.entries.values():
            if entry.fingerprint == fingerprint:
                return entry
        return None

    def put(self, entry: VideoEntry) -> None:
        self.entries[entry.sha256] = entry
        self.save()

    def update(self, sha256: str, **changes: Any) -> VideoEntry:
        entry = replace(self.entries[sha256], **changes)
        self.put(entry)
        return entry

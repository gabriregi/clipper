"""Drop folder: raw footage delle campagne, senza passare da YouTube (PLAN §3).

Un file è "completo" quando non è stato toccato per `stable_seconds`: più semplice e
portabile (anche sulla macchina Windows di produzione) del confronto tra due letture di
dimensione a distanza di tempo, e altrettanto efficace in pratica, perché ogni scrittura
aggiorna la mtime.
"""

from __future__ import annotations

import hashlib
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from clipper.settings import load_yaml_config

DROPFOLDER_PREFIX = "dropfolder:"


@dataclass(frozen=True, slots=True)
class DropFolderConfig:
    stable_seconds: float
    patterns: tuple[str, ...]

    @classmethod
    def from_config(cls, config_dir: Path | None = None) -> DropFolderConfig:
        data = load_yaml_config("acquisition", config_dir)["drop_folder"]
        return cls(stable_seconds=float(data["stable_seconds"]), patterns=tuple(data["patterns"]))


def drop_folder_path(footage_source: str | None) -> Path | None:
    """`sources.footage_source` come `dropfolder:<percorso>`, o None se non è questo il caso."""
    if footage_source is None or not footage_source.startswith(DROPFOLDER_PREFIX):
        return None
    return Path(footage_source.removeprefix(DROPFOLDER_PREFIX))


def video_id_for_file(source_id: str, path: Path) -> str:
    """`video_id` deterministico e unico tra sorgenti: il nome del file è scelto dalla
    campagna, non da YouTube, quindi va reso univoco a mano."""
    return f"{source_id}__{path.stem}"


def file_sha256(path: Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def list_candidate_files(directory: Path, patterns: Sequence[str]) -> list[Path]:
    if not directory.is_dir():
        return []
    seen: set[Path] = set()
    files: list[Path] = []
    for pattern in patterns:
        for path in sorted(directory.glob(pattern)):
            if path.is_file() and path not in seen:
                seen.add(path)
                files.append(path)
    return files


def is_stable(path: Path, now: float, stable_seconds: float) -> bool:
    """Vero se l'ultima scrittura risale ad almeno `stable_seconds` fa."""
    return (now - path.stat().st_mtime) >= stable_seconds


def scan_stable_files(
    directory: Path, config: DropFolderConfig, now: float | None = None
) -> list[Path]:
    """I file della drop folder pronti per l'acquisition: completi, mai a metà (PLAN §3)."""
    now_ts = time.time() if now is None else now
    return [
        path
        for path in list_candidate_files(directory, config.patterns)
        if is_stable(path, now_ts, config.stable_seconds)
    ]

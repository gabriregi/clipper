"""Batch su una cartella di video: processa solo i nuovi, uno alla volta (ADR 0020).

Pensato per un'attività pianificata ogni ora. Un lock su file impedisce due run
contemporanei (la GPU è una sola); lo stato in `batch_state.json` dice cosa è già fatto;
un video fallito si riprova ai run successivi fino a `max_attempts`.
"""

from __future__ import annotations

import os
import re
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import structlog

from clipper.acquisition.dropfolder import (
    DropFolderConfig,
    file_sha256,
    is_stable,
    list_candidate_files,
)
from clipper.batch.state import STATE_NAME, BatchState, Fingerprint, VideoEntry, VideoStatus
from clipper.settings import load_yaml_config

LOCK_NAME = ".batch.lock"
ERROR_MAX_CHARS = 500
DIR_STEM_MAX_CHARS = 60
SHA_PREFIX_CHARS = 8
INTERRUPTED_ERROR = "run interrotto a metà (crash, riavvio o Ctrl+C)"
NO_LLM_ERROR = "Ollama non usato: clip solo dal pre-filtro e senza testi del post"

log = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class BatchConfig:
    out_dir: Path
    clips_per_video: int
    min_duration_s: float | None
    max_duration_s: float | None
    require_llm: bool
    max_attempts: int
    max_run_minutes: float
    lock_stale_minutes: float

    @classmethod
    def from_config(cls, config_dir: Path | None = None) -> BatchConfig:
        data = load_yaml_config("batch", config_dir)

        def optional(key: str) -> float | None:
            value = data.get(key)
            return None if value is None else float(value)

        return cls(
            out_dir=Path(data["out_dir"]),
            clips_per_video=int(data["clips_per_video"]),
            min_duration_s=optional("min_duration_s"),
            max_duration_s=optional("max_duration_s"),
            require_llm=bool(data["require_llm"]),
            max_attempts=int(data["max_attempts"]),
            max_run_minutes=float(data["max_run_minutes"]),
            lock_stale_minutes=float(data["lock_stale_minutes"]),
        )


@dataclass(frozen=True, slots=True)
class ProcessResult:
    clips: int
    llm_used: bool


ProcessFn = Callable[[Path, Path], ProcessResult]
"""(video sorgente, cartella di output) → quante clip e se l'LLM è stato usato."""


@dataclass(slots=True)
class RunSummary:
    locked: bool = False
    llm_down: bool = False
    done: list[str] = field(default_factory=list)
    no_clips: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    postponed: list[str] = field(default_factory=list)  # oltre max_run_minutes
    already_done: int = 0
    given_up: int = 0  # falliti max_attempts volte

    @property
    def ok(self) -> bool:
        return not self.failed and not self.llm_down


class BatchLockedError(RuntimeError):
    """Un altro run è in corso sulla stessa cartella di output."""


@contextmanager
def batch_lock(path: Path, stale_s: float, clock: Callable[[], float]) -> Iterator[None]:
    """Lock esclusivo via creazione atomica del file; uno più vecchio di `stale_s` si ruba.

    L'età si misura dalla mtime, che il run aggiorna a ogni video finito (`heartbeat`).
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    for _ in range(2):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            age = clock() - path.stat().st_mtime
            if age < stale_s:
                raise BatchLockedError(
                    f"batch già in corso (lock {path}, {age:.0f} s fa)"
                ) from None
            log.warning("batch_stale_lock", stage="batch", lock=str(path), age_s=round(age))
            path.unlink(missing_ok=True)
            continue
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(f"pid={os.getpid()} started={_iso(clock())}\n")
        break
    else:  # pragma: no cover - due run che rubano lo stesso lock nello stesso istante
        raise BatchLockedError(f"lock {path} conteso")
    try:
        yield
    finally:
        path.unlink(missing_ok=True)


def heartbeat(path: Path, clock: Callable[[], float]) -> None:
    now = clock()
    os.utime(path, (now, now))


def output_dir_name(source: Path, sha256: str) -> str:
    """Nome leggibile e univoco: `<nome del file ripulito>__<primi 8 caratteri dello hash>`."""
    stem = re.sub(r"[^\w\-]+", "_", source.stem, flags=re.UNICODE).strip("_")
    stem = stem[:DIR_STEM_MAX_CHARS] or "video"
    return f"{stem}__{sha256[:SHA_PREFIX_CHARS]}"


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, UTC).isoformat(timespec="seconds")


def _is_output(path: Path, inbox: Path, out_root: Path) -> bool:
    """Vero per i file dentro le sottocartelle delle clip, anche se `out_root` è `inbox`."""
    parent = path.resolve().parent
    return parent != inbox.resolve() and parent.is_relative_to(out_root.resolve())


def scan_inbox(inbox: Path, out_root: Path, drop_config: DropFolderConfig) -> list[Path]:
    """I video della cartella (più vecchi prima), escluse le clip già prodotte."""
    files = [
        p
        for p in list_candidate_files(inbox, drop_config.patterns)
        if not _is_output(p, inbox, out_root)
    ]
    return sorted(files, key=lambda p: (p.stat().st_mtime, p.name))


def resolve_entry(
    state: BatchState, path: Path, hasher: Callable[[Path], str]
) -> tuple[str, VideoEntry | None]:
    """(sha256, voce nello stato o None se il video è nuovo). Hash solo se serve."""
    fingerprint = Fingerprint.of(path)
    known = state.by_fingerprint(fingerprint)
    if known is not None:
        return known.sha256, known
    sha = hasher(path)
    entry = state.entries.get(sha)
    if entry is not None and not Path(entry.fingerprint.path).exists():
        # Stesso contenuto, file rinominato o spostato: si aggiorna l'impronta.
        entry = state.update(sha, fingerprint=fingerprint, name=path.name)
    return sha, entry


def needs_processing(entry: VideoEntry | None, max_attempts: int) -> bool:
    if entry is None:
        return True
    if entry.status is VideoStatus.FAILED:
        return entry.attempts < max_attempts
    return entry.status is VideoStatus.RUNNING


def recover_interrupted(state: BatchState) -> list[str]:
    """Un video rimasto `running` appartiene a un run morto: conta come tentativo fallito."""
    stuck = [e.sha256 for e in state.entries.values() if e.status is VideoStatus.RUNNING]
    for sha in stuck:
        state.update(sha, status=VideoStatus.FAILED, error=INTERRUPTED_ERROR)
    return stuck


def reset_failed(state: BatchState) -> int:
    """`--retry-failed`: azzera i tentativi dei video falliti, che ripartono al prossimo run."""
    failed = [e.sha256 for e in state.entries.values() if e.status is VideoStatus.FAILED]
    for sha in failed:
        state.update(sha, attempts=0)
    return len(failed)


def run_batch(
    inbox: Path,
    config: BatchConfig,
    drop_config: DropFolderConfig,
    process: ProcessFn,
    *,
    llm_ready: Callable[[], bool] | None = None,
    retry_failed: bool = False,
    clock: Callable[[], float] = time.time,
    hasher: Callable[[Path], str] = file_sha256,
) -> RunSummary:
    """Processa i video nuovi (o da riprovare) di `inbox`, uno alla volta, dal più vecchio.

    Non inizia un nuovo video dopo `max_run_minutes`; quelli rimasti vanno al run dopo.
    """
    summary = RunSummary()
    out_root = config.out_dir
    lock_path = out_root / LOCK_NAME
    try:
        with batch_lock(lock_path, config.lock_stale_minutes * 60, clock):
            _run_locked(
                inbox,
                config,
                drop_config,
                process,
                summary,
                lock_path,
                llm_ready=llm_ready,
                retry_failed=retry_failed,
                clock=clock,
                hasher=hasher,
            )
    except BatchLockedError as exc:
        log.info("batch_locked", stage="batch", reason=str(exc))
        summary.locked = True
    return summary


def _run_locked(
    inbox: Path,
    config: BatchConfig,
    drop_config: DropFolderConfig,
    process: ProcessFn,
    summary: RunSummary,
    lock_path: Path,
    *,
    llm_ready: Callable[[], bool] | None,
    retry_failed: bool,
    clock: Callable[[], float],
    hasher: Callable[[Path], str],
) -> None:
    out_root = config.out_dir
    state = BatchState.load(out_root / STATE_NAME)
    for sha in recover_interrupted(state):
        log.warning("batch_recovered_interrupted", stage="batch", sha256=sha)
    if retry_failed:
        log.info("batch_retry_failed", stage="batch", reset=reset_failed(state))

    if config.require_llm and llm_ready is not None and not llm_ready():
        log.warning("batch_llm_down", stage="batch")
        summary.llm_down = True
        return

    start = clock()
    todo: list[tuple[Path, str, VideoEntry | None]] = []
    for path in scan_inbox(inbox, out_root, drop_config):
        if not is_stable(path, clock(), drop_config.stable_seconds):
            continue  # ancora in copia: lo prende un run successivo
        sha, entry = resolve_entry(state, path, hasher)
        if needs_processing(entry, config.max_attempts):
            todo.append((path, sha, entry))
        elif entry is not None and entry.status is VideoStatus.FAILED:
            summary.given_up += 1
        else:
            summary.already_done += 1

    for i, (path, sha, entry) in enumerate(todo):
        if clock() - start >= config.max_run_minutes * 60:
            summary.postponed = [p.name for p, _, _ in todo[i:]]
            log.info("batch_time_budget", stage="batch", postponed=len(summary.postponed))
            break
        _process_one(path, sha, entry, config, state, process, summary, clock)
        heartbeat(lock_path, clock)


def _process_one(
    path: Path,
    sha: str,
    entry: VideoEntry | None,
    config: BatchConfig,
    state: BatchState,
    process: ProcessFn,
    summary: RunSummary,
    clock: Callable[[], float],
) -> None:
    out_dir = config.out_dir / output_dir_name(path, sha)
    attempts = (entry.attempts if entry is not None else 0) + 1
    state.put(
        VideoEntry(
            sha256=sha,
            name=path.name,
            fingerprint=Fingerprint.of(path),
            status=VideoStatus.RUNNING,
            attempts=attempts,
            out_dir=out_dir.name,
            started_at=_iso(clock()),
        )
    )
    log.info("batch_video_start", stage="batch", video=path.name, sha256=sha, attempt=attempts)
    try:
        result = process(path, out_dir)
    except Exception as exc:  # un video rotto non deve fermare gli altri
        log.exception("batch_video_failed", stage="batch", video=path.name, sha256=sha)
        state.update(
            sha,
            status=VideoStatus.FAILED,
            finished_at=_iso(clock()),
            error=f"{type(exc).__name__}: {exc}"[:ERROR_MAX_CHARS],
        )
        summary.failed.append(path.name)
        return

    finished = _iso(clock())
    if result.clips == 0:
        state.update(sha, status=VideoStatus.NO_CLIPS, clips=0, finished_at=finished)
        summary.no_clips.append(path.name)
    elif config.require_llm and not result.llm_used:
        state.update(
            sha,
            status=VideoStatus.FAILED,
            clips=result.clips,
            llm_used=False,
            finished_at=finished,
            error=NO_LLM_ERROR,
        )
        summary.failed.append(path.name)
    else:
        state.update(
            sha,
            status=VideoStatus.DONE,
            clips=result.clips,
            llm_used=result.llm_used,
            finished_at=finished,
        )
        summary.done.append(path.name)
    log.info(
        "batch_video_end",
        stage="batch",
        video=path.name,
        sha256=sha,
        status=state.entries[sha].status.value,
        clips=result.clips,
    )


def describe(
    inbox: Path,
    config: BatchConfig,
    drop_config: DropFolderConfig,
    *,
    clock: Callable[[], float] = time.time,
) -> list[tuple[str, str]]:
    """Per `--list`: (file, stato) senza processare né calcolare hash."""
    state = BatchState.load(config.out_dir / STATE_NAME)
    rows: list[tuple[str, str]] = []
    for path in scan_inbox(inbox, config.out_dir, drop_config):
        entry = state.by_fingerprint(Fingerprint.of(path))
        if not is_stable(path, clock(), drop_config.stable_seconds):
            label = "in copia, si aspetta"
        elif entry is None:
            label = "nuovo"
        else:
            label = _entry_label(entry, config.max_attempts)
        rows.append((path.name, label))
    return rows


def _entry_label(entry: VideoEntry, max_attempts: int) -> str:
    match entry.status:
        case VideoStatus.DONE:
            return f"fatto: {entry.clips} clip in {entry.out_dir}"
        case VideoStatus.NO_CLIPS:
            return "fatto: nessun momento adatto, nessuna clip"
        case VideoStatus.RUNNING:
            return f"in corso (tentativo {entry.attempts})"
        case VideoStatus.FAILED:
            verb = "abbandonato" if entry.attempts >= max_attempts else "da riprovare"
            return f"{verb} ({entry.attempts}/{max_attempts}): {entry.error}"


def format_summary(summary: RunSummary) -> Sequence[str]:
    if summary.locked:
        return ["un altro batch è in corso: niente da fare"]
    if summary.llm_down:
        return ["Ollama non risponde: nessun video processato, si riprova al prossimo run"]
    lines = [
        f"fatti {len(summary.done)}, senza clip {len(summary.no_clips)}, "
        f"falliti {len(summary.failed)}, già fatti {summary.already_done}, "
        f"abbandonati {summary.given_up}, rimandati {len(summary.postponed)}"
    ]
    lines += [f"  ok      {name}" for name in summary.done]
    lines += [f"  vuoto   {name}" for name in summary.no_clips]
    lines += [f"  errore  {name}" for name in summary.failed]
    lines += [f"  dopo    {name}" for name in summary.postponed]
    return lines

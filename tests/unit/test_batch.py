"""`clipper batch`: stato su file, lock, retry e limiti del run (ADR 0020).

La pipeline vera è sostituita da una funzione finta: qui si verifica l'orchestrazione,
non il clipping. Nessuna rete (AGENTS.md).
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
import respx
from typer.testing import CliRunner

from clipper import cli
from clipper.acquisition import DropFolderConfig
from clipper.batch import BatchConfig, BatchState, ProcessResult, VideoStatus, describe, run_batch
from clipper.batch.runner import (
    INTERRUPTED_ERROR,
    LOCK_NAME,
    NO_LLM_ERROR,
    format_summary,
    output_dir_name,
)
from clipper.batch.state import STATE_NAME, Fingerprint, VideoEntry
from clipper.llm import OllamaProvider

ROOT = Path(__file__).resolve().parents[2]
DROP = DropFolderConfig(stable_seconds=30, patterns=("*.mp4", "*.mov", "*.mkv"))
OLD = time.time() - 3600  # mtime dei file "completi"


class FakeClock:
    def __init__(self, start: float | None = None) -> None:
        self.now = time.time() if start is None else start

    def __call__(self) -> float:
        return self.now


class FakeProcess:
    """Scrive una clip finta per video; `results` e `errors` per nome file."""

    def __init__(
        self,
        results: dict[str, ProcessResult] | None = None,
        errors: dict[str, Exception] | None = None,
        on_call: Callable[[], None] | None = None,
    ) -> None:
        self.calls: list[tuple[str, Path]] = []
        self.results = results or {}
        self.errors = errors or {}
        self.on_call = on_call

    def __call__(self, source: Path, out_dir: Path) -> ProcessResult:
        self.calls.append((source.name, out_dir))
        if self.on_call is not None:
            self.on_call()
        if source.name in self.errors:
            raise self.errors[source.name]
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "clip_00.mp4").write_bytes(b"clip")
        return self.results.get(source.name, ProcessResult(clips=6, llm_used=True))

    @property
    def names(self) -> list[str]:
        return [name for name, _ in self.calls]


def make_video(
    directory: Path, name: str, content: bytes | None = None, mtime: float = OLD
) -> Path:
    path = directory / name
    path.write_bytes(content if content is not None else name.encode() * 10)
    os.utime(path, (mtime, mtime))
    return path


@pytest.fixture
def inbox(tmp_path: Path) -> Path:
    path = tmp_path / "video"
    path.mkdir()
    return path


@pytest.fixture
def config(tmp_path: Path) -> BatchConfig:
    return BatchConfig(
        out_dir=tmp_path / "clips",
        clips_per_video=6,
        min_duration_s=25,
        max_duration_s=35,
        require_llm=True,
        max_attempts=3,
        max_run_minutes=50,
        lock_stale_minutes=240,
    )


def state_of(config: BatchConfig) -> BatchState:
    return BatchState.load(config.out_dir / STATE_NAME)


def entry_named(config: BatchConfig, name: str) -> VideoEntry:
    return next(e for e in state_of(config).entries.values() if e.name == name)


# --- configurazione ------------------------------------------------------------------


def test_config_from_repo_yaml() -> None:
    config = BatchConfig.from_config(ROOT / "config")
    assert config.clips_per_video == 6
    assert (config.min_duration_s, config.max_duration_s) == (25, 35)
    assert config.require_llm is True
    assert config.max_run_minutes < 60  # finisce prima del run dell'ora dopo


def test_output_dir_name_is_readable_and_unique() -> None:
    sha = "a1b2c3d4" + "0" * 56
    assert output_dir_name(Path("La mia intervista (2026).mp4"), sha) == (
        "La_mia_intervista_2026__a1b2c3d4"
    )
    assert output_dir_name(Path("???.mp4"), sha) == "video__a1b2c3d4"
    assert len(output_dir_name(Path("x" * 200 + ".mp4"), sha)) == 60 + 2 + 8


# --- video nuovi e già fatti ---------------------------------------------------------


def test_new_videos_processed_once_oldest_first(inbox: Path, config: BatchConfig) -> None:
    make_video(inbox, "b.mp4", mtime=OLD)
    make_video(inbox, "a.mov", mtime=OLD - 100)
    make_video(inbox, "notes.txt")
    process = FakeProcess()

    summary = run_batch(inbox, config, DROP, process, llm_ready=lambda: True)

    assert process.names == ["a.mov", "b.mp4"]
    assert summary.done == ["a.mov", "b.mp4"]
    assert summary.ok
    entry = entry_named(config, "b.mp4")
    assert entry.status is VideoStatus.DONE
    assert (entry.clips, entry.llm_used, entry.attempts) == (6, True, 1)
    assert (config.out_dir / entry.out_dir / "clip_00.mp4").exists()  # type: ignore[operator]
    assert not (config.out_dir / LOCK_NAME).exists()

    again = FakeProcess()
    summary = run_batch(inbox, config, DROP, again, llm_ready=lambda: True)
    assert again.calls == []
    assert summary.already_done == 2


def test_known_video_is_not_rehashed(inbox: Path, config: BatchConfig) -> None:
    make_video(inbox, "a.mp4")
    run_batch(inbox, config, DROP, FakeProcess(), llm_ready=lambda: True)

    def no_hash(path: Path) -> str:
        raise AssertionError(f"hash inutile di {path}")

    run_batch(inbox, config, DROP, FakeProcess(), llm_ready=lambda: True, hasher=no_hash)


def test_renamed_video_is_not_processed_again(inbox: Path, config: BatchConfig) -> None:
    video = make_video(inbox, "a.mp4", content=b"stesso contenuto")
    run_batch(inbox, config, DROP, FakeProcess(), llm_ready=lambda: True)
    video.rename(inbox / "renamed.mp4")

    process = FakeProcess()
    summary = run_batch(inbox, config, DROP, process, llm_ready=lambda: True)

    assert process.calls == []
    assert summary.already_done == 1
    entry = entry_named(config, "renamed.mp4")
    assert entry.fingerprint == Fingerprint.of(inbox / "renamed.mp4")


def test_file_still_being_copied_is_skipped(inbox: Path, config: BatchConfig) -> None:
    make_video(inbox, "copying.mp4", mtime=time.time())
    process = FakeProcess()

    run_batch(inbox, config, DROP, process, llm_ready=lambda: True)

    assert process.calls == []
    assert describe(inbox, config, DROP) == [("copying.mp4", "in copia, si aspetta")]


def test_clips_already_in_inbox_are_ignored(tmp_path: Path, config: BatchConfig) -> None:
    make_video(tmp_path, "a.mp4")
    config = replace(config, out_dir=tmp_path)  # clip dentro la stessa cartella dei video
    process = FakeProcess()

    run_batch(tmp_path, config, DROP, process, llm_ready=lambda: True)
    run_batch(tmp_path, config, DROP, process, llm_ready=lambda: True)

    assert process.names == ["a.mp4"]


def test_no_candidates_is_final(inbox: Path, config: BatchConfig) -> None:
    make_video(inbox, "silence.mp4")
    process = FakeProcess(results={"silence.mp4": ProcessResult(clips=0, llm_used=False)})

    summary = run_batch(inbox, config, DROP, process, llm_ready=lambda: True)
    run_batch(inbox, config, DROP, process, llm_ready=lambda: True)

    assert summary.no_clips == ["silence.mp4"]
    assert summary.ok
    assert len(process.calls) == 1
    assert entry_named(config, "silence.mp4").status is VideoStatus.NO_CLIPS


# --- errori e retry ------------------------------------------------------------------


def test_failure_does_not_stop_other_videos(inbox: Path, config: BatchConfig) -> None:
    make_video(inbox, "broken.mp4", mtime=OLD - 10)
    make_video(inbox, "good.mp4")
    process = FakeProcess(errors={"broken.mp4": RuntimeError("ffmpeg è esploso")})

    summary = run_batch(inbox, config, DROP, process, llm_ready=lambda: True)

    assert summary.failed == ["broken.mp4"]
    assert summary.done == ["good.mp4"]
    assert not summary.ok
    entry = entry_named(config, "broken.mp4")
    assert entry.status is VideoStatus.FAILED
    assert entry.error == "RuntimeError: ffmpeg è esploso"


def test_failed_video_retried_until_max_attempts(inbox: Path, config: BatchConfig) -> None:
    make_video(inbox, "broken.mp4")
    process = FakeProcess(errors={"broken.mp4": RuntimeError("no")})

    for _ in range(5):
        summary = run_batch(inbox, config, DROP, process, llm_ready=lambda: True)

    assert len(process.calls) == config.max_attempts
    assert summary.given_up == 1
    assert summary.ok  # abbandonato: non è un errore nuovo
    assert entry_named(config, "broken.mp4").attempts == 3
    label = dict(describe(inbox, config, DROP))["broken.mp4"]
    assert label.startswith("abbandonato (3/3)")

    process.errors.clear()
    summary = run_batch(inbox, config, DROP, process, llm_ready=lambda: True, retry_failed=True)
    assert summary.done == ["broken.mp4"]
    assert entry_named(config, "broken.mp4").status is VideoStatus.DONE


def test_interrupted_run_counts_as_failed_attempt(inbox: Path, config: BatchConfig) -> None:
    make_video(inbox, "a.mp4")

    def crash() -> None:
        raise KeyboardInterrupt  # come un riavvio del PC a metà video

    with pytest.raises(KeyboardInterrupt):
        run_batch(inbox, config, DROP, FakeProcess(on_call=crash), llm_ready=lambda: True)
    assert entry_named(config, "a.mp4").status is VideoStatus.RUNNING
    assert not (config.out_dir / LOCK_NAME).exists()

    process = FakeProcess()
    run_batch(inbox, config, DROP, process, llm_ready=lambda: True)

    assert process.names == ["a.mp4"]
    entry = entry_named(config, "a.mp4")
    assert (entry.status, entry.attempts) == (VideoStatus.DONE, 2)


def test_interrupted_entry_recovered_with_error(inbox: Path, config: BatchConfig) -> None:
    make_video(inbox, "a.mp4")
    run_batch(inbox, config, DROP, FakeProcess(), llm_ready=lambda: True)
    state = state_of(config)
    sha = next(iter(state.entries))
    state.update(sha, status=VideoStatus.RUNNING)

    run_batch(inbox, config, DROP, FakeProcess(), llm_ready=lambda: False)  # non processa

    entry = state_of(config).entries[sha]
    assert (entry.status, entry.error) == (VideoStatus.FAILED, INTERRUPTED_ERROR)


# --- Ollama --------------------------------------------------------------------------


def test_llm_down_processes_nothing(inbox: Path, config: BatchConfig) -> None:
    make_video(inbox, "a.mp4")
    process = FakeProcess()

    summary = run_batch(inbox, config, DROP, process, llm_ready=lambda: False)

    assert process.calls == []
    assert summary.llm_down
    assert not summary.ok
    assert "Ollama" in format_summary(summary)[0]
    assert state_of(config).entries == {}


def test_llm_not_required_ignores_readiness(inbox: Path, config: BatchConfig) -> None:
    make_video(inbox, "a.mp4")
    process = FakeProcess(results={"a.mp4": ProcessResult(clips=3, llm_used=False)})
    config = replace(config, require_llm=False)

    summary = run_batch(inbox, config, DROP, process, llm_ready=lambda: False)

    assert summary.done == ["a.mp4"]


def test_clips_without_llm_are_retried(inbox: Path, config: BatchConfig) -> None:
    make_video(inbox, "a.mp4")
    process = FakeProcess(results={"a.mp4": ProcessResult(clips=6, llm_used=False)})

    summary = run_batch(inbox, config, DROP, process, llm_ready=lambda: True)

    assert summary.failed == ["a.mp4"]
    entry = entry_named(config, "a.mp4")
    assert (entry.status, entry.error) == (VideoStatus.FAILED, NO_LLM_ERROR)


@respx.mock
def test_ollama_is_ready() -> None:
    provider = OllamaProvider("http://ollama:11434", "qwen3.6:35b", max_retries=0, timeout_s=1)
    tags = respx.get("http://ollama:11434/api/tags")

    tags.mock(return_value=httpx.Response(200, json={"models": [{"name": "qwen3.6:35b"}]}))
    assert provider.is_ready()
    tags.mock(return_value=httpx.Response(200, json={"models": [{"name": "llama3:latest"}]}))
    assert not provider.is_ready()  # modello non scaricato
    tags.mock(side_effect=httpx.ConnectError("rifiutata"))
    assert not provider.is_ready()
    tags.mock(return_value=httpx.Response(500))
    assert not provider.is_ready()


# --- lock e tempo --------------------------------------------------------------------


def test_second_run_exits_while_first_holds_lock(inbox: Path, config: BatchConfig) -> None:
    make_video(inbox, "a.mp4")
    config.out_dir.mkdir()
    (config.out_dir / LOCK_NAME).write_text("pid=1\n")
    process = FakeProcess()

    summary = run_batch(inbox, config, DROP, process, llm_ready=lambda: True)

    assert summary.locked
    assert summary.ok
    assert process.calls == []
    assert (config.out_dir / LOCK_NAME).exists()  # il lock resta a chi lo possiede


def test_stale_lock_is_taken_over(inbox: Path, config: BatchConfig) -> None:
    make_video(inbox, "a.mp4")
    config.out_dir.mkdir()
    lock = config.out_dir / LOCK_NAME
    lock.write_text("pid=1\n")
    stale = time.time() - config.lock_stale_minutes * 60 - 1
    os.utime(lock, (stale, stale))
    process = FakeProcess()

    summary = run_batch(inbox, config, DROP, process, llm_ready=lambda: True)

    assert not summary.locked
    assert process.names == ["a.mp4"]


def test_no_new_video_after_time_budget(inbox: Path, config: BatchConfig) -> None:
    for i in range(3):
        make_video(inbox, f"v{i}.mp4", mtime=OLD + i)
    clock = FakeClock()

    def thirty_minutes() -> None:
        clock.now += 30 * 60

    process = FakeProcess(on_call=thirty_minutes)
    summary = run_batch(inbox, config, DROP, process, llm_ready=lambda: True, clock=clock)

    assert process.names == ["v0.mp4", "v1.mp4"]  # il secondo inizia a 30 min < 50
    assert summary.postponed == ["v2.mp4"]
    assert summary.ok

    summary = run_batch(inbox, config, DROP, FakeProcess(), llm_ready=lambda: True, clock=clock)
    assert summary.done == ["v2.mp4"]


# --- stato su file -------------------------------------------------------------------


def test_state_roundtrip_and_version_check(tmp_path: Path) -> None:
    path = tmp_path / STATE_NAME
    entry = VideoEntry(
        sha256="f" * 64,
        name="a.mp4",
        fingerprint=Fingerprint("C:/video/a.mp4", 10, 123),
        status=VideoStatus.DONE,
        attempts=1,
        clips=6,
        llm_used=True,
    )
    BatchState(path).put(entry)
    assert BatchState.load(path).entries == {entry.sha256: entry}
    assert not path.with_name(STATE_NAME + ".tmp").exists()

    path.write_text(json.dumps({"version": 99, "videos": {}}))
    with pytest.raises(ValueError, match="versione"):
        BatchState.load(path)


def test_describe_labels(inbox: Path, config: BatchConfig) -> None:
    make_video(inbox, "done.mp4", mtime=OLD - 2)
    make_video(inbox, "broken.mp4", mtime=OLD - 1)
    run_batch(
        inbox,
        config,
        DROP,
        FakeProcess(errors={"broken.mp4": ValueError("x")}),
        llm_ready=lambda: True,
    )
    make_video(inbox, "new.mp4")

    labels = dict(describe(inbox, config, DROP))

    assert labels["done.mp4"].startswith("fatto: 6 clip in done__")
    assert labels["broken.mp4"] == "da riprovare (1/3): ValueError: x"
    assert labels["new.mp4"] == "nuovo"


# --- CLI -----------------------------------------------------------------------------


@pytest.fixture
def cli_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """CLI con config del repo, Ollama "pronto" e `process_video` finto."""
    monkeypatch.setattr(cli, "get_settings", lambda: cli.Settings(config_dir=ROOT / "config"))
    monkeypatch.setattr(OllamaProvider, "is_ready", lambda self: True)
    monkeypatch.setattr(cli, "_pipeline_kwargs", lambda *a, **k: {})

    def fake_process_video(source: Path, out_dir: Path, **kwargs: object) -> list[Path]:
        out_dir.mkdir(parents=True, exist_ok=True)
        outputs = [out_dir / f"clip_{i:02d}.mp4" for i in range(int(kwargs["max_clips"]))]  # type: ignore[call-overload]
        for path in outputs:
            path.write_bytes(b"clip")
        (out_dir / "scores.json").write_text(json.dumps({"llm_used": True}))
        return outputs

    monkeypatch.setattr("clipper.processing.pipeline.process_video", fake_process_video)
    return tmp_path


def test_cli_batch_and_list(cli_env: Path) -> None:
    inbox = cli_env / "video"
    inbox.mkdir()
    make_video(inbox, "a.mp4")
    out = cli_env / "clips"
    runner = CliRunner()

    result = runner.invoke(cli.app, ["batch", str(inbox), "--out", str(out), "--max-clips", "2"])
    assert result.exit_code == 0, result.output
    assert "fatti 1" in result.output
    (video_dir,) = [p for p in out.iterdir() if p.is_dir()]
    assert sorted(p.name for p in video_dir.glob("*.mp4")) == ["clip_00.mp4", "clip_01.mp4"]

    listed = runner.invoke(cli.app, ["batch", str(inbox), "--out", str(out), "--list"])
    assert listed.exit_code == 0, listed.output
    assert "a.mp4: fatto: 2 clip" in listed.output


def test_cli_batch_rejects_missing_folder(cli_env: Path) -> None:
    result = CliRunner().invoke(cli.app, ["batch", str(cli_env / "nope")])
    assert result.exit_code != 0

from __future__ import annotations

import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest
import redis
import respx
from typer.testing import CliRunner

from clipper import cli, doctor
from clipper.doctor import DoctorCheck, format_report, libpq_dsn, run_checks
from clipper.settings import Settings

FILTERS_WITH_LIBASS = """Filters:
  T.. = Timeline support
 ... ass               V->V       Render ASS subtitles onto input video using the libass library.
 ... subtitles         V->V       Render text subtitles onto input video using the libass library.
 TSC scale             V->V       Scale the input video size and/or convert the image format.
"""
FILTERS_WITHOUT_LIBASS = """Filters:
 TSC scale             V->V       Scale the input video size and/or convert the image format.
"""


@pytest.fixture
def settings() -> Settings:
    return Settings(_env_file=None)  # type: ignore[call-arg]


def fake_ffmpeg(
    monkeypatch: pytest.MonkeyPatch, filters_output: str, *, installed: bool = True
) -> None:
    monkeypatch.setattr(doctor.shutil, "which", lambda b: f"/usr/bin/{b}" if installed else None)

    def run(args: Sequence[str], **_: Any) -> subprocess.CompletedProcess[str]:
        out = filters_output if "-filters" in args else f"{args[0]} version 7.1 Copyright\n..."
        return subprocess.CompletedProcess(list(args), 0, stdout=out, stderr="")

    monkeypatch.setattr(doctor.subprocess, "run", run)


def test_ffmpeg_ok_with_libass(monkeypatch: pytest.MonkeyPatch, settings: Settings) -> None:
    fake_ffmpeg(monkeypatch, FILTERS_WITH_LIBASS)
    result = doctor.check_ffmpeg(settings)
    assert result.ok
    assert "version 7.1" in result.detail


def test_ffmpeg_without_libass_fails(monkeypatch: pytest.MonkeyPatch, settings: Settings) -> None:
    fake_ffmpeg(monkeypatch, FILTERS_WITHOUT_LIBASS)
    result = doctor.check_ffmpeg(settings)
    assert not result.ok
    assert "libass" in result.detail


def test_ffmpeg_missing(monkeypatch: pytest.MonkeyPatch, settings: Settings) -> None:
    fake_ffmpeg(monkeypatch, FILTERS_WITH_LIBASS, installed=False)
    assert not doctor.check_ffmpeg(settings).ok
    assert not doctor.check_ffprobe(settings).ok


def test_ffmpeg_crash_is_reported(monkeypatch: pytest.MonkeyPatch, settings: Settings) -> None:
    monkeypatch.setattr(doctor.shutil, "which", lambda b: b)

    def boom(args: Sequence[str], **_: Any) -> subprocess.CompletedProcess[str]:
        raise subprocess.CalledProcessError(1, list(args))

    monkeypatch.setattr(doctor.subprocess, "run", boom)
    result = doctor.check_ffmpeg(settings)
    assert not result.ok
    assert "esecuzione fallita" in result.detail


def test_ffprobe_ok(monkeypatch: pytest.MonkeyPatch, settings: Settings) -> None:
    fake_ffmpeg(monkeypatch, FILTERS_WITH_LIBASS)
    assert doctor.check_ffprobe(settings).ok


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("postgresql+psycopg://u:p@h:5432/db", "postgresql://u:p@h:5432/db"),
        ("postgresql://u:p@h/db", "postgresql://u:p@h/db"),
    ],
)
def test_libpq_dsn(url: str, expected: str) -> None:
    assert libpq_dsn(url) == expected


class FakeConn:
    def __enter__(self) -> FakeConn:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def execute(self, _query: str) -> FakeConn:
        return self

    def fetchone(self) -> tuple[str]:
        return ("16.4",)


def test_postgres_ok(monkeypatch: pytest.MonkeyPatch, settings: Settings) -> None:
    seen: dict[str, Any] = {}

    def connect(dsn: str, **kwargs: Any) -> FakeConn:
        seen["dsn"] = dsn
        return FakeConn()

    monkeypatch.setattr(doctor.psycopg, "connect", connect)
    result = doctor.check_postgres(settings)
    assert result == DoctorCheck("postgres", True, "server 16.4")
    assert seen["dsn"].startswith("postgresql://")


def test_postgres_down(monkeypatch: pytest.MonkeyPatch, settings: Settings) -> None:
    def connect(dsn: str, **kwargs: Any) -> FakeConn:
        raise psycopg.OperationalError("connection refused\ndettagli")

    monkeypatch.setattr(doctor.psycopg, "connect", connect)
    result = doctor.check_postgres(settings)
    assert not result.ok
    assert result.detail == "connessione fallita: connection refused"


class FakeRedis:
    def __init__(self, fail: bool) -> None:
        self.fail = fail
        self.closed = False

    def ping(self) -> bool:
        if self.fail:
            raise redis.ConnectionError("refused")
        return True

    def info(self, _section: str) -> dict[str, str]:
        return {"redis_version": "7.4.0"}

    def close(self) -> None:
        self.closed = True


@pytest.mark.parametrize("fail", [False, True])
def test_redis(monkeypatch: pytest.MonkeyPatch, settings: Settings, fail: bool) -> None:
    client = FakeRedis(fail)
    monkeypatch.setattr(doctor.redis.Redis, "from_url", lambda *_a, **_k: client)
    result = doctor.check_redis(settings)
    assert result.ok is not fail
    assert client.closed
    if not fail:
        assert result.detail == "server 7.4.0"


@respx.mock
def test_minio_ok(settings: Settings) -> None:
    respx.get("http://localhost:9000/minio/health/live").respond(200)
    assert doctor.check_minio(settings).ok


@respx.mock
def test_minio_unhealthy(settings: Settings) -> None:
    respx.get("http://localhost:9000/minio/health/live").respond(503)
    result = doctor.check_minio(settings)
    assert not result.ok
    assert "503" in result.detail


@respx.mock
def test_minio_unreachable(settings: Settings) -> None:
    respx.get("http://localhost:9000/minio/health/live").mock(
        side_effect=httpx.ConnectError("refused")
    )
    assert not doctor.check_minio(settings).ok


@respx.mock
def test_ollama_ok(settings: Settings) -> None:
    respx.get("http://localhost:11434/api/version").respond(200, json={"version": "0.9.0"})
    result = doctor.check_ollama(settings)
    assert result == DoctorCheck("ollama", True, "versione 0.9.0")


@respx.mock
@pytest.mark.parametrize(
    "response",
    [httpx.Response(500), httpx.Response(200, text="not json")],
)
def test_ollama_bad_response(settings: Settings, response: httpx.Response) -> None:
    respx.get("http://localhost:11434/api/version").mock(return_value=response)
    assert not doctor.check_ollama(settings).ok


def test_default_checks_cover_required_services() -> None:
    names = {fn.__name__ for fn in doctor.DEFAULT_CHECKS}
    assert {
        "check_ffmpeg",
        "check_postgres",
        "check_redis",
        "check_minio",
        "check_ollama",
    } <= names


def test_report_lists_every_check_and_safety_flags(settings: Settings) -> None:
    results = run_checks(
        settings,
        [lambda s: DoctorCheck("a", True, "bene"), lambda s: DoctorCheck("bb", False, "male")],
    )
    report = format_report(results, settings)
    assert "[OK] a " in report
    assert "[KO] bb" in report
    assert "DRY_RUN=true" in report
    assert "KILL_SWITCH=on" in report
    assert "1/2 check superati, 1 falliti" in report


@pytest.mark.parametrize(("ok", "exit_code"), [(True, 0), (False, 1)])
def test_cli_doctor_exit_code(monkeypatch: pytest.MonkeyPatch, ok: bool, exit_code: int) -> None:
    monkeypatch.setattr(
        cli, "run_checks", lambda s: [DoctorCheck("x", True, ""), DoctorCheck("y", ok, "")]
    )
    result = CliRunner().invoke(cli.app, ["doctor"])
    assert result.exit_code == exit_code
    assert "clipper doctor" in result.output


def test_cli_doctor_json(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "run_checks", lambda s: [DoctorCheck("x", True, "d")])
    result = CliRunner().invoke(cli.app, ["doctor", "--json"])
    assert result.exit_code == 0
    assert '"name": "x"' in result.output


TAGS = "http://localhost:11434/api/tags"


@respx.mock
@pytest.mark.parametrize(
    ("model", "installed", "ok"),
    [
        ("qwen2.5:14b-instruct", ["qwen2.5:14b-instruct"], True),
        ("gemma3", ["gemma3:latest"], True),
        ("qwen2.5:14b-instruct", ["gemma3:270m"], False),
    ],
)
def test_ollama_model_installed(model: str, installed: list[str], ok: bool) -> None:
    respx.get(TAGS).respond(200, json={"models": [{"name": n} for n in installed]})
    settings = Settings(_env_file=None, ollama_model=model)  # type: ignore[call-arg]
    result = doctor.check_ollama_model(settings)
    assert result.ok is ok
    if not ok:
        assert f"ollama pull {model}" in result.detail


def test_ollama_model_from_repo_config() -> None:
    root = Path(__file__).resolve().parents[2]
    settings = Settings(_env_file=None, config_dir=root / "config")  # type: ignore[call-arg]
    assert doctor.configured_llm_model(settings) == "qwen3.6:35b-a3b-coding"


def test_ollama_model_missing_config(tmp_path: Path) -> None:
    settings = Settings(_env_file=None, config_dir=tmp_path)  # type: ignore[call-arg]
    assert not doctor.check_ollama_model(settings).ok


GPU_LINE = "NVIDIA GeForce RTX 5070, 18432 MiB, 580.97"


def fake_gpu(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, *, device: str, smi: bool, cuda: bool
) -> Settings:
    (tmp_path / "asr.yaml").write_text(f"device: {device}\n", encoding="utf-8")
    monkeypatch.setattr(doctor.shutil, "which", lambda b: b if smi else None)

    def run(args: Sequence[str], **_: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(list(args), 0, stdout=GPU_LINE + "\n", stderr="")

    monkeypatch.setattr(doctor.subprocess, "run", run)
    from clipper.processing import asr

    monkeypatch.setattr(asr, "cuda_available", lambda: cuda)
    return Settings(_env_file=None, config_dir=tmp_path)  # type: ignore[call-arg]


@pytest.mark.parametrize(
    ("device", "smi", "cuda", "ok", "text"),
    [
        ("auto", True, True, True, "CUDA ok"),
        ("auto", True, False, False, "cuDNN"),
        ("auto", False, False, True, "ASR su CPU"),
        ("cuda", False, False, False, "ASR su CPU"),
        ("cpu", True, False, True, "forzato su CPU"),
    ],
)
def test_gpu_check(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    device: str,
    smi: bool,
    cuda: bool,
    ok: bool,
    text: str,
) -> None:
    settings = fake_gpu(monkeypatch, tmp_path, device=device, smi=smi, cuda=cuda)
    result = doctor.check_gpu(settings)
    assert result.ok is ok
    assert text in result.detail
    if smi:
        assert "RTX 5070" in result.detail

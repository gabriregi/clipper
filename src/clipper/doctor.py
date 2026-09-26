"""`clipper doctor`: verifica che l'ambiente locale sia pronto.

Ogni check è una funzione `Settings -> DoctorCheck` che non solleva mai eccezioni:
un servizio irraggiungibile diventa un check fallito con il motivo nel dettaglio.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass

import httpx
import psycopg
import redis

from clipper.settings import Settings, load_yaml_config

LIBASS_FILTERS = ("ass", "subtitles")


@dataclass(frozen=True, slots=True)
class DoctorCheck:
    name: str
    ok: bool
    detail: str


CheckFn = Callable[[Settings], DoctorCheck]


def _first_line(text: str) -> str:
    return text.strip().splitlines()[0] if text.strip() else ""


def _run(args: Sequence[str], timeout_s: float) -> subprocess.CompletedProcess[str]:
    return subprocess.run(list(args), capture_output=True, text=True, timeout=timeout_s, check=True)


def check_ffmpeg(settings: Settings) -> DoctorCheck:
    name = "ffmpeg+libass"
    if shutil.which(settings.ffmpeg_bin) is None:
        return DoctorCheck(name, False, f"'{settings.ffmpeg_bin}' non trovato nel PATH")
    try:
        version = _run([settings.ffmpeg_bin, "-hide_banner", "-version"], settings.doctor_timeout_s)
        filters = _run([settings.ffmpeg_bin, "-hide_banner", "-filters"], settings.doctor_timeout_s)
    except (subprocess.SubprocessError, OSError) as exc:
        return DoctorCheck(name, False, f"esecuzione fallita: {exc}")
    available = {
        match.group(1)
        for line in filters.stdout.splitlines()
        if (match := re.match(r"^\s*\S+\s+(\w+)\s+\S+->\S+", line))
    }
    missing = [f for f in LIBASS_FILTERS if f not in available]
    if missing:
        return DoctorCheck(
            name, False, f"ffmpeg senza libass (filtri mancanti: {', '.join(missing)})"
        )
    return DoctorCheck(name, True, _first_line(version.stdout))


def check_ffprobe(settings: Settings) -> DoctorCheck:
    name = "ffprobe"
    if shutil.which(settings.ffprobe_bin) is None:
        return DoctorCheck(name, False, f"'{settings.ffprobe_bin}' non trovato nel PATH")
    try:
        out = _run([settings.ffprobe_bin, "-hide_banner", "-version"], settings.doctor_timeout_s)
    except (subprocess.SubprocessError, OSError) as exc:
        return DoctorCheck(name, False, f"esecuzione fallita: {exc}")
    return DoctorCheck(name, True, _first_line(out.stdout))


def libpq_dsn(database_url: str) -> str:
    """Converte un URL SQLAlchemy (`postgresql+psycopg://`) in un DSN libpq."""
    return re.sub(r"^postgresql\+\w+://", "postgresql://", database_url)


def check_postgres(settings: Settings) -> DoctorCheck:
    name = "postgres"
    try:
        with psycopg.connect(
            libpq_dsn(settings.database_url), connect_timeout=max(1, int(settings.doctor_timeout_s))
        ) as conn:
            row = conn.execute("SHOW server_version").fetchone()
    except psycopg.Error as exc:
        return DoctorCheck(name, False, f"connessione fallita: {_first_line(str(exc))}")
    version = row[0] if row else "?"
    return DoctorCheck(name, True, f"server {version}")


def check_redis(settings: Settings) -> DoctorCheck:
    name = "redis"
    client = redis.Redis.from_url(
        settings.redis_url,
        socket_timeout=settings.doctor_timeout_s,
        socket_connect_timeout=settings.doctor_timeout_s,
    )
    try:
        client.ping()
        info = client.info("server")
    except redis.RedisError as exc:
        return DoctorCheck(name, False, f"connessione fallita: {exc}")
    finally:
        client.close()
    return DoctorCheck(name, True, f"server {info.get('redis_version', '?')}")


def check_minio(settings: Settings) -> DoctorCheck:
    name = "minio"
    url = settings.s3_endpoint_url.rstrip("/") + "/minio/health/live"
    try:
        response = httpx.get(url, timeout=settings.doctor_timeout_s)
    except httpx.HTTPError as exc:
        return DoctorCheck(name, False, f"{url} irraggiungibile: {exc}")
    if response.status_code != httpx.codes.OK:
        return DoctorCheck(name, False, f"{url} ha risposto {response.status_code}")
    return DoctorCheck(name, True, f"live su {settings.s3_endpoint_url}")


def check_ollama(settings: Settings) -> DoctorCheck:
    name = "ollama"
    url = settings.ollama_url.rstrip("/") + "/api/version"
    try:
        response = httpx.get(url, timeout=settings.doctor_timeout_s)
        response.raise_for_status()
        version = response.json().get("version", "?")
    except (httpx.HTTPError, ValueError) as exc:
        return DoctorCheck(name, False, f"{url} non risponde correttamente: {exc}")
    return DoctorCheck(name, True, f"versione {version}")


def configured_llm_model(settings: Settings) -> str | None:
    if settings.ollama_model:
        return settings.ollama_model
    try:
        model = load_yaml_config("llm", settings.config_dir).get("model")
    except (OSError, ValueError):
        return None
    return str(model) if model else None


def check_ollama_model(settings: Settings) -> DoctorCheck:
    name = "ollama-model"
    model = configured_llm_model(settings)
    if model is None:
        return DoctorCheck(name, False, "nessun modello in OLLAMA_MODEL o config/llm.yaml")
    url = settings.ollama_url.rstrip("/") + "/api/tags"
    try:
        response = httpx.get(url, timeout=settings.doctor_timeout_s)
        response.raise_for_status()
        installed = {m.get("name") for m in response.json().get("models", [])}
    except (httpx.HTTPError, ValueError) as exc:
        return DoctorCheck(name, False, f"{url} non risponde correttamente: {exc}")
    # Ollama aggiunge ":latest" ai nomi senza tag.
    if model in installed or f"{model}:latest" in installed:
        return DoctorCheck(name, True, model)
    return DoctorCheck(name, False, f"{model} non installato: `ollama pull {model}`")


def _asr_device(settings: Settings) -> str:
    try:
        return str(load_yaml_config("asr", settings.config_dir).get("device", "auto"))
    except (OSError, ValueError):
        return "auto"


def check_gpu(settings: Settings) -> DoctorCheck:
    """GPU NVIDIA per ASR (e Ollama). Senza GPU è un KO solo se l'ASR la richiede."""
    name = "gpu"
    device = _asr_device(settings)
    required = device == "cuda"
    if shutil.which("nvidia-smi") is None:
        return DoctorCheck(name, not required, "nessuna GPU NVIDIA: ASR su CPU")
    try:
        out = _run(
            ["nvidia-smi", "--query-gpu=name,memory.total,driver_version",
             "--format=csv,noheader"],
            settings.doctor_timeout_s,
        )  # fmt: skip
    except (subprocess.SubprocessError, OSError) as exc:
        return DoctorCheck(name, not required, f"nvidia-smi fallito: {exc}")
    gpu = _first_line(out.stdout)
    if device == "cpu":
        return DoctorCheck(name, True, f"{gpu} (ASR forzato su CPU)")
    from clipper.processing.asr import cuda_available

    if not cuda_available():
        return DoctorCheck(
            name,
            False,
            f"{gpu}, ma CTranslate2 non vede CUDA: installa l'extra `asr` e cuBLAS/cuDNN "
            "(docs/SETUP-windows.md)",
        )
    return DoctorCheck(name, True, f"{gpu}, CUDA ok per l'ASR")


DEFAULT_CHECKS: tuple[CheckFn, ...] = (
    check_ffmpeg,
    check_ffprobe,
    check_postgres,
    check_redis,
    check_minio,
    check_ollama,
    check_ollama_model,
    check_gpu,
)


def run_checks(settings: Settings, checks: Sequence[CheckFn] = DEFAULT_CHECKS) -> list[DoctorCheck]:
    return [check(settings) for check in checks]


def format_report(results: Sequence[DoctorCheck], settings: Settings) -> str:
    width = max(len(r.name) for r in results)
    lines = ["clipper doctor", ""]
    lines += [f"  [{'OK' if r.ok else 'KO'}] {r.name:<{width}}  {r.detail}" for r in results]
    failed = sum(not r.ok for r in results)
    lines += [
        "",
        f"  DRY_RUN={str(settings.dry_run).lower()}  "
        f"KILL_SWITCH={'on' if settings.kill_switch else 'off'}",
        "",
        f"{len(results) - failed}/{len(results)} check superati"
        + ("" if failed == 0 else f", {failed} falliti"),
    ]
    return "\n".join(lines)

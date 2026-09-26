"""Il docker-compose.yml dichiara i servizi richiesti da `clipper doctor`."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]


def load_compose() -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    return data


def test_required_services_present() -> None:
    services = load_compose()["services"]
    assert services["postgres"]["image"] == "postgres:16"
    assert services["redis"]["image"] == "redis:7"
    assert services["minio"]["image"].startswith("minio/minio")
    assert services["ollama"]["image"].startswith("ollama/ollama")


def test_long_running_services_have_healthchecks() -> None:
    services = load_compose()["services"]
    for name in ("postgres", "redis", "minio", "ollama"):
        assert "healthcheck" in services[name], name


def test_ports_match_default_settings() -> None:
    services = load_compose()["services"]
    assert "5432:5432" in services["postgres"]["ports"]
    assert "6379:6379" in services["redis"]["ports"]
    assert "9000:9000" in services["minio"]["ports"]
    assert "11434:11434" in services["ollama"]["ports"]


def test_ollama_is_optional_profile() -> None:
    """Su Windows Ollama gira nativo: il container non deve partire di default."""
    assert load_compose()["services"]["ollama"]["profiles"] == ["ollama"]


def test_api_service_built_from_dockerfile_and_depends_on_its_services() -> None:
    api = load_compose()["services"]["api"]
    assert api["build"] == "."
    assert "8000:8000" in api["ports"]
    assert set(api["depends_on"]) == {"postgres", "redis"}


def test_dockerfile_exists() -> None:
    assert (ROOT / "Dockerfile").exists()


def test_bot_service_is_optional_and_builds_from_dockerfile() -> None:
    bot = load_compose()["services"]["bot"]
    assert bot["build"] == "."
    assert bot["profiles"] == ["bot"]
    assert set(bot["depends_on"]) == {"postgres", "redis"}

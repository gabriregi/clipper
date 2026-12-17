from __future__ import annotations

from pathlib import Path

import pytest

from clipper.settings import Settings


def test_safe_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DRY_RUN", raising=False)
    monkeypatch.delenv("KILL_SWITCH", raising=False)
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.dry_run is True
    assert settings.kill_switch is True


def test_env_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REDIS_URL", "redis://redis:6379/1")
    monkeypatch.setenv("DOCTOR_TIMEOUT_S", "0.5")
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.redis_url == "redis://redis:6379/1"
    assert settings.doctor_timeout_s == 0.5


def test_env_example_matches_settings() -> None:
    """Ogni chiave di Settings è documentata in .env.example."""
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    documented = {
        line.split("=", 1)[0]
        for line in (root / ".env.example").read_text(encoding="utf-8").splitlines()
        if line and not line.startswith("#")
    }
    # Percorsi con default dipendente dalla macchina: un valore vuoto copiato da .env.example
    # sarebbe pericoloso (CLIPPER_HOME="" metterebbe i token dentro il repo).
    fields = {name.upper() for name in Settings.model_fields} - {"CONFIG_DIR", "CLIPPER_HOME"}
    assert fields <= documented


def test_env_example_keeps_safe_defaults() -> None:
    from pathlib import Path

    text = (Path(__file__).resolve().parents[2] / ".env.example").read_text(encoding="utf-8")
    assert "DRY_RUN=true" in text
    assert "KILL_SWITCH=true" in text


def test_env_file_with_bom(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_bytes("\ufeffREDIS_URL=redis://bom:6379/0\n".encode())
    settings = Settings(_env_file=env)  # type: ignore[call-arg]
    assert settings.redis_url == "redis://bom:6379/0"

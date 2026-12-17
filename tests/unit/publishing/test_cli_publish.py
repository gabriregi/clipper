"""Comandi `clipper publish *` e `clipper auth instagram`, senza rete (AGENTS.md)."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
import respx
from typer.testing import CliRunner

from clipper import cli
from clipper.publishing import PublishQueue
from clipper.publishing.queue import QUEUE_NAME
from tests.unit.publishing.helpers import CONFIG, ROOT, make_video


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, object]:
    """Settings di prova: config del repo, home dei token temporanea, default sicuri."""
    state: dict[str, object] = {"dry_run": True, "kill_switch": True}

    def settings() -> cli.Settings:
        return cli.Settings(
            config_dir=ROOT / "config",
            clipper_home=tmp_path / "home",
            dry_run=bool(state["dry_run"]),
            kill_switch=bool(state["kill_switch"]),
        )

    monkeypatch.setattr(cli, "get_settings", settings)
    return state


def invoke(*args: str) -> tuple[int, str]:
    result = CliRunner().invoke(cli.app, list(args))
    return result.exit_code, result.output


def test_run_with_safe_defaults_only_plans(env: dict[str, object], tmp_path: Path) -> None:
    clips = tmp_path / "clips"
    make_video(clips, "a", 2)
    code, out = invoke("publish", "run", "--clips", str(clips))
    assert code == 0, out
    assert "modalità prova (DRY_RUN); 2 post nuovi in coda" in out
    assert "kill switch attivo" in out
    assert len(PublishQueue.load(clips / QUEUE_NAME).items) == 2

    code, out = invoke("publish", "status", "--clips", str(clips))
    assert code == 0, out
    assert "queued=2" in out
    assert "kill_switch=attivo" in out
    assert "a/clip_00.mp4" in out


def test_kill_switch_file_overrides_env(env: dict[str, object], tmp_path: Path) -> None:
    clips = tmp_path / "clips"
    assert invoke("publish", "kill-switch", "status", "--clips", str(clips))[1].strip() == "attivo"
    assert invoke("publish", "kill-switch", "off", "--clips", str(clips))[1].strip() == "disattivo"
    assert invoke("publish", "kill-switch", "status", "--clips", str(clips))[1].strip() == (
        "disattivo"
    )
    assert invoke("publish", "kill-switch", "on", "--clips", str(clips))[1].strip() == "attivo"
    code, _ = invoke("publish", "kill-switch", "boh", "--clips", str(clips))
    assert code != 0


def test_requeue_a_post_to_verify(env: dict[str, object], tmp_path: Path) -> None:
    from clipper.publishing import ItemStatus

    clips = tmp_path / "clips"
    make_video(clips, "a", 1)
    invoke("publish", "run", "--clips", str(clips))
    queue = PublishQueue.load(clips / QUEUE_NAME)
    [item] = queue.items.values()
    queue.update(item.key, status=ItemStatus.VERIFY, error="controlla")

    code, out = invoke("publish", "requeue", item.short_id, "--clips", str(clips))
    assert code == 0, out
    assert "di nuovo in coda" in out
    assert PublishQueue.load(clips / QUEUE_NAME).items[item.key].status is ItemStatus.QUEUED
    code, _ = invoke("publish", "requeue", "zzzz", "--clips", str(clips))
    assert code != 0


@respx.mock
def test_auth_instagram_saves_token_outside_the_repo(
    env: dict[str, object], tmp_path: Path
) -> None:
    respx.get(f"{CONFIG.instagram.base_url}/me").mock(
        return_value=httpx.Response(200, json={"user_id": "1784", "username": "fratm"})
    )
    code, out = invoke("auth", "instagram", "TOKEN")
    assert code == 0, out
    assert "collegato @fratm" in out
    saved = json.loads((tmp_path / "home" / "instagram.json").read_text())
    assert saved["access_token"] == "TOKEN"


@respx.mock
def test_auth_instagram_bad_token(env: dict[str, object], tmp_path: Path) -> None:
    respx.get(f"{CONFIG.instagram.base_url}/me").mock(
        return_value=httpx.Response(400, json={"error": {"message": "Invalid OAuth access token"}})
    )
    code, _ = invoke("auth", "instagram", "BAD")
    assert code == 1
    assert not (tmp_path / "home" / "instagram.json").exists()

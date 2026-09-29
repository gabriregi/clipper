"""`clipper process <file>` end-to-end, con faster-whisper vero (PLAN §13.4, WP-11)."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from clipper import cli

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def use_base_en_model(monkeypatch: pytest.MonkeyPatch) -> None:
    """base.en è già in cache (WP-08); il modello di produzione non lo è su questa macchina."""
    from dataclasses import replace

    from clipper.processing import asr as asr_module

    original = asr_module.ASRConfig.from_config

    def patched(
        config_dir: Path | None = None, *, has_cuda: bool | None = None
    ) -> asr_module.ASRConfig:
        return replace(
            original(config_dir, has_cuda=has_cuda), model="base.en", local_files_only=True
        )

    monkeypatch.setattr(asr_module.ASRConfig, "from_config", staticmethod(patched))


def test_process_produces_clips(fixtures_dir: Path, tmp_path: Path) -> None:
    pytest.importorskip("faster_whisper")
    out_dir = tmp_path / "out"
    result = CliRunner().invoke(
        cli.app,
        ["process", str(fixtures_dir / "speech.mp4"), "--out", str(out_dir), "--no-llm"],
    )
    assert result.exit_code == 0, result.output
    produced = [Path(line) for line in result.output.strip().splitlines()]
    assert produced
    for path in produced:
        assert path.exists()
        assert path.suffix == ".mp4"
        assert path.stat().st_size > 0
    assert (out_dir / "scores.json").exists()

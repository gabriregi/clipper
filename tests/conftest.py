"""Fixture condivise: i file generati da tests/fixtures/make_fixtures.py."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

GENERATED = Path(__file__).resolve().parent / "fixtures" / "generated"
REQUIRED = ("speech.wav", "speech.txt", "speech.mp4", "black_silence.mp4", "transcript.json")


@pytest.fixture(scope="session")
def fixtures_dir() -> Path:
    """Genera le fixture la prima volta; salta il test se mancano ffmpeg o un TTS offline."""
    if not all((GENERATED / name).exists() for name in REQUIRED):
        if shutil.which("ffmpeg") is None:
            pytest.skip("ffmpeg non disponibile per generare le fixture")
        from tests.fixtures import make_fixtures

        try:
            make_fixtures.main()
        except RuntimeError as exc:  # nessun TTS offline
            pytest.skip(str(exc))
    return GENERATED

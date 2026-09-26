"""Solo il rifiuto senza rights_confirmed: AGENTS.md vieta di usare yt-dlp per davvero nei
test, anche verso un video lecito."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from clipper.acquisition.ytdlp import (
    RightsNotConfirmedError,
    download_with_ytdlp,
    ensure_rights_confirmed,
)


def test_rejects_without_rights_confirmed() -> None:
    with pytest.raises(RightsNotConfirmedError, match="UCabc"):
        ensure_rights_confirmed("UCabc", False)


def test_allows_with_rights_confirmed() -> None:
    ensure_rights_confirmed("UCabc", True)  # non solleva


def test_download_gate_rejects_before_touching_yt_dlp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Il controllo avviene prima di importare yt_dlp: il pacchetto non serve nemmeno."""
    monkeypatch.setitem(sys.modules, "yt_dlp", None)  # un import fallirebbe rumorosamente
    with pytest.raises(RightsNotConfirmedError):
        download_with_ytdlp("UCabc", False, "https://example.com/watch?v=x", tmp_path)


def test_error_message_points_to_the_source() -> None:
    error = RightsNotConfirmedError("UCabc")
    assert "UCabc" in str(error)
    assert "rights_confirmed" in str(error)

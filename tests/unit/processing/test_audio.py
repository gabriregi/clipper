from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from clipper.processing.audio import extract_audio, extract_audio_cmd

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg non installato")


def test_cmd_matches_plan() -> None:
    cmd = extract_audio_cmd("ffmpeg", Path("src.mp4"), Path("a.wav"), sample_rate=16000, channels=1)
    assert cmd[0] == "ffmpeg"
    assert cmd[cmd.index("-vn") : cmd.index("-vn") + 5] == ["-vn", "-ac", "1", "-ar", "16000"]
    assert cmd[-1] == "a.wav"


def test_missing_source(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        extract_audio(
            "ffmpeg", tmp_path / "nope.mp4", tmp_path / "a.wav", sample_rate=16000, channels=1
        )


@needs_ffmpeg
def test_extracts_mono_16k(fixtures_dir: Path, tmp_path: Path) -> None:
    out = extract_audio(
        "ffmpeg",
        fixtures_dir / "speech.mp4",
        tmp_path / "x" / "vid.wav",
        sample_rate=16000,
        channels=1,
    )
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,sample_rate,channels",
         "-of", "csv=p=0", str(out)],
        capture_output=True, text=True, check=True,
    )  # fmt: skip
    assert probe.stdout.strip() == "audio,16000,1"


@needs_ffmpeg
def test_ffmpeg_error_is_reported(tmp_path: Path) -> None:
    bogus = tmp_path / "bogus.mp4"
    bogus.write_bytes(b"not a video")
    with pytest.raises(RuntimeError, match="ffmpeg ha fallito"):
        extract_audio("ffmpeg", bogus, tmp_path / "a.wav", sample_rate=16000, channels=1)

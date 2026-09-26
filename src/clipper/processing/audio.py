"""Estrazione audio con FFmpeg (PLAN §4b.1): mono, 16 kHz, PCM per l'ASR."""

from __future__ import annotations

import subprocess
from pathlib import Path


def extract_audio_cmd(
    ffmpeg_bin: str, src: Path, dst: Path, *, sample_rate: int, channels: int
) -> list[str]:
    return [
        ffmpeg_bin,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(src),
        "-vn",
        "-ac",
        str(channels),
        "-ar",
        str(sample_rate),
        "-c:a",
        "pcm_s16le",
        str(dst),
    ]


def extract_audio(
    ffmpeg_bin: str, src: Path, dst: Path, *, sample_rate: int, channels: int
) -> Path:
    if not src.exists():
        raise FileNotFoundError(src)
    dst.parent.mkdir(parents=True, exist_ok=True)
    cmd = extract_audio_cmd(ffmpeg_bin, src, dst, sample_rate=sample_rate, channels=channels)
    result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg ha fallito ({result.returncode}): {result.stderr.strip()}")
    return dst

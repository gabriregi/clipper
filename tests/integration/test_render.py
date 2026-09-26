"""Render vero con FFmpeg: risoluzione, fps, codec e loudness (PLAN §13.4, WP-11)."""

from __future__ import annotations

from pathlib import Path

import pytest

from clipper.contracts import Candidate
from clipper.processing.captions import BrandConfig, write_ass
from clipper.processing.render import (
    RenderConfig,
    measure_integrated_loudness,
    probe_video,
    render_clip,
)

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def rendered_clip(fixtures_dir: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    from dataclasses import replace

    from clipper.processing.asr import ASRConfig, FasterWhisperProvider

    out_dir = tmp_path_factory.mktemp("render")
    source = fixtures_dir / "speech.mp4"

    asr_config = replace(
        ASRConfig.from_config(ROOT / "config", has_cuda=False),
        model="base.en",
        local_files_only=True,
    )
    try:
        provider = FasterWhisperProvider(asr_config)
        provider._load()
    except Exception as exc:  # modello non in cache
        pytest.skip(f"modello ASR non disponibile offline: {exc}")
    transcript = provider.transcribe(fixtures_dir / "speech.wav", "en")

    candidate = Candidate(
        start_ms=0, end_ms=int(transcript.words[-1].end * 1000), text=transcript.text
    )
    ass_path = write_ass(
        transcript, candidate, BrandConfig.from_config(ROOT / "config"), out_dir / "clip.ass"
    )

    render_config = RenderConfig.from_config(ROOT / "config")
    output = out_dir / "clip.mp4"
    render_clip(
        "ffmpeg",
        source,
        output,
        start_s=0.0,
        end_s=candidate.end_ms / 1000,
        ass_path=ass_path,
        config=render_config,
    )
    return output


def test_output_is_9_16_at_30fps(rendered_clip: Path) -> None:
    info = probe_video("ffprobe", rendered_clip)
    assert (info["width"], info["height"]) == ("1080", "1920")
    assert info["r_frame_rate"] == "30/1"
    assert info["codec_name"] == "h264"
    assert info["audio_codec_name"] == "aac"


def test_output_is_normalized_to_target_loudness(rendered_clip: Path) -> None:
    lufs = measure_integrated_loudness("ffmpeg", rendered_clip)
    assert lufs == pytest.approx(-14, abs=1.0)


def test_output_duration_matches_the_trimmed_window(rendered_clip: Path) -> None:
    import subprocess

    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "csv=p=0",
            str(rendered_clip),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    duration = float(result.stdout.strip())
    assert duration == pytest.approx(20.2, abs=1.0)

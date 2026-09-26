from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from clipper.processing.render import (
    LoudnormConfig,
    RenderConfig,
    build_render_args,
    detect_video_encoder,
)

ROOT = Path(__file__).resolve().parents[3]


def config(**overrides: object) -> RenderConfig:
    data: dict[str, object] = {
        "fps": 30,
        "crf": 19,
        "audio_bitrate_k": 192,
        "loudnorm": LoudnormConfig(integrated=-14, true_peak=-1.5, lra=11),
        "encoder": "libx264",
    }
    return RenderConfig(**(data | overrides))  # type: ignore[arg-type]


def test_config_from_repo() -> None:
    c = RenderConfig.from_config(ROOT / "config")
    assert c.fps == 30
    assert c.loudnorm.integrated == -14
    assert c.encoder == "auto"


def test_loudnorm_filter_string() -> None:
    assert LoudnormConfig(-14, -1.5, 11).as_filter() == "loudnorm=I=-14:TP=-1.5:LRA=11"


def test_build_args_includes_crop_scale_and_loudnorm() -> None:
    args = build_render_args(
        "ffmpeg",
        Path("src.mp4"),
        Path("out.mp4"),
        start_s=1.5,
        end_s=31.5,
        ass_path=None,
        config=config(),
        encoder="libx264",
    )
    vf = args[args.index("-vf") + 1]
    af = args[args.index("-af") + 1]
    assert "crop=" in vf
    assert "scale=1080:1920" in vf
    assert af == "loudnorm=I=-14:TP=-1.5:LRA=11"
    assert "subtitles=" not in vf


def test_build_args_trims_the_requested_window() -> None:
    args = build_render_args(
        "ffmpeg", Path("s.mp4"), Path("o.mp4"), start_s=2.0, end_s=10.0, ass_path=None,
        config=config(), encoder="libx264",
    )  # fmt: skip
    assert args[args.index("-ss") + 1] == "2.000"
    assert args[args.index("-to") + 1] == "10.000"
    assert args.index("-ss") < args.index("-i")  # seek in input, non in output


def test_build_args_rejects_empty_window() -> None:
    with pytest.raises(ValueError, match="end_s"):
        build_render_args(
            "ffmpeg", Path("s.mp4"), Path("o.mp4"), start_s=10.0, end_s=10.0, ass_path=None,
            config=config(), encoder="libx264",
        )  # fmt: skip


def test_build_args_includes_subtitles_filter_when_ass_given(tmp_path: Path) -> None:
    ass = tmp_path / "clip.ass"
    args = build_render_args(
        "ffmpeg", Path("s.mp4"), Path("o.mp4"), start_s=0.0, end_s=5.0, ass_path=ass,
        config=config(), encoder="libx264",
    )  # fmt: skip
    vf = args[args.index("-vf") + 1]
    assert "subtitles=" in vf
    assert str(ass) in vf.replace("\\:", ":")  # confrontabile anche coi ':' escapati


def test_subtitles_path_with_colon_is_escaped() -> None:
    ass = Path("C:/videos/clip 01.ass")
    args = build_render_args(
        "ffmpeg", Path("s.mp4"), Path("o.mp4"), start_s=0.0, end_s=5.0, ass_path=ass,
        config=config(), encoder="libx264",
    )  # fmt: skip
    vf = args[args.index("-vf") + 1]
    assert r"C\:" in vf


@pytest.mark.parametrize(
    ("encoder", "video_args"),
    [
        ("libx264", ["-c:v", "libx264", "-crf", "19", "-preset", "medium"]),
        ("h264_nvenc", ["-c:v", "h264_nvenc", "-preset", "p5", "-cq", "19"]),
    ],
)
def test_encoder_specific_args(encoder: str, video_args: list[str]) -> None:
    args = build_render_args(
        "ffmpeg", Path("s.mp4"), Path("o.mp4"), start_s=0.0, end_s=5.0, ass_path=None,
        config=config(), encoder=encoder,
    )  # fmt: skip
    joined = " ".join(args)
    assert " ".join(video_args) in joined


def test_output_has_faststart_and_audio_settings() -> None:
    args = build_render_args(
        "ffmpeg", Path("s.mp4"), Path("o.mp4"), start_s=0.0, end_s=5.0, ass_path=None,
        config=config(audio_bitrate_k=128), encoder="libx264",
    )  # fmt: skip
    assert "+faststart" in args
    assert args[args.index("-b:a") + 1] == "128k"
    assert args[args.index("-r") + 1] == "30"
    assert args[-1] == "o.mp4"


def test_detect_encoder_auto_picks_nvenc_when_available() -> None:
    with patch("clipper.processing.render.subprocess.run") as run:
        run.return_value.stdout = " V..... h264_nvenc  NVIDIA NVENC H.264 encoder\n"
        assert detect_video_encoder("ffmpeg", "auto") == "h264_nvenc"


def test_detect_encoder_auto_falls_back_to_libx264() -> None:
    with patch("clipper.processing.render.subprocess.run") as run:
        run.return_value.stdout = " V..... libx264  libx264 H.264\n"
        assert detect_video_encoder("ffmpeg", "auto") == "libx264"


def test_detect_encoder_explicit_choice_is_trusted_without_probing() -> None:
    with patch("clipper.processing.render.subprocess.run") as run:
        assert detect_video_encoder("ffmpeg", "libx264") == "libx264"
        run.assert_not_called()


def test_detect_encoder_falls_back_if_ffmpeg_probe_fails() -> None:
    with patch("clipper.processing.render.subprocess.run", side_effect=OSError("no ffmpeg")):
        assert detect_video_encoder("ffmpeg", "auto") == "libx264"

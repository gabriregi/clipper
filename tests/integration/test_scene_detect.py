"""PySceneDetect vero, su un video sintetico con un cambio scena netto (nessun download)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def two_scene_video(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """3 s di rosso pieno seguiti da 3 s di blu pieno: un solo cambio scena netto a metà."""
    pytest.importorskip("scenedetect")
    out = tmp_path_factory.mktemp("scenes") / "two_scenes.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=red:s=320x240:r=10:d=3",
            "-f",
            "lavfi",
            "-i",
            "color=c=blue:s=320x240:r=10:d=3",
            "-filter_complex",
            "[0:v][1:v]concat=n=2:v=1:a=0",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            str(out),
        ],
        check=True,
        capture_output=True,
    )
    return out


def test_detects_the_single_cut(two_scene_video: Path) -> None:
    from clipper.processing.scene_detect import detect_scene_cuts

    cuts = detect_scene_cuts(two_scene_video)

    assert len(cuts) == 1
    assert cuts[0] == pytest.approx(3.0, abs=0.5)


def test_no_cuts_on_a_uniform_video(tmp_path: Path) -> None:
    pytest.importorskip("scenedetect")
    from clipper.processing.scene_detect import detect_scene_cuts

    flat = tmp_path / "flat.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=green:s=320x240:r=10:d=3",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            str(flat),
        ],
        check=True,
        capture_output=True,
    )
    assert detect_scene_cuts(flat) == []

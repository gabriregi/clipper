"""ADR 0017: selezione tra clip giudicate, durata per run, titolo in alto, reframe sul volto."""

from __future__ import annotations

import dataclasses
import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from typer.testing import CliRunner

from clipper import cli
from clipper.contracts import Candidate, Transcript, Word
from clipper.llm import FakeProvider
from clipper.processing.candidates import CandidateConfig
from clipper.processing.captions import BrandConfig, generate_ass, title_event, wrap_title
from clipper.processing.pipeline import with_duration
from clipper.processing.reframe import (
    Face,
    ReframeConfig,
    detect_face_center_x,
    ensure_model,
    face_center_x,
    load_detector,
    sample_times,
)
from clipper.processing.render import build_render_args, crop_filter
from clipper.processing.scoring import (
    ClipJudgement,
    ScoringConfig,
    score_candidates,
    select_non_overlapping,
)

ROOT = Path(__file__).resolve().parents[3]
SCORING = ScoringConfig.from_config(ROOT / "config")
BRAND = BrandConfig.from_config(ROOT / "config")
REFRAME = ReframeConfig.from_config(ROOT / "config")
needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg non installato")


def words(n: int) -> tuple[Word, ...]:
    out, t = [], 0.0
    for i in range(n):
        token = f"w{i}" + ("." if i % 10 == 9 else "")
        out.append(Word(word=token, start=t, end=t + 0.4, confidence=0.9))
        t += 0.45
    return tuple(out)


TRANSCRIPT = Transcript(source_video_id="vid", language="it", words=words(400))


def cand(start_s: float, end_s: float, text: str = "x") -> Candidate:
    return Candidate(start_ms=round(start_s * 1000), end_ms=round(end_s * 1000), text=text)


def judgement(score: int, title: str = "Titolo") -> ClipJudgement:
    return ClipJudgement(
        hook_strength=score,
        standalone_coherence=score,
        emotional_peak=score,
        payoff=score,
        virality=score,
        reason="r",
        hook_text=title,
    )


# --- selezione ------------------------------------------------------------------


def test_unjudged_clips_are_never_selected_when_llm_is_used() -> None:
    """Il bug del primo test reale: 4 clip su 5 passavano la soglia con lo score del
    pre-filtro, che non è confrontabile con quello combinato."""
    pool = [cand(0, 30, "A"), cand(40, 70, "B"), cand(80, 110, "C")]
    fake = FakeProvider(lambda s, u, schema: judgement(90))
    ranked = score_candidates(pool, TRANSCRIPT, dataclasses.replace(SCORING, top_k=1), llm=fake)
    assert sum(r.judged for r in ranked) == 1
    chosen = select_non_overlapping(ranked, 5, min_score=60, judged_only=True)
    assert len(chosen) == 1
    assert chosen[0].judged


def test_small_overlap_is_tolerated_large_is_not() -> None:
    pool = [cand(0, 40, "A"), cand(38, 70, "B"), cand(30, 60, "C")]
    table = {"A": 90, "B": 85, "C": 80}
    fake = FakeProvider(lambda s, u, schema: judgement(next(v for k, v in table.items() if k in u)))
    config = dataclasses.replace(SCORING, max_overlap_iou=1.0)
    ranked = score_candidates(pool, TRANSCRIPT, config, llm=fake)
    chosen = select_non_overlapping(ranked, 3, max_overlap_s=3.0, judged_only=True)
    # B condivide 2 s con A (ammesso), C ne condivide 10 (scartata).
    assert [c.candidate.text for c in chosen] == ["A", "B"]
    strict = select_non_overlapping(ranked, 3, max_overlap_s=0.0, judged_only=True)
    assert [c.candidate.text for c in strict] == ["A"]


def test_min_gap_still_wins_over_overlap_tolerance() -> None:
    pool = [cand(0, 30, "A"), cand(32, 60, "B")]
    ranked = score_candidates(pool, TRANSCRIPT, SCORING)
    chosen = select_non_overlapping(ranked, 2, min_gap_s=5, max_overlap_s=3)
    assert len(chosen) == 1


# --- durata per run -------------------------------------------------------------


def test_with_duration_overrides_limits_and_preference() -> None:
    base = CandidateConfig(min_duration_s=25, max_duration_s=90, scene_snap_tolerance_s=1)
    c, s = with_duration(base, SCORING, 25, 35)
    assert (c.min_duration_s, c.max_duration_s) == (25, 35)
    assert (s.signals.preferred_min_s, s.signals.preferred_max_s) == (25, 35)
    assert with_duration(base, SCORING, None, None) == (base, SCORING)
    c2, _ = with_duration(base, SCORING, None, 40)
    assert (c2.min_duration_s, c2.max_duration_s) == (25, 40)


def test_with_duration_rejects_inverted_range() -> None:
    base = CandidateConfig(min_duration_s=25, max_duration_s=90, scene_snap_tolerance_s=1)
    with pytest.raises(ValueError, match="min_duration_s"):
        with_duration(base, SCORING, 40, 30)


def test_cli_exposes_new_options() -> None:
    result = CliRunner().invoke(cli.app, ["process", "--help"], env={"COLUMNS": "200"})
    for option in ("--min-duration", "--max-duration", "--no-reframe"):
        assert option in result.output


# --- titolo ---------------------------------------------------------------------


def test_wrap_title_cleans_and_wraps() -> None:
    lines = wrap_title('"Il segreto che nessuno ti dice 🔥 sulle clip virali"', 8, 18)
    assert lines == ["Il segreto che", "nessuno ti dice", "sulle clip"]
    assert all(len(line) <= 18 for line in lines)


def test_wrap_title_keeps_a_long_word_on_its_own_line() -> None:
    assert wrap_title("supercalifragilistichespiralidoso ok", 8, 10) == [
        "supercalifragilistichespiralidoso",
        "ok",
    ]
    assert wrap_title("  🔥🔥  ", 8, 10) == []


def test_title_event_is_clamped_to_clip_and_escaped() -> None:
    assert BRAND.title is not None
    event = title_event("Ciao {mondo}", BRAND.title, clip_duration_s=3.0)
    assert event is not None
    assert event.startswith("Dialogue: 1,0:00:00.00,0:00:03.00,Title,")
    assert r"\{mondo\}" in event
    assert r"\fad(" in event


def test_generate_ass_adds_title_style_and_event_only_with_a_title() -> None:
    clip = cand(0, 30)
    with_title = generate_ass(TRANSCRIPT, clip, BRAND, title="Guarda fino alla fine")
    without = generate_ass(TRANSCRIPT, clip, BRAND)
    assert "Style: Title," in with_title
    assert "Title,,0,0,0,," in with_title
    assert "Style: Title," not in without
    fields = _style_fields(with_title, "Title")
    assert fields[18] == "8"  # Alignment 8: in alto al centro
    assert int(fields[21]) == round(BRAND.title.margin_top_fraction * BRAND.canvas_height)  # type: ignore[union-attr]


def _style_fields(ass: str, name: str) -> list[str]:
    line = next(x for x in ass.splitlines() if x.startswith(f"Style: {name},"))
    return line.removeprefix("Style: ").split(",")


def test_title_outline_style_is_the_native_look() -> None:
    """ADR 0018: testo bianco, contorno nero e ombra, senza riquadro."""
    assert BRAND.title is not None
    assert BRAND.title.style == "outline"
    f = _style_fields(generate_ass(TRANSCRIPT, cand(0, 30), BRAND, title="Ciao"), "Title")
    assert f[15] == "1"  # BorderStyle 1: contorno
    assert f[3] == BRAND.title.color
    assert f[5] == BRAND.title.outline_color
    assert (int(f[16]), int(f[17])) == (BRAND.title.outline_width, BRAND.title.shadow)


def test_title_box_style_is_still_available() -> None:
    assert BRAND.title is not None
    brand = dataclasses.replace(BRAND, title=dataclasses.replace(BRAND.title, style="box"))
    f = _style_fields(generate_ass(TRANSCRIPT, cand(0, 30), brand, title="Ciao"), "Title")
    assert f[15] == "3"  # BorderStyle 3: riquadro opaco
    assert f[3] == BRAND.title.box_text_color
    assert f[5] == BRAND.title.box_color  # libass colora il riquadro con OutlineColour
    assert int(f[16]) == BRAND.title.box_padding


def test_unknown_title_style_is_rejected() -> None:
    assert BRAND.title is not None
    with pytest.raises(ValueError, match=r"title\.style"):
        dataclasses.replace(BRAND.title, style="neon")


def test_repo_fonts_dir_contains_the_configured_font() -> None:
    assert BRAND.fonts_dir is not None
    fonts = ROOT / BRAND.fonts_dir
    assert (fonts / "TikTokSans-ExtraBold.ttf").is_file()
    assert BRAND.font_name == "TikTok Sans ExtraBold"
    # Solo font nella cartella: libass prova ad aprire come font ogni file che trova.
    assert {p.suffix for p in fonts.iterdir() if p.is_file()} == {".ttf"}


def test_synthetic_bold_is_off_for_the_extrabold_font() -> None:
    ass = generate_ass(TRANSCRIPT, cand(0, 30), BRAND, title="Ciao")
    assert _style_fields(ass, "Default")[7] == "0"
    assert _style_fields(ass, "Title")[7] == "0"


def test_render_args_pass_the_fonts_dir(tmp_path: Path) -> None:
    from clipper.processing.render import LoudnormConfig, RenderConfig

    config = RenderConfig(
        fps=30, crf=28, audio_bitrate_k=128, loudnorm=LoudnormConfig(-14, -1.5, 11), encoder="x"
    )
    common: dict[str, Any] = {
        "start_s": 0,
        "end_s": 1,
        "ass_path": tmp_path / "c.ass",
        "config": config,
        "encoder": "libx264",
    }
    vf = build_render_args("ffmpeg", tmp_path / "i.mp4", tmp_path / "o.mp4", **common,
                           fonts_dir=tmp_path / "fonts")  # fmt: skip
    vf = vf[vf.index("-vf") + 1]
    assert ":fontsdir=" in vf
    assert str((tmp_path / "fonts").resolve()).replace(":", r"\:") in vf
    plain = build_render_args("ffmpeg", tmp_path / "i.mp4", tmp_path / "o.mp4", **common)
    assert "fontsdir" not in plain[plain.index("-vf") + 1]


@needs_ffmpeg
def test_libass_really_uses_the_repo_font(tmp_path: Path) -> None:
    """Con la cartella del repo il testo esce diverso che con una cartella vuota: vuol dire che
    libass ha preso TikTok Sans e non un font di sistema di ripiego."""
    assert BRAND.fonts_dir is not None
    ass = tmp_path / "t.ass"
    ass.write_text(generate_ass(TRANSCRIPT, cand(0, 5), BRAND, title="Titolo di prova"), "utf-8")
    empty = tmp_path / "empty"
    empty.mkdir()

    def frame(fonts: Path) -> bytes:
        vf = f"subtitles={ass.as_posix()}:fontsdir={fonts.resolve().as_posix()}"
        return subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
             "color=c=gray:s=1080x1920:d=1", "-vf", vf, "-frames:v", "1",
             "-f", "rawvideo", "-pix_fmt", "gray", "-"],
            check=True, capture_output=True,
        ).stdout  # fmt: skip

    assert frame(ROOT / BRAND.fonts_dir) != frame(empty)


def test_title_can_be_disabled() -> None:
    assert BRAND.title is not None
    brand = dataclasses.replace(BRAND, title=dataclasses.replace(BRAND.title, enabled=False))
    assert "Style: Title," not in generate_ass(TRANSCRIPT, cand(0, 30), brand, title="X")


def test_ranking_carries_the_llm_title() -> None:
    fake = FakeProvider(lambda s, u, schema: judgement(80, "  Non ci crederai  "))
    [item] = score_candidates([cand(0, 30)], TRANSCRIPT, SCORING, llm=fake)
    assert item.title == "Non ci crederai"


# --- reframe --------------------------------------------------------------------


def test_sample_times_stay_inside_the_clip() -> None:
    times = sample_times(10.0, 13.0, fps=2)
    assert times == [10.25, 10.75, 11.25, 11.75, 12.25, 12.75]
    assert sample_times(5.0, 5.1, fps=2) == []  # clip più corta di un intervallo


def test_face_center_uses_largest_face_and_median() -> None:
    small_left = Face(center_x=0.1, area=0.01, score=0.9)
    frames = [
        [small_left, Face(center_x=0.70, area=0.10, score=0.9)],
        [Face(center_x=0.72, area=0.10, score=0.9)],
        [Face(center_x=0.95, area=0.10, score=0.9)],  # un frame anomalo non sposta la mediana
        [],
    ]
    assert face_center_x(frames, min_detection_ratio=0.5) == pytest.approx(0.72)


def test_face_center_needs_enough_detections() -> None:
    frames: list[list[Face]] = [[Face(0.7, 0.1, 0.9)], [], [], []]
    assert face_center_x(frames, min_detection_ratio=0.3) is None
    assert face_center_x([], min_detection_ratio=0.3) is None


def test_crop_filter_default_is_the_old_centre_crop() -> None:
    assert crop_filter(None) == crop_filter()
    assert "x='(iw-min(iw,ih*9/16))/2'" in crop_filter(None)
    assert "x='max(0,min(iw-ow,0.7500*iw-ow/2))'" in crop_filter(0.75)
    with pytest.raises(ValueError, match="center_x"):
        crop_filter(1.5)


def test_render_args_use_the_face_crop(tmp_path: Path) -> None:
    from clipper.processing.render import LoudnormConfig, RenderConfig

    config = RenderConfig(
        fps=30, crf=28, audio_bitrate_k=128, loudnorm=LoudnormConfig(-14, -1.5, 11), encoder="x"
    )
    args = build_render_args(
        "ffmpeg",
        tmp_path / "in.mp4",
        tmp_path / "out.mp4",
        start_s=0,
        end_s=1,
        ass_path=None,
        config=config,
        encoder="libx264",
        crop_center_x=0.2,
    )
    assert "0.2000*iw" in args[args.index("-vf") + 1]


def _mean_rgb(graph: str) -> tuple[float, float, float]:
    """Colore medio del primo frame del filtergraph, letto come RGB grezzo da ffmpeg."""
    raw = subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-filter_complex", graph,
         "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
        check=True, capture_output=True,
    ).stdout  # fmt: skip
    n = len(raw) // 3
    return (sum(raw[0::3]) / n, sum(raw[1::3]) / n, sum(raw[2::3]) / n)


@needs_ffmpeg
@pytest.mark.parametrize(("center_x", "dominant"), [(0.05, 0), (0.95, 2)])
def test_face_crop_really_moves_the_window(center_x: float, dominant: int) -> None:
    """Sorgente 16:9 metà rossa e metà blu: centrando a sinistra si vede rosso, a destra blu."""
    graph = (
        "color=red:s=960x1080:d=1[l];color=blue:s=960x1080:d=1[r];[l][r]hstack,"
        f"{crop_filter(center_x)},scale=270:480"
    )
    rgb = _mean_rgb(graph)
    assert rgb[dominant] > 200
    assert rgb[2 - dominant] < 30


def test_ensure_model_downloads_once(tmp_path: Path) -> None:
    config = dataclasses.replace(REFRAME, model_path=tmp_path / "m" / "yunet.onnx")
    with respx.mock:
        route = respx.get(config.model_url).mock(
            return_value=httpx.Response(200, content=b"\x08\x07ONNXBYTES")
        )
        with httpx.Client() as client:
            first = ensure_model(config, client)
            second = ensure_model(config, client)
    assert first == second == config.model_path
    assert config.model_path.read_bytes() == b"\x08\x07ONNXBYTES"
    assert route.call_count == 1


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, content=b"<html>not found</html>"),
        httpx.Response(200, content=b'{"message": "access denied"}'),
        httpx.Response(404, content=b"nope"),
    ],
)
def test_ensure_model_rejects_error_pages(tmp_path: Path, response: httpx.Response) -> None:
    config = dataclasses.replace(REFRAME, model_path=tmp_path / "yunet.onnx")
    with respx.mock:
        respx.get(config.model_url).mock(return_value=response)
        with httpx.Client() as client:
            assert ensure_model(config, client) is None
    assert not config.model_path.exists()


def test_load_detector_disabled_returns_none() -> None:
    assert load_detector(dataclasses.replace(REFRAME, enabled=False)) is None


@needs_ffmpeg
def test_detect_face_center_reads_frames_from_the_window(tmp_path: Path) -> None:
    pytest.importorskip("cv2")
    video = tmp_path / "v.mp4"
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
         "testsrc2=s=640x360:d=6:r=10", "-pix_fmt", "yuv420p", str(video)],
        check=True,
    )  # fmt: skip
    seen: list[Any] = []

    def fake_detector(frame: Any) -> list[Face]:
        seen.append(frame.shape)
        return [Face(center_x=0.8, area=0.1, score=0.99)]

    config = dataclasses.replace(REFRAME, sample_fps=2)
    assert detect_face_center_x(video, 1.0, 3.0, fake_detector, config) == pytest.approx(0.8)
    assert len(seen) == 4
    assert seen[0][:2] == (360, 640)


@needs_ffmpeg
def test_process_video_uses_face_crop_and_title(fixtures_dir: Path, tmp_path: Path) -> None:
    pytest.importorskip("cv2")
    from pydantic import BaseModel

    from clipper.processing.asr import ASRConfig
    from clipper.processing.pipeline import process_video
    from clipper.processing.render import LoudnormConfig, RenderConfig
    from clipper.processing.scoring import BoundaryChoice
    from tests.unit.processing.test_pipeline import StubASR

    def respond(system: str, user: str, schema: type[BaseModel]) -> BaseModel:
        if schema is BoundaryChoice:
            return BoundaryChoice(start_sentence=1, end_sentence=1, reason="corta")
        return judgement(80, "Titolo dal modello")

    outputs = process_video(
        fixtures_dir / "speech.mp4",
        tmp_path,
        ffmpeg_bin="ffmpeg",
        asr_config=ASRConfig.from_config(ROOT / "config", has_cuda=False),
        candidate_config=CandidateConfig(15, 60, 1.0),
        scoring_config=SCORING,
        brand=BRAND,
        render_config=RenderConfig(30, 28, 128, LoudnormConfig(-14, -1.5, 11), "libx264"),
        # ~18 s di parlato: la clip deve cadere dentro il video di fixture (~20 s).
        asr_provider=StubASR(
            text=" ".join(f"Frase numero {i} abbastanza breve." for i in range(8))
        ),
        llm=FakeProvider(respond),
        reframe_config=REFRAME,
        face_detector=lambda frame: [Face(center_x=0.3, area=0.1, score=0.9)],
        max_clips=1,
    )
    assert len(outputs) == 1
    report = json.loads((tmp_path / "scores.json").read_text("utf-8"))
    selected = report["selected"][0]
    assert selected["crop_center_x"] == pytest.approx(0.3)
    assert selected["title"] == "Titolo dal modello"
    assert "Titolo dal modello" in (tmp_path / "clip_00.ass").read_text("utf-8")


def test_title_can_stay_for_the_whole_clip() -> None:
    import dataclasses

    from clipper.processing.captions import title_event

    assert BRAND.title is not None
    whole = dataclasses.replace(BRAND.title, duration_s=None)
    event = title_event("I built a desk", whole, clip_duration_s=27.5)
    assert event is not None
    assert ",0:00:00.00,0:00:27.50,Title," in event
    five = dataclasses.replace(BRAND.title, duration_s=5.0)
    assert ",0:00:05.00,Title," in (title_event("I built a desk", five, 27.5) or "")

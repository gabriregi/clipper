"""`process_video` con un ASR finto: verifica l'orchestrazione, non faster-whisper (WP-08)."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from clipper.contracts import Transcript, Word
from clipper.processing.asr import ASRConfig
from clipper.processing.candidates import CandidateConfig
from clipper.processing.captions import BrandConfig
from clipper.processing.pipeline import process_video
from clipper.processing.render import LoudnormConfig, RenderConfig
from clipper.processing.scoring import ScoringConfig

ROOT = Path(__file__).resolve().parents[3]
needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg non installato")


def words_from_text(text: str, word_dur: float = 0.4, gap: float = 0.05) -> tuple[Word, ...]:
    words = []
    t = 0.0
    for token in text.split():
        words.append(Word(word=token, start=t, end=t + word_dur, confidence=0.95))
        t += word_dur + gap
    return tuple(words)


LONG_TEXT = " ".join(
    f"This is sentence number {i} and it keeps going on for a while." for i in range(1, 20)
)


class StubASR:
    """Restituisce sempre lo stesso transcript sintetico, qualunque sia l'audio."""

    def __init__(self, text: str = LONG_TEXT) -> None:
        self.calls: list[Path] = []
        self._text = text

    def transcribe(self, audio_path: Path, language: str | None) -> Transcript:
        self.calls.append(audio_path)
        return Transcript(
            source_video_id=audio_path.stem, language=language, words=words_from_text(self._text)
        )


def asr_config() -> ASRConfig:
    return ASRConfig.from_config(ROOT / "config", has_cuda=False)


def render_config(**overrides: object) -> RenderConfig:
    data: dict[str, object] = {
        "fps": 30,
        "crf": 28,  # più veloce nei test
        "audio_bitrate_k": 128,
        "loudnorm": LoudnormConfig(integrated=-14, true_peak=-1.5, lra=11),
        "encoder": "libx264",
    }
    return RenderConfig(**(data | overrides))  # type: ignore[arg-type]


@needs_ffmpeg
def test_process_video_renders_up_to_max_clips(fixtures_dir: Path, tmp_path: Path) -> None:
    stub = StubASR()
    outputs = process_video(
        fixtures_dir / "speech.mp4",
        tmp_path,
        ffmpeg_bin="ffmpeg",
        asr_config=asr_config(),
        candidate_config=CandidateConfig.from_config(ROOT / "config"),
        scoring_config=ScoringConfig.from_config(ROOT / "config"),
        brand=BrandConfig.from_config(ROOT / "config"),
        render_config=render_config(),
        asr_provider=stub,
        max_clips=2,
    )
    assert len(outputs) == 2
    assert all(p.exists() and p.stat().st_size > 0 for p in outputs)
    assert stub.calls == [tmp_path / "audio.wav"]  # trascritto una volta sola


@needs_ffmpeg
def test_process_video_picks_non_overlapping_clips_and_writes_report(
    fixtures_dir: Path, tmp_path: Path
) -> None:
    """WP-10: le clip rese non si sovrappongono e `scores.json` spiega la scelta."""
    import json

    from pydantic import BaseModel

    from clipper.llm import FakeProvider
    from clipper.processing.scoring import BoundaryChoice, ClipJudgement

    def respond(system: str, user: str, schema: type[BaseModel]) -> BaseModel:
        if schema is BoundaryChoice:  # rifinitura: una sola frase, troppo corta → scartata
            return BoundaryChoice(start_sentence=1, end_sentence=1, reason="corta")
        return ClipJudgement(
            hook_strength=70,
            standalone_coherence=70,
            emotional_peak=70,
            payoff=70,
            virality=70,
            reason="ok",
            hook_text="Titolo di prova",
        )

    fake = FakeProvider(respond)
    outputs = process_video(
        fixtures_dir / "speech.mp4",
        tmp_path,
        ffmpeg_bin="ffmpeg",
        asr_config=asr_config(),
        candidate_config=CandidateConfig.from_config(ROOT / "config"),
        scoring_config=ScoringConfig.from_config(ROOT / "config"),
        brand=BrandConfig.from_config(ROOT / "config"),
        render_config=render_config(),
        asr_provider=StubASR(),
        llm=fake,
        max_clips=3,
    )
    report = json.loads((tmp_path / "scores.json").read_text("utf-8"))
    assert report["llm_used"] is True
    selected = report["selected"]
    assert [s["output"] for s in selected] == [p.name for p in outputs]
    for i, a in enumerate(selected):
        for b in selected[i + 1 :]:
            assert a["end_s"] <= b["start_s"] or b["end_s"] <= a["start_s"]


@needs_ffmpeg
def test_process_video_produces_matching_ass_files(fixtures_dir: Path, tmp_path: Path) -> None:
    outputs = process_video(
        fixtures_dir / "speech.mp4",
        tmp_path,
        ffmpeg_bin="ffmpeg",
        asr_config=asr_config(),
        candidate_config=CandidateConfig.from_config(ROOT / "config"),
        scoring_config=ScoringConfig.from_config(ROOT / "config"),
        brand=BrandConfig.from_config(ROOT / "config"),
        render_config=render_config(),
        asr_provider=StubASR(),
        max_clips=1,
    )
    assert outputs
    assert (tmp_path / "clip_00.ass").exists()


@needs_ffmpeg
def test_no_candidates_yields_no_outputs(fixtures_dir: Path, tmp_path: Path) -> None:
    """Transcript troppo corto per il minimo configurato: nessuna clip, nessun crash."""
    outputs = process_video(
        fixtures_dir / "speech.mp4",
        tmp_path,
        ffmpeg_bin="ffmpeg",
        asr_config=asr_config(),
        candidate_config=CandidateConfig.from_config(ROOT / "config"),
        scoring_config=ScoringConfig.from_config(ROOT / "config"),
        brand=BrandConfig.from_config(ROOT / "config"),
        render_config=render_config(),
        asr_provider=StubASR(text="just a few words here"),
        max_clips=3,
    )
    assert outputs == []

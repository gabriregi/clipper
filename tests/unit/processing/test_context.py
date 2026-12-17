"""Riassunto del video intero come contesto per giudice, tagli e post (ADR 0023).

Il caso è quello reale di test_mio5: un video in cui il creator costruisce una scrivania
che ricarica il telefono; le clip partivano da "it" e "the desk" senza dire cosa fossero.
"""

from __future__ import annotations

import dataclasses
import json
import shutil
from pathlib import Path

import pytest
from pydantic import BaseModel

from clipper.contracts import Candidate, Transcript, Word
from clipper.llm import FakeProvider, LLMUnavailableError
from clipper.processing.scoring import (
    ClipJudgement,
    RankedClip,
    ScoringConfig,
    select_non_overlapping,
)
from clipper.processing.scoring.context import (
    ContextConfig,
    VideoSummary,
    context_line,
    summarize_video,
)
from clipper.processing.scoring.judge import judge_prompt
from clipper.processing.scoring.ranking import make_ranked
from clipper.processing.scoring.refine import Sentence, refine_prompt
from clipper.processing.scoring.signals import SignalContext

ROOT = Path(__file__).resolve().parents[3]
CONFIG = ScoringConfig.from_config(ROOT / "config")
SUMMARY = VideoSummary(
    subject="a desk that wirelessly charges your phone anywhere, built by the creator",
    summary="Apple canceled AirPower, so he builds a desk-sized version. It works but has "
    "problems.",
)
CONTEXT = context_line(SUMMARY)


def transcript(text: str, language: str = "en") -> Transcript:
    words = tuple(
        Word(word=w, start=i * 0.4, end=i * 0.4 + 0.3, confidence=0.9)
        for i, w in enumerate(text.split())
    )
    return Transcript(source_video_id="v", language=language, words=words)


def test_config_from_repo() -> None:
    assert CONFIG.context.enabled
    assert CONFIG.min_coherence == 60
    weights = CONFIG.final_weights
    assert weights["coherence_score"] >= weights["hook_score"]


def test_context_line() -> None:
    assert CONTEXT.startswith("a desk that wirelessly charges")
    assert "Apple canceled AirPower" in CONTEXT
    assert context_line(None) == ""


def test_summary_prompt_uses_start_of_long_transcripts() -> None:
    fake = FakeProvider(script=[SUMMARY])
    text = "premise " * 50 + "ending " * 50
    summary = summarize_video(fake, transcript(text), ContextConfig(True, 200))
    assert summary == SUMMARY
    [call] = fake.calls
    assert call.schema is VideoSummary
    assert "premise" in call.user
    assert "ending" not in call.user
    assert "(solo l'inizio)" in call.user
    assert "Scrivi in English." in call.system


def test_judge_and_refine_prompts_carry_the_context() -> None:
    candidate = Candidate(start_ms=0, end_ms=26_000, text="Press it and the desk lights up.")
    prompt = judge_prompt(candidate, 4000, "en", CONTEXT)
    assert prompt.startswith("Il video intero da cui viene il segmento")
    assert "a desk that wirelessly charges" in prompt
    assert "Il video intero" not in judge_prompt(candidate, 4000, "en")

    window = [Sentence(0, 1, 0.0, 2.0, "Press it.")]
    assert "a desk that wirelessly charges" in refine_prompt(window, 4000, CONTEXT)
    assert "Il video intero" not in refine_prompt(window, 4000)


def judged(start_s: int, score: int, coherence: int) -> RankedClip:
    tr = transcript("word " * 200)
    cand = Candidate(start_ms=start_s * 1000, end_ms=(start_s + 26) * 1000, text="x")
    verdict = ClipJudgement(
        hook_strength=score,
        standalone_coherence=coherence,
        emotional_peak=score,
        payoff=score,
        virality=score,
        reason="r",
        hook_text="I built a desk that charges anything",
    )
    ctx = SignalContext.build(tr, None, CONFIG.signals)
    return make_ranked(tr, cand, ctx, CONFIG, verdict)


def test_min_coherence_drops_clips_that_need_the_rest_of_the_video() -> None:
    # clip_04 di test_mio5: buon gancio, coerenza 40 ("Two hours later. It works…").
    strong_but_confusing = judged(0, 85, 40)
    clear = judged(60, 70, 75)
    ranked = sorted([strong_but_confusing, clear], key=lambda r: -r.clip.score)
    chosen = select_non_overlapping(ranked, 5, min_score=60, min_coherence=60, judged_only=True)
    assert [c.clip.sub_scores.coherence_score for c in chosen] == [75]
    everything = select_non_overlapping(ranked, 5, min_score=0, judged_only=True)
    assert len(everything) == 2


# --- pipeline -----------------------------------------------------------------------


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg non installato")
def test_process_video_summarizes_once_and_shares_context(
    fixtures_dir: Path, tmp_path: Path
) -> None:
    from clipper.metadata import MetadataConfig, PostDraft
    from clipper.processing.asr import ASRConfig
    from clipper.processing.candidates import CandidateConfig
    from clipper.processing.captions import BrandConfig
    from clipper.processing.pipeline import process_video
    from clipper.processing.render import LoudnormConfig, RenderConfig
    from clipper.processing.scoring import BoundaryChoice
    from tests.unit.processing.test_pipeline import StubASR

    def respond(system: str, user: str, schema: type[BaseModel]) -> BaseModel:
        if schema is VideoSummary:
            return SUMMARY
        if schema is BoundaryChoice:
            return BoundaryChoice(start_sentence=1, end_sentence=1, reason="corta")
        if schema is PostDraft:
            return PostDraft(
                youtube_title="I built a desk that charges your phone anywhere",
                youtube_caption="Apple canceled AirPower, so I built a desk-sized version.",
                tiktok_caption="Would you want a desk like this?",
                instagram_caption="A desk that charges your phone anywhere you put it.",
                hashtags_broad=["#tech"],
                hashtags_niche=["#airpower"],
                claims=["the creator built a desk that charges your phone"],
                hook_variants=["Apple canceled it, so I built it"],
            )
        return ClipJudgement(
            hook_strength=80,
            standalone_coherence=80,
            emotional_peak=80,
            payoff=80,
            virality=80,
            reason="ok",
            hook_text="I built a desk that charges anything",
        )

    fake = FakeProvider(respond)
    outputs = process_video(
        fixtures_dir / "speech.mp4",
        tmp_path,
        ffmpeg_bin="ffmpeg",
        asr_config=ASRConfig.from_config(ROOT / "config", has_cuda=False),
        candidate_config=CandidateConfig(15, 60, 1.0),
        scoring_config=CONFIG,
        brand=BrandConfig.from_config(ROOT / "config"),
        render_config=RenderConfig(30, 28, 128, LoudnormConfig(-14, -1.5, 11), "libx264"),
        asr_provider=StubASR(
            text=" ".join(f"This is sentence number {i} about the desk." for i in range(8))
        ),
        llm=fake,
        metadata_config=MetadataConfig.from_config(ROOT / "config"),
        max_clips=1,
    )
    assert len(outputs) == 1
    summaries = [c for c in fake.calls if c.schema is VideoSummary]
    assert len(summaries) == 1
    others = [c for c in fake.calls if c.schema is not VideoSummary]
    assert others
    assert all("a desk that wirelessly charges" in c.user for c in others)
    report = json.loads((tmp_path / "scores.json").read_text("utf-8"))
    assert report["video_context"] == CONTEXT
    # La caption spiega la premessa: non è nel segmento ma nel riassunto, quindi passa.
    assert (tmp_path / "clip_00.post.json").exists()


def test_video_context_failure_is_not_fatal() -> None:
    from clipper.processing.pipeline import _video_context

    def down(system: str, user: str, schema: type[BaseModel]) -> BaseModel:
        raise LLMUnavailableError("ollama giù")

    assert _video_context(transcript("hello there"), CONFIG, FakeProvider(down)) == ""
    assert _video_context(transcript("hello there"), CONFIG, None) == ""
    disabled = dataclasses.replace(CONFIG, context=ContextConfig(False, 100))
    fake = FakeProvider(script=[SUMMARY])
    assert _video_context(transcript("hello there"), disabled, fake) == ""
    assert fake.calls == []

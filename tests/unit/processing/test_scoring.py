"""Scoring WP-10: segnali, selezione e combinatore con `FakeProvider` (nessuna rete)."""

from __future__ import annotations

import dataclasses
import json
import math
import re
import wave
from array import array
from pathlib import Path
from types import MappingProxyType
from typing import Any

import pytest
from pydantic import BaseModel

from clipper.contracts import Candidate, Transcript, Word
from clipper.llm import FakeProvider, LLMUnavailableError
from clipper.processing import pipeline
from clipper.processing.candidates import CandidateConfig
from clipper.processing.scoring import (
    ClipJudgement,
    ScoringConfig,
    SignalContext,
    diverse_top_k,
    iou,
    loudness_per_window,
    score_candidates,
    select_non_overlapping,
    write_report,
)
from clipper.processing.scoring.signals import duration_fit, scale, weighted_mean

ROOT = Path(__file__).resolve().parents[3]
CONFIG = ScoringConfig.from_config(ROOT / "config")
CANDIDATES = CandidateConfig(min_duration_s=15, max_duration_s=60, scene_snap_tolerance_s=1.0)


def words(text: str, *, start: float = 0.0, word_dur: float = 0.4, gap: float = 0.05) -> list[Word]:
    out, t = [], start
    for token in text.split():
        out.append(Word(word=token, start=t, end=t + word_dur, confidence=0.95))
        t += word_dur + gap
    return out


def transcript_of(ws: list[Word]) -> Transcript:
    return Transcript(source_video_id="vid", language="en", words=tuple(ws))


def cand(start_s: float, end_s: float, text: str = "testo") -> Candidate:
    return Candidate(start_ms=round(start_s * 1000), end_ms=round(end_s * 1000), text=text)


def with_config(**changes: Any) -> ScoringConfig:
    return dataclasses.replace(CONFIG, **changes)


def verdict(
    hook: int, coherence: int, peak: int, payoff: int, reason: str = "ok", virality: int = 50
) -> ClipJudgement:
    return ClipJudgement(
        hook_strength=hook,
        standalone_coherence=coherence,
        emotional_peak=peak,
        payoff=payoff,
        virality=virality,
        reason=reason,
        hook_text="titolo",
    )


def responder_by_text(table: dict[str, ClipJudgement]) -> Any:
    """Risponde in base al testo del candidato che compare nel prompt."""

    def respond(system: str, user: str, schema: type[BaseModel]) -> BaseModel:
        for key, value in table.items():
            if key in user:
                return value
        return verdict(50, 50, 50, 50, "default")

    return respond


# --- config ---------------------------------------------------------------------


def test_config_from_repo_is_valid() -> None:
    assert CONFIG.top_k > 0
    assert set(CONFIG.final_weights) <= {
        "hook_score",
        "coherence_score",
        "payoff",
        "emotional_peak",
        "trend_score",
        "audio_peak",
    }


def _raw_config() -> dict[str, Any]:
    import yaml

    data: dict[str, Any] = yaml.safe_load((ROOT / "config" / "scoring.yaml").read_text("utf-8"))
    return data


def test_unknown_weight_is_rejected() -> None:
    data = _raw_config()
    data["weights"]["virality"] = 1.0
    with pytest.raises(ValueError, match="sconosciuti"):
        ScoringConfig.from_dict(data)


def test_negative_weight_is_rejected() -> None:
    data = _raw_config()
    data["prefilter"]["weights"]["emphasis"] = -1
    with pytest.raises(ValueError, match=">= 0"):
        ScoringConfig.from_dict(data)


# --- segnali --------------------------------------------------------------------


def write_wav(path: Path, chunks: list[tuple[float, float]], rate: int = 16000) -> Path:
    """Chunk di (secondi, ampiezza 0–1) di sinusoide a 440 Hz, PCM 16 bit mono."""
    samples = array("h")
    for seconds, amplitude in chunks:
        for n in range(round(seconds * rate)):
            samples.append(round(amplitude * 32767 * math.sin(2 * math.pi * 440 * n / rate)))
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(samples.tobytes())
    return path


def test_loudness_per_window_measures_rms(tmp_path: Path) -> None:
    wav = write_wav(tmp_path / "a.wav", [(1.0, 0.0), (1.0, 0.5), (1.0, 1.0)])
    levels = loudness_per_window(wav, CONFIG.signals.audio)
    assert len(levels) == 3
    assert levels[0] == CONFIG.signals.audio.silence_floor_db
    # sinusoide di ampiezza A: RMS = A/√2 → 20·log10(0.5/√2) ≈ −9.03 dB, piena scala ≈ −3.01 dB
    assert levels[1] == pytest.approx(-9.03, abs=0.05)
    assert levels[2] == pytest.approx(-3.01, abs=0.05)


def test_loudness_rejects_non_16bit(tmp_path: Path) -> None:
    path = tmp_path / "8bit.wav"
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(1)
        wav.setframerate(8000)
        wav.writeframes(bytes(8000))
    with pytest.raises(ValueError, match="16 bit"):
        loudness_per_window(path, CONFIG.signals.audio)


def test_scale_saturates() -> None:
    assert scale(-10, 0, 10) == 0
    assert scale(5, 0, 10) == 50
    assert scale(99, 0, 10) == 100


def test_weighted_mean_ignores_missing_values() -> None:
    weights = {"a": 1.0, "b": 3.0}
    assert weighted_mean({"a": 40, "b": None}, weights) == 40
    assert weighted_mean({"a": 0, "b": 100}, weights) == 75
    assert weighted_mean({"a": None, "b": None}, weights) == 0


@pytest.mark.parametrize(
    ("duration", "expected"),
    [(30, 100), (20, 100), (45, 100), (10, 0), (15, 50), (90, 0), (67.5, 50)],
)
def test_duration_fit(duration: float, expected: float) -> None:
    assert duration_fit(duration, 20, 45) == pytest.approx(expected)


def test_emphasis_and_audio_peak_signals() -> None:
    calm = words("one two three four five six seven eight nine ten. " * 8)
    loud = words("what is this? no way! incredible! really? " * 6, start=calm[-1].end + 0.05)
    tr = transcript_of(calm + loud)
    split_s = loud[0].start
    total_s = math.ceil(loud[-1].end)
    # volume: −30 dB nella parte calma, −10 dB in quella enfatica
    levels = [-30.0 if s < split_s else -10.0 for s in range(total_s)]
    ctx = SignalContext.build(tr, levels, CONFIG.signals)

    calm_sig = ctx.signals(cand(0, split_s - 1))
    loud_sig = ctx.signals(cand(split_s, loud[-1].end))
    assert calm_sig.emphasis == 0
    assert loud_sig.emphasis == 100
    assert loud_sig.audio_peak is not None
    assert calm_sig.audio_peak is not None
    assert loud_sig.audio_peak > calm_sig.audio_peak


def test_audio_peak_is_none_without_audio() -> None:
    tr = transcript_of(words("hello there. " * 40))
    ctx = SignalContext.build(tr, None, CONFIG.signals)
    assert ctx.signals(cand(0, 20)).audio_peak is None


# --- selezione ------------------------------------------------------------------


def test_iou() -> None:
    assert iou(cand(0, 10), cand(0, 10)) == 1
    assert iou(cand(0, 10), cand(10, 20)) == 0
    assert iou(cand(0, 10), cand(5, 15)) == pytest.approx(5 / 15)


def test_diverse_top_k_skips_near_duplicates() -> None:
    ordered = [cand(0, 30), cand(0, 32), cand(40, 70), cand(1, 31), cand(80, 110)]
    chosen = diverse_top_k(ordered, k=3, max_overlap_iou=0.5)
    assert chosen == [cand(0, 30), cand(40, 70), cand(80, 110)]


def test_select_non_overlapping_never_overlaps_and_respects_gap() -> None:
    tr = transcript_of(words("a b c. " * 200))
    pool = [cand(s, s + 20) for s in range(0, 100, 5)]
    ranked = score_candidates(pool, tr, CONFIG)
    chosen = select_non_overlapping(ranked, max_clips=10, min_gap_s=3)
    for i, a in enumerate(chosen):
        for b in chosen[i + 1 :]:
            ca, cb = a.candidate, b.candidate
            assert ca.end_ms + 3000 <= cb.start_ms or cb.end_ms + 3000 <= ca.start_ms
    assert len(chosen) >= 2


def test_select_takes_best_first() -> None:
    tr = transcript_of(words("x. " * 300))
    pool = [cand(0, 30, "A"), cand(10, 40, "B"), cand(50, 80, "C")]
    fake = FakeProvider(
        responder_by_text(
            {
                "A": verdict(40, 40, 40, 40),
                "B": verdict(90, 90, 90, 90),
                "C": verdict(60, 60, 60, 60),
            }
        )
    )
    ranked = score_candidates(pool, tr, with_config(max_overlap_iou=1.0), llm=fake)
    chosen = select_non_overlapping(ranked, max_clips=3)
    # B è la migliore; A si sovrappone a B e resta fuori; C entra.
    assert [c.candidate.text for c in chosen] == ["B", "C"]


# --- combinatore + LLM (criteri di accettazione WP-10) --------------------------


def many_candidates(n: int) -> tuple[Transcript, list[Candidate]]:
    tr = transcript_of(words("parola. " * 2000))
    return tr, [cand(i * 30, i * 30 + 25, f"segmento-{i}") for i in range(n)]


def test_no_llm_calls_beyond_top_k() -> None:
    tr, pool = many_candidates(40)
    fake = FakeProvider(lambda s, u, schema: verdict(50, 50, 50, 50))
    ranked = score_candidates(pool, tr, with_config(top_k=7), llm=fake)
    assert len(fake.calls) == 7
    assert sum(r.judged for r in ranked) == 7
    assert len(ranked) == 40  # anche i non giudicati restano nel ranking


def test_ranking_is_deterministic() -> None:
    tr, pool = many_candidates(20)

    def responder(system: str, user: str, schema: type[BaseModel]) -> BaseModel:
        n = int(re.search(r"segmento-(\d+)", user).group(1))  # type: ignore[union-attr]
        return verdict((n * 37) % 100, (n * 11) % 100, 50, (n * 53) % 100)

    first = score_candidates(pool, tr, CONFIG, llm=FakeProvider(responder))
    second = score_candidates(pool, tr, CONFIG, llm=FakeProvider(responder))
    assert [r.clip.clip_id for r in first] == [r.clip.clip_id for r in second]
    assert [r.clip.score for r in first] == [r.clip.score for r in second]


def test_changing_weights_changes_order() -> None:
    tr = transcript_of(words("x. " * 300))
    pool = [cand(0, 30, "HOOK"), cand(40, 70, "PAYOFF")]
    table = {"HOOK": verdict(95, 50, 50, 5), "PAYOFF": verdict(5, 50, 50, 95)}

    def run(weights: dict[str, float]) -> list[str]:
        config = with_config(final_weights=MappingProxyType(weights))
        ranked = score_candidates(pool, tr, config, llm=FakeProvider(responder_by_text(table)))
        return [r.candidate.text for r in ranked]

    assert run({"hook_score": 1.0, "payoff": 0.1}) == ["HOOK", "PAYOFF"]
    assert run({"hook_score": 0.1, "payoff": 1.0}) == ["PAYOFF", "HOOK"]


def test_judged_candidates_rank_before_unjudged() -> None:
    tr, pool = many_candidates(10)
    fake = FakeProvider(lambda s, u, schema: verdict(1, 1, 1, 1))  # voti pessimi
    ranked = score_candidates(pool, tr, with_config(top_k=3), llm=fake)
    assert [r.judged for r in ranked[:3]] == [True, True, True]
    assert not any(r.judged for r in ranked[3:])


def test_sub_scores_are_filled_from_the_verdict() -> None:
    tr, pool = many_candidates(1)
    fake = FakeProvider(lambda s, u, schema: verdict(80, 70, 60, 50, "forte"))
    [item] = score_candidates(pool, tr, CONFIG, llm=fake)
    sub = item.clip.sub_scores
    assert (sub.hook_score, sub.coherence_score, sub.emotional_peak, sub.payoff) == (80, 70, 60, 50)
    assert item.reason == "forte"
    assert 0 <= item.clip.score <= 100


def test_invalid_llm_output_leaves_candidate_unjudged() -> None:
    tr, pool = many_candidates(3)
    # Il primo candidato riceve solo risposte invalide (1 + 2 retry), gli altri una valida.
    fake = FakeProvider(
        script=['{"hook_strength": 500}'] * 3,
        responder=lambda s, u, schema: verdict(50, 50, 50, 50),
        max_retries=2,
    )
    ranked = score_candidates(pool, tr, with_config(top_k=3), llm=fake)
    assert sum(r.judged for r in ranked) == 2
    assert len(ranked) == 3


def test_without_llm_uses_prefilter_only() -> None:
    tr, pool = many_candidates(5)
    ranked = score_candidates(pool, tr, CONFIG, llm=None)
    assert not any(r.judged for r in ranked)
    assert all(r.clip.score == r.prefilter_score for r in ranked)


def test_llm_disabled_in_config_makes_no_calls() -> None:
    tr, pool = many_candidates(5)
    fake = FakeProvider(lambda s, u, schema: verdict(50, 50, 50, 50))
    score_candidates(pool, tr, with_config(llm_enabled=False), llm=fake)
    assert fake.calls == []


def test_prompt_contains_transcript_and_duration() -> None:
    tr, pool = many_candidates(1)
    fake = FakeProvider(lambda s, u, schema: verdict(50, 50, 50, 50))
    score_candidates(pool, tr, CONFIG, llm=fake)
    [call] = fake.calls
    assert "segmento-0" in call.user
    assert "25 s" in call.user
    assert call.schema is ClipJudgement


# --- pipeline: fallback e report ------------------------------------------------


class DownProvider(FakeProvider):
    def _complete(self, system: str, user: str, schema: type[BaseModel]) -> str:
        raise LLMUnavailableError("Ollama irraggiungibile")


def test_pipeline_falls_back_to_prefilter_when_llm_is_down() -> None:
    tr, pool = many_candidates(5)
    ranked, llm_used = pipeline._rank(pool, tr, CONFIG, CANDIDATES, (), DownProvider())
    assert llm_used is False
    assert len(ranked) == 5
    assert not any(r.judged for r in ranked)


def test_report_lists_selected_and_ranking(tmp_path: Path) -> None:
    tr, pool = many_candidates(6)
    fake = FakeProvider(lambda s, u, schema: verdict(70, 70, 70, 70, "bella"))
    ranked = score_candidates(pool, tr, with_config(top_k=2), llm=fake)
    chosen = select_non_overlapping(ranked, 2)
    outputs = [tmp_path / "clip_00.mp4", tmp_path / "clip_01.mp4"]
    path = write_report(
        tmp_path / "scores.json",
        ranked,
        list(zip(chosen, outputs, strict=True)),
        llm_used=True,
        top_n=4,
    )
    report = json.loads(path.read_text("utf-8"))
    assert report["llm_used"] is True
    assert report["candidates"] == 6
    assert [s["output"] for s in report["selected"]] == ["clip_00.mp4", "clip_01.mp4"]
    assert report["selected"][0]["reason"] == "bella"
    assert len(report["ranking"]) == 4
    assert report["ranking"][0]["output"] == "clip_00.mp4"


# --- lingua del titolo (ADR 0022) -------------------------------------------------


def test_judge_prompt_names_the_language() -> None:
    from clipper.processing.scoring.judge import judge_prompt

    candidate = Candidate(start_ms=0, end_ms=30_000, text="hello there")
    assert judge_prompt(candidate, 1000, "en").endswith(
        "Scrivi hook_text in English, la lingua della trascrizione."
    )
    assert "Scrivi hook_text" not in judge_prompt(candidate, 1000, None)


def test_title_in_wrong_language_is_dropped() -> None:
    from clipper.processing.scoring.ranking import score_candidates

    words = tuple(
        Word(word=w, start=i * 0.5, end=i * 0.5 + 0.4, confidence=0.9)
        for i, w in enumerate(("So I waited and waited until Apple canceled it. " * 8).split())
    )
    tr = Transcript(source_video_id="v", language="en", words=words)
    candidate = Candidate(start_ms=0, end_ms=30_000, text="So I waited and waited")

    def judge(title: str) -> ClipJudgement:
        return ClipJudgement(
            hook_strength=80,
            standalone_coherence=80,
            emotional_peak=80,
            payoff=80,
            virality=80,
            reason="ok",
            hook_text=title,
        )

    [italian] = score_candidates(
        [candidate],
        tr,
        CONFIG,
        llm=FakeProvider(lambda s, u, sc: judge("Apple lo cancellò. Io lo costruii.")),
    )
    assert italian.judged
    assert italian.title is None
    [english] = score_candidates(
        [candidate], tr, CONFIG, llm=FakeProvider(lambda s, u, sc: judge("Apple canceled it"))
    )
    assert english.title == "Apple canceled it"

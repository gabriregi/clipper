"""Rifinitura dei tagli con l'LLM, soglia di qualità e voto di viralità (ADR 0016)."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from clipper.contracts import Candidate, Transcript, Word
from clipper.llm import FakeProvider, LLMUnavailableError
from clipper.processing import pipeline
from clipper.processing.candidates import CandidateConfig
from clipper.processing.scoring import (
    BoundaryChoice,
    ClipJudgement,
    ScoringConfig,
    refine_top,
    score_candidates,
    select_non_overlapping,
    sentence_spans,
    write_report,
)
from clipper.processing.scoring.refine import candidate_from_choice, window_sentences

ROOT = Path(__file__).resolve().parents[3]
CONFIG = ScoringConfig.from_config(ROOT / "config")
MIN_S, MAX_S = 15.0, 60.0
CANDIDATES = CandidateConfig(min_duration_s=MIN_S, max_duration_s=MAX_S, scene_snap_tolerance_s=1)


def sentences_transcript(n: int, words_per_sentence: int = 10) -> Transcript:
    """`n` frasi numerate "sN-wK", ogni parola 0.4 s + 0.05 s di pausa (≈ 4.5 s a frase)."""
    words, t = [], 0.0
    for s in range(1, n + 1):
        for k in range(1, words_per_sentence + 1):
            token = f"s{s}-w{k}" + ("." if k == words_per_sentence else "")
            words.append(Word(word=token, start=t, end=t + 0.4, confidence=0.9))
            t += 0.45
    return Transcript(source_video_id="vid", language="it", words=tuple(words))


def cand_from_sentences(tr: Transcript, first: int, last: int) -> Candidate:
    """Candidato dalla frase `first` alla `last` (1-based, incluse)."""
    spans = sentence_spans(tr.words)
    a, b = spans[first - 1], spans[last - 1]
    text = " ".join(w.word for w in tr.words[a.first : b.last + 1])
    return Candidate(start_ms=round(a.start * 1000), end_ms=round(b.end * 1000), text=text)


def verdict(score: int, reason: str = "ok") -> ClipJudgement:
    return ClipJudgement(
        hook_strength=score,
        standalone_coherence=score,
        emotional_peak=score,
        payoff=score,
        virality=score,
        reason=reason,
        hook_text=f"titolo {score}",
    )


def scripted(
    judge: dict[str, int], choice: BoundaryChoice | None, default: int = 50
) -> FakeProvider:
    """Giudica in base a un marcatore nel testo; alla richiesta di tagli risponde `choice`."""

    def respond(system: str, user: str, schema: type[BaseModel]) -> Any:
        if schema is BoundaryChoice:
            return choice if choice is not None else '{"start_sentence": 0}'
        for marker, score in judge.items():
            if marker in user:
                return verdict(score)
        return verdict(default)

    return FakeProvider(respond)


# --- viralità -------------------------------------------------------------------


def test_virality_becomes_trend_score_and_is_weighted() -> None:
    tr = sentences_transcript(20)
    cand = cand_from_sentences(tr, 1, 5)
    fake = FakeProvider(
        lambda s, u, schema: ClipJudgement(
            hook_strength=50,
            standalone_coherence=50,
            emotional_peak=50,
            payoff=50,
            virality=100,
            reason="virale",
            hook_text="virale",
        )
    )
    [item] = score_candidates([cand], tr, CONFIG, llm=fake)
    assert item.clip.sub_scores.trend_score == 100
    assert item.clip.score > 50  # la viralità alta alza lo score combinato


def test_judge_prompt_asks_for_virality() -> None:
    from clipper.processing.scoring.judge import JUDGE_SYSTEM

    assert "virality" in JUDGE_SYSTEM
    assert "virality" in ClipJudgement.model_json_schema()["properties"]


# --- frasi e finestra -----------------------------------------------------------


def test_sentence_spans_follow_punctuation() -> None:
    tr = sentences_transcript(3, words_per_sentence=4)
    spans = sentence_spans(tr.words)
    assert [(s.first, s.last) for s in spans] == [(0, 3), (4, 7), (8, 11)]
    assert spans[1].text == "s2-w1 s2-w2 s2-w3 s2-w4."
    assert spans[1].start == tr.words[4].start
    assert spans[1].end == tr.words[7].end


def test_last_words_without_punctuation_form_a_sentence() -> None:
    words = [
        Word(word=w, start=i, end=i + 0.5, confidence=1) for i, w in enumerate(["a.", "b", "c"])
    ]
    spans = sentence_spans(words)
    assert [(s.first, s.last) for s in spans] == [(0, 0), (1, 2)]


def test_window_adds_context_around_candidate() -> None:
    tr = sentences_transcript(30)  # ≈ 4.5 s a frase
    spans = sentence_spans(tr.words)
    cand = cand_from_sentences(tr, 10, 12)
    window = window_sentences(spans, cand, before_s=9.0, after_s=9.0)
    numbers = [spans.index(s) + 1 for s in window]
    assert numbers[0] < 10
    assert numbers[-1] > 12
    assert numbers == list(range(numbers[0], numbers[-1] + 1))  # contigue


# --- scelta dei tagli -----------------------------------------------------------


def test_candidate_from_choice_is_word_aligned() -> None:
    tr = sentences_transcript(20)
    window = sentence_spans(tr.words)[4:14]
    new = candidate_from_choice(
        tr.words, window, BoundaryChoice(start_sentence=2, end_sentence=6, reason=""), MIN_S, MAX_S
    )
    assert new is not None
    starts = {round(w.start * 1000) for w in tr.words}
    ends = {round(w.end * 1000) for w in tr.words}
    assert new.start_ms in starts
    assert new.end_ms in ends
    assert new.text.startswith("s6-w1")
    assert new.text.endswith("s10-w10.")


def test_candidate_from_choice_rejects_bad_indices_and_durations() -> None:
    tr = sentences_transcript(40)
    window = sentence_spans(tr.words)[:30]

    def choose(a: int, b: int) -> Candidate | None:
        choice = BoundaryChoice(start_sentence=a, end_sentence=b, reason="")
        return candidate_from_choice(tr.words, window, choice, MIN_S, MAX_S)

    assert choose(5, 3) is None  # fine prima dell'inizio
    assert choose(1, 31) is None  # frase fuori dalla finestra
    assert choose(1, 2) is None  # ≈ 9 s: troppo corta
    assert choose(1, 20) is None  # ≈ 90 s: troppo lunga
    assert choose(1, 6) is not None  # ≈ 27 s


# --- refine_top -----------------------------------------------------------------


def base_ranking(tr: Transcript, fake: FakeProvider, config: ScoringConfig = CONFIG) -> list[Any]:
    pool = [cand_from_sentences(tr, 10, 14), cand_from_sentences(tr, 30, 34)]
    return score_candidates(pool, tr, config, llm=fake)


def test_refined_clip_replaces_original_when_it_scores_higher() -> None:
    tr = sentences_transcript(50)
    # La finestra della clip s10–s14 parte da s5 (20 s prima): le righe 3–10 sono s7..s14.
    choice = BoundaryChoice(start_sentence=3, end_sentence=10, reason="payoff incluso")
    fake = scripted({"s7-w1": 90}, choice, default=40)
    ranked = base_ranking(tr, fake)
    refined = refine_top(ranked, tr, CONFIG, min_duration_s=MIN_S, max_duration_s=MAX_S, llm=fake)
    best = refined[0]
    assert best.refined_from is not None
    assert best.candidate.text.startswith("s7-w1")
    assert best.clip.score > max(r.clip.score for r in ranked)
    assert len(refined) == len(ranked)


def test_refined_clip_is_discarded_when_it_scores_lower() -> None:
    tr = sentences_transcript(50)
    choice = BoundaryChoice(start_sentence=3, end_sentence=10, reason="peggio")
    fake = scripted({"s7-w1": 10}, choice, default=60)
    ranked = base_ranking(tr, fake)
    refined = refine_top(ranked, tr, CONFIG, min_duration_s=MIN_S, max_duration_s=MAX_S, llm=fake)
    assert [r.candidate for r in refined] == [r.candidate for r in ranked]
    assert all(r.refined_from is None for r in refined)


def test_invalid_choice_keeps_original() -> None:
    tr = sentences_transcript(50)
    fake = scripted({}, None)  # la scelta dei tagli è sempre invalida
    ranked = base_ranking(tr, fake)
    refined = refine_top(ranked, tr, CONFIG, min_duration_s=MIN_S, max_duration_s=MAX_S, llm=fake)
    assert [r.candidate for r in refined] == [r.candidate for r in ranked]


def test_at_most_two_calls_per_refined_clip() -> None:
    tr = sentences_transcript(50)
    choice = BoundaryChoice(start_sentence=3, end_sentence=10, reason="")
    fake = scripted({}, choice)
    config = dataclasses.replace(CONFIG, refine=dataclasses.replace(CONFIG.refine, top_m=1))
    ranked = base_ranking(tr, fake, config)
    calls_before = len(fake.calls)
    refine_top(ranked, tr, config, min_duration_s=MIN_S, max_duration_s=MAX_S, llm=fake)
    assert len(fake.calls) - calls_before == 2


def test_refine_disabled_makes_no_calls() -> None:
    tr = sentences_transcript(50)
    fake = scripted({}, BoundaryChoice(start_sentence=3, end_sentence=10, reason=""))
    config = dataclasses.replace(CONFIG, refine=dataclasses.replace(CONFIG.refine, enabled=False))
    ranked = base_ranking(tr, fake, config)
    calls_before = len(fake.calls)
    out = refine_top(ranked, tr, config, min_duration_s=MIN_S, max_duration_s=MAX_S, llm=fake)
    assert len(fake.calls) == calls_before
    assert out == ranked


# --- soglia di qualità ----------------------------------------------------------


def test_min_score_keeps_only_strong_clips() -> None:
    tr = sentences_transcript(60)
    pool = [cand_from_sentences(tr, i, i + 4) for i in (1, 10, 20, 30)]
    fake = scripted({"s1-w1": 90, "s10-w1": 80, "s20-w1": 40, "s30-w1": 30}, None)
    ranked = score_candidates(pool, tr, CONFIG, llm=fake)
    chosen = select_non_overlapping(ranked, max_clips=4, min_score=60)
    assert [c.candidate.text.split()[0] for c in chosen] == ["s1-w1", "s10-w1"]


def test_min_score_still_keeps_the_best_when_none_passes() -> None:
    tr = sentences_transcript(60)
    pool = [cand_from_sentences(tr, i, i + 4) for i in (1, 10)]
    fake = scripted({"s1-w1": 30, "s10-w1": 45}, None)
    ranked = score_candidates(pool, tr, CONFIG, llm=fake)
    chosen = select_non_overlapping(ranked, max_clips=3, min_score=60)
    assert [c.candidate.text.split()[0] for c in chosen] == ["s10-w1"]


# --- pipeline -------------------------------------------------------------------


class FailingOnRefine(FakeProvider):
    """Giudica normalmente, poi Ollama "cade" alla prima richiesta di tagli."""

    def _complete(self, system: str, user: str, schema: type[BaseModel]) -> str:
        if schema is BoundaryChoice:
            raise LLMUnavailableError("Ollama caduto")
        return super()._complete(system, user, schema)


def test_pipeline_keeps_judgements_if_llm_drops_during_refine() -> None:
    tr = sentences_transcript(50)
    pool = [cand_from_sentences(tr, 10, 14)]
    fake = FailingOnRefine(lambda s, u, schema: verdict(77))
    ranked, llm_used = pipeline._rank(pool, tr, CONFIG, CANDIDATES, (), fake)
    assert llm_used is True
    assert ranked[0].judged
    assert ranked[0].clip.score == 77


def test_report_marks_refined_clips(tmp_path: Path) -> None:
    tr = sentences_transcript(50)
    choice = BoundaryChoice(start_sentence=3, end_sentence=10, reason="")
    fake = scripted({"s7-w1": 90}, choice, default=40)
    ranked = refine_top(
        base_ranking(tr, fake), tr, CONFIG, min_duration_s=MIN_S, max_duration_s=MAX_S, llm=fake
    )
    chosen = select_non_overlapping(ranked, 1)
    path = write_report(
        tmp_path / "s.json", ranked, [(chosen[0], tmp_path / "clip_00.mp4")], llm_used=True, top_n=5
    )
    entry = json.loads(path.read_text("utf-8"))["selected"][0]
    original = cand_from_sentences(tr, 10, 14)
    assert entry["refined_from"] == [original.start_ms / 1000, original.end_ms / 1000]

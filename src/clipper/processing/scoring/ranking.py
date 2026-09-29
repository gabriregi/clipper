"""Combinatore e selezione (PLAN §4b.4): pre-filtro su tutti → LLM sui top-K → ranking.

Ordine finale: prima i candidati giudicati dall'LLM (per score combinato), poi gli altri
(per score del pre-filtro). Un candidato senza giudizio non può scavalcarne uno giudicato
solo perché ha meno segnali nella media: i due score non sono sulla stessa base.
`select_non_overlapping` sceglie poi le clip da rendere senza sovrapposizioni.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import structlog

from clipper.contracts import Candidate, LLMProvider, ScoredClip, SubScores, Transcript
from clipper.llm.base import LLMOutputError
from clipper.processing.scoring.config import ScoringConfig
from clipper.processing.scoring.judge import judge_candidate
from clipper.processing.scoring.signals import PrefilterSignals, SignalContext, weighted_mean

log = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class RankedClip:
    clip: ScoredClip
    signals: PrefilterSignals
    prefilter_score: float
    judged: bool
    reason: str | None = None

    @property
    def candidate(self) -> Candidate:
        return self.clip.candidate


def clip_id(source_video_id: str, candidate: Candidate) -> str:
    return f"{source_video_id}__{candidate.start_ms}-{candidate.end_ms}"


def overlap_ms(a: Candidate, b: Candidate) -> int:
    return max(0, min(a.end_ms, b.end_ms) - max(a.start_ms, b.start_ms))


def iou(a: Candidate, b: Candidate) -> float:
    """Intersection over union dei due intervalli di tempo."""
    inter = overlap_ms(a, b)
    union = a.duration_ms + b.duration_ms - inter
    return inter / union if union > 0 else 0.0


def diverse_top_k(ordered: Sequence[Candidate], k: int, max_overlap_iou: float) -> list[Candidate]:
    """I primi `k` di `ordered` saltando quelli troppo sovrapposti a uno già preso (NMS)."""
    chosen: list[Candidate] = []
    for cand in ordered:
        if len(chosen) >= k:
            break
        if all(iou(cand, other) <= max_overlap_iou for other in chosen):
            chosen.append(cand)
    return chosen


def _sort_key(item: RankedClip) -> tuple[bool, float, int, int]:
    # Ordine totale e deterministico: a parità di score vince il candidato che inizia prima.
    return (not item.judged, -item.clip.score, item.candidate.start_ms, item.candidate.end_ms)


def score_candidates(
    candidates: Sequence[Candidate],
    transcript: Transcript,
    config: ScoringConfig,
    *,
    loudness: Sequence[float] | None = None,
    llm: LLMProvider | None = None,
) -> list[RankedClip]:
    """Tutti i candidati, ordinati dal migliore. Al più `top_k` chiamate all'LLM.

    `LLMUnavailableError` (Ollama giù) non viene intercettato: decide il chiamante se
    ritentare o ripiegare sul solo pre-filtro. Un output invalido dopo i retry
    (`LLMOutputError`) lascia invece quel candidato senza giudizio.
    """
    ctx = SignalContext.build(transcript, loudness, config.signals)
    signals = {c: ctx.signals(c) for c in candidates}
    prefilter = {
        c: weighted_mean(s.as_dict(), config.prefilter_weights) for c, s in signals.items()
    }
    ordered = sorted(candidates, key=lambda c: (-prefilter[c], c.start_ms, c.end_ms))

    ranked: list[RankedClip] = []
    judged: set[Candidate] = set()
    if llm is not None and config.llm_enabled and config.top_k > 0:
        for cand in diverse_top_k(ordered, config.top_k, config.max_overlap_iou):
            try:
                verdict = judge_candidate(llm, cand, config.max_transcript_chars)
            except LLMOutputError as exc:
                log.warning(
                    "scoring_judge_invalid",
                    stage="processing",
                    clip_id=clip_id(transcript.source_video_id, cand),
                    error=exc.last_error[:200],
                )
                continue
            sub = verdict.sub_scores(signals[cand].audio_peak)
            score = weighted_mean(sub.model_dump(), config.final_weights)
            ranked.append(
                _ranked(
                    transcript, cand, signals[cand], prefilter[cand], sub, score, verdict.reason
                )
            )
            judged.add(cand)

    for cand in ordered:
        if cand not in judged:
            sub = SubScores(audio_peak=signals[cand].audio_peak)
            ranked.append(
                _ranked(
                    transcript, cand, signals[cand], prefilter[cand], sub, prefilter[cand], None
                )
            )

    ranked.sort(key=_sort_key)
    return ranked


def _ranked(
    transcript: Transcript,
    cand: Candidate,
    signals: PrefilterSignals,
    prefilter_score: float,
    sub_scores: SubScores,
    score: float,
    reason: str | None,
) -> RankedClip:
    clip = ScoredClip(
        clip_id=clip_id(transcript.source_video_id, cand),
        source_video_id=transcript.source_video_id,
        candidate=cand,
        score=round(score, 2),
        sub_scores=sub_scores,
    )
    return RankedClip(
        clip=clip,
        signals=signals,
        prefilter_score=round(prefilter_score, 2),
        judged=reason is not None,
        reason=reason,
    )


def select_non_overlapping(
    ranked: Sequence[RankedClip], max_clips: int, min_gap_s: float = 0.0
) -> list[RankedClip]:
    """Greedy nell'ordine di `ranked`: una clip entra solo se dista almeno `min_gap_s` dalle
    già scelte (mai due clip sovrapposte dello stesso video)."""
    gap_ms = round(min_gap_s * 1000)
    chosen: list[RankedClip] = []
    for item in ranked:
        if len(chosen) >= max_clips:
            break
        c = item.candidate
        if all(
            c.start_ms >= o.candidate.end_ms + gap_ms or o.candidate.start_ms >= c.end_ms + gap_ms
            for o in chosen
        ):
            chosen.append(item)
    return chosen

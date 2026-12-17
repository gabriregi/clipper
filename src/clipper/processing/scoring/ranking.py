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
from clipper.language import is_other_language
from clipper.llm.base import LLMOutputError
from clipper.processing.scoring.config import ScoringConfig
from clipper.processing.scoring.judge import ClipJudgement, judge_candidate
from clipper.processing.scoring.signals import PrefilterSignals, SignalContext, weighted_mean

log = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class RankedClip:
    clip: ScoredClip
    signals: PrefilterSignals
    prefilter_score: float
    judged: bool
    reason: str | None = None
    # Il candidato originale, se i tagli sono stati rifiniti dall'LLM (ADR 0016).
    refined_from: Candidate | None = None
    # Titolo in sovrimpressione proposto dall'LLM (ADR 0017).
    title: str | None = None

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


def sort_key(item: RankedClip) -> tuple[bool, float, int, int]:
    # Ordine totale e deterministico: a parità di score vince il candidato che inizia prima.
    return (not item.judged, -item.clip.score, item.candidate.start_ms, item.candidate.end_ms)


def make_ranked(
    transcript: Transcript,
    cand: Candidate,
    ctx: SignalContext,
    config: ScoringConfig,
    verdict: ClipJudgement | None = None,
    *,
    refined_from: Candidate | None = None,
) -> RankedClip:
    """Segnali, score del pre-filtro e, se c'è un giudizio, score combinato di un candidato."""
    signals = ctx.signals(cand)
    prefilter = weighted_mean(signals.as_dict(), config.prefilter_weights)
    if verdict is None:
        sub = SubScores(audio_peak=signals.audio_peak)
        score = prefilter
    else:
        sub = verdict.sub_scores(signals.audio_peak)
        score = weighted_mean(sub.model_dump(), config.final_weights)
    clip = ScoredClip(
        clip_id=clip_id(transcript.source_video_id, cand),
        source_video_id=transcript.source_video_id,
        candidate=cand,
        score=round(score, 2),
        sub_scores=sub,
    )
    return RankedClip(
        clip=clip,
        signals=signals,
        prefilter_score=round(prefilter, 2),
        judged=verdict is not None,
        reason=verdict.reason if verdict is not None else None,
        refined_from=refined_from,
        title=_title(verdict, transcript, clip.clip_id),
    )


def _title(verdict: ClipJudgement | None, transcript: Transcript, cid: str) -> str | None:
    """Il titolo proposto dall'LLM, scartato se è in un'altra lingua rispetto al video:
    meglio nessun titolo che uno in italiano su un video in inglese (ADR 0022)."""
    if verdict is None or not verdict.hook_text.strip():
        return None
    title = verdict.hook_text.strip()
    if is_other_language(title, transcript.language):
        log.warning(
            "title_wrong_language",
            stage="processing",
            clip_id=cid,
            expected=transcript.language,
            title=title,
        )
        return None
    return title


def try_judge(
    llm: LLMProvider,
    cand: Candidate,
    transcript: Transcript,
    config: ScoringConfig,
    video_context: str = "",
) -> ClipJudgement | None:
    """Il giudizio dell'LLM, o None se l'output resta invalido dopo i retry."""
    try:
        return judge_candidate(
            llm, cand, config.max_transcript_chars, transcript.language, video_context
        )
    except LLMOutputError as exc:
        log.warning(
            "scoring_judge_invalid",
            stage="processing",
            clip_id=clip_id(transcript.source_video_id, cand),
            error=exc.last_error[:200],
        )
        return None


def score_candidates(
    candidates: Sequence[Candidate],
    transcript: Transcript,
    config: ScoringConfig,
    *,
    loudness: Sequence[float] | None = None,
    llm: LLMProvider | None = None,
    video_context: str = "",
) -> list[RankedClip]:
    """Tutti i candidati, ordinati dal migliore. Al più `top_k` chiamate all'LLM.

    `video_context` è il riassunto del video intero (ADR 0023), passato al giudice.

    `LLMUnavailableError` (Ollama giù) non viene intercettato: decide il chiamante se
    ritentare o ripiegare sul solo pre-filtro. Un output invalido dopo i retry
    (`LLMOutputError`) lascia invece quel candidato senza giudizio.
    """
    ctx = SignalContext.build(transcript, loudness, config.signals)
    base = {c: make_ranked(transcript, c, ctx, config) for c in candidates}
    ordered = sorted(candidates, key=lambda c: (-base[c].prefilter_score, c.start_ms, c.end_ms))

    ranked = dict(base)
    if llm is not None and config.llm_enabled and config.top_k > 0:
        for cand in diverse_top_k(ordered, config.top_k, config.max_overlap_iou):
            verdict = try_judge(llm, cand, transcript, config, video_context)
            if verdict is not None:
                ranked[cand] = make_ranked(transcript, cand, ctx, config, verdict)

    return sorted(ranked.values(), key=sort_key)


def _separation_ms(a: Candidate, b: Candidate) -> int:
    """Distanza tra due intervalli: positiva se separati, negativa se sovrapposti."""
    return max(a.start_ms, b.start_ms) - min(a.end_ms, b.end_ms)


def select_non_overlapping(
    ranked: Sequence[RankedClip],
    max_clips: int,
    min_gap_s: float = 0.0,
    *,
    max_overlap_s: float = 0.0,
    min_score: float | None = None,
    min_coherence: float | None = None,
    judged_only: bool = False,
) -> list[RankedClip]:
    """Greedy nell'ordine di `ranked`: una clip entra solo se rispetta la distanza dalle già
    scelte e i filtri di qualità.

    - `min_gap_s > 0`: almeno quella distanza da ogni clip scelta; altrimenti sono ammessi
      al più `max_overlap_s` secondi in comune (mai la stessa scena due volte).
    - `judged_only`: solo clip giudicate dall'LLM; lo score del solo pre-filtro non è
      confrontabile con `min_score` (ADR 0017).
    - `min_score`: score minimo.
    - `min_coherence`: voto minimo di coerenza dell'LLM, che si capisca senza il resto del
      video (ADR 0023); le clip senza voto di coerenza non passano.
    Se nessuna clip passa i filtri si tiene comunque la prima di `ranked`.
    """
    required_ms = round(min_gap_s * 1000) if min_gap_s > 0 else -round(max_overlap_s * 1000)
    chosen: list[RankedClip] = []
    for item in ranked:
        if len(chosen) >= max_clips:
            break
        if judged_only and not item.judged:
            continue
        if min_score is not None and item.clip.score < min_score:
            continue
        coherence = item.clip.sub_scores.coherence_score
        if min_coherence is not None and (coherence is None or coherence < min_coherence):
            continue
        if all(_separation_ms(item.candidate, o.candidate) >= required_ms for o in chosen):
            chosen.append(item)
    if not chosen and ranked and max_clips > 0:
        chosen.append(ranked[0])
    return chosen

"""Scoring dei candidati (PLAN §4b.4, WP-10, ADR 0015-0016): segnali, LLM sui top-K, rifinitura."""

from clipper.processing.scoring.config import ScoringConfig
from clipper.processing.scoring.judge import ClipJudgement, judge_candidate
from clipper.processing.scoring.ranking import (
    RankedClip,
    diverse_top_k,
    iou,
    score_candidates,
    select_non_overlapping,
)
from clipper.processing.scoring.refine import BoundaryChoice, refine_top, sentence_spans
from clipper.processing.scoring.report import REPORT_NAME, write_report
from clipper.processing.scoring.signals import (
    PrefilterSignals,
    SignalContext,
    loudness_per_window,
)

__all__ = [
    "REPORT_NAME",
    "BoundaryChoice",
    "ClipJudgement",
    "PrefilterSignals",
    "RankedClip",
    "ScoringConfig",
    "SignalContext",
    "diverse_top_k",
    "iou",
    "judge_candidate",
    "loudness_per_window",
    "refine_top",
    "score_candidates",
    "select_non_overlapping",
    "sentence_spans",
    "write_report",
]

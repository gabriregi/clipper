"""Configurazione dello scoring da `config/scoring.yaml` (ADR 0015, 0016): niente numeri magici."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any

from clipper.processing.scoring.context import ContextConfig
from clipper.settings import load_yaml_config

PREFILTER_SIGNALS = ("audio_peak", "speech_rate", "emphasis", "duration_fit")
# Sotto-score che il combinatore finale può pesare: sono i campi di `SubScores`.
FINAL_SIGNALS = (
    "hook_score",
    "coherence_score",
    "payoff",
    "emotional_peak",
    "trend_score",
    "audio_peak",
)


def _weights(
    raw: dict[str, Any], allowed: tuple[str, ...], where: str
) -> MappingProxyType[str, float]:
    unknown = set(raw) - set(allowed)
    if unknown:
        raise ValueError(f"{where}: pesi sconosciuti {sorted(unknown)}; ammessi {list(allowed)}")
    weights = {name: float(value) for name, value in raw.items()}
    if any(w < 0 for w in weights.values()):
        raise ValueError(f"{where}: i pesi devono essere >= 0")
    if sum(weights.values()) <= 0:
        raise ValueError(f"{where}: almeno un peso deve essere > 0")
    return MappingProxyType(weights)


@dataclass(frozen=True, slots=True)
class AudioSignalConfig:
    window_s: float
    silence_floor_db: float
    peak_percentile: float
    db_below_median: float
    db_above_median: float

    def __post_init__(self) -> None:
        if self.window_s <= 0:
            raise ValueError("signals.audio.window_s deve essere > 0")
        if not 0 < self.peak_percentile <= 1:
            raise ValueError("signals.audio.peak_percentile deve stare in (0, 1]")
        if self.db_below_median >= self.db_above_median:
            raise ValueError("signals.audio: db_below_median deve essere < db_above_median")


@dataclass(frozen=True, slots=True)
class SignalsConfig:
    audio: AudioSignalConfig
    speech_rate_min: float
    speech_rate_max: float
    emphasis_per_minute_full: float
    preferred_min_s: float
    preferred_max_s: float

    def __post_init__(self) -> None:
        if self.speech_rate_min >= self.speech_rate_max:
            raise ValueError("signals.speech_rate: ratio_min deve essere < ratio_max")
        if self.emphasis_per_minute_full <= 0:
            raise ValueError("signals.emphasis.per_minute_full deve essere > 0")
        if not 0 < self.preferred_min_s <= self.preferred_max_s:
            raise ValueError("signals.duration: serve 0 < preferred_min_s <= preferred_max_s")


@dataclass(frozen=True, slots=True)
class RefineConfig:
    """Rifinitura dei tagli con l'LLM sulle migliori clip giudicate (ADR 0016)."""

    enabled: bool
    top_m: int
    context_before_s: float
    context_after_s: float

    def __post_init__(self) -> None:
        if self.top_m < 0:
            raise ValueError("refine.top_m deve essere >= 0")
        if self.context_before_s < 0 or self.context_after_s < 0:
            raise ValueError("refine: context_before_s e context_after_s devono essere >= 0")


@dataclass(frozen=True, slots=True)
class ScoringConfig:
    top_k: int
    max_overlap_iou: float
    prefilter_weights: MappingProxyType[str, float]
    signals: SignalsConfig
    llm_enabled: bool
    max_transcript_chars: int
    final_weights: MappingProxyType[str, float]
    min_gap_s: float
    max_overlap_s: float
    min_score: float
    refine: RefineConfig
    report_top_n: int
    context: ContextConfig
    min_coherence: float | None = None

    def __post_init__(self) -> None:
        if self.top_k < 0:
            raise ValueError("prefilter.top_k deve essere >= 0")
        if not 0 <= self.max_overlap_iou <= 1:
            raise ValueError("prefilter.max_overlap_iou deve stare in [0, 1]")
        if self.max_transcript_chars <= 0:
            raise ValueError("llm.max_transcript_chars deve essere > 0")
        if self.min_gap_s < 0:
            raise ValueError("selection.min_gap_s deve essere >= 0")
        if self.max_overlap_s < 0:
            raise ValueError("selection.max_overlap_s deve essere >= 0")
        if not 0 <= self.min_score <= 100:
            raise ValueError("selection.min_score deve stare in [0, 100]")
        if self.min_coherence is not None and not 0 <= self.min_coherence <= 100:
            raise ValueError("selection.min_coherence deve stare in [0, 100]")
        if self.report_top_n < 0:
            raise ValueError("report.top_n deve essere >= 0")

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ScoringConfig:
        pre, sig, llm = data["prefilter"], data["signals"], data["llm"]
        audio = sig["audio"]
        return cls(
            top_k=int(pre["top_k"]),
            max_overlap_iou=float(pre["max_overlap_iou"]),
            prefilter_weights=_weights(pre["weights"], PREFILTER_SIGNALS, "prefilter.weights"),
            signals=SignalsConfig(
                audio=AudioSignalConfig(
                    window_s=float(audio["window_s"]),
                    silence_floor_db=float(audio["silence_floor_db"]),
                    peak_percentile=float(audio["peak_percentile"]),
                    db_below_median=float(audio["db_below_median"]),
                    db_above_median=float(audio["db_above_median"]),
                ),
                speech_rate_min=float(sig["speech_rate"]["ratio_min"]),
                speech_rate_max=float(sig["speech_rate"]["ratio_max"]),
                emphasis_per_minute_full=float(sig["emphasis"]["per_minute_full"]),
                preferred_min_s=float(sig["duration"]["preferred_min_s"]),
                preferred_max_s=float(sig["duration"]["preferred_max_s"]),
            ),
            llm_enabled=bool(llm["enabled"]),
            max_transcript_chars=int(llm["max_transcript_chars"]),
            final_weights=_weights(data["weights"], FINAL_SIGNALS, "weights"),
            min_gap_s=float(data["selection"]["min_gap_s"]),
            max_overlap_s=float(data["selection"]["max_overlap_s"]),
            min_score=float(data["selection"]["min_score"]),
            refine=RefineConfig(
                enabled=bool(data["refine"]["enabled"]),
                top_m=int(data["refine"]["top_m"]),
                context_before_s=float(data["refine"]["context_before_s"]),
                context_after_s=float(data["refine"]["context_after_s"]),
            ),
            report_top_n=int(data["report"]["top_n"]),
            context=ContextConfig(
                enabled=bool(data["context"]["enabled"]),
                max_transcript_chars=int(data["context"]["max_transcript_chars"]),
            ),
            min_coherence=(
                float(data["selection"]["min_coherence"])
                if data["selection"].get("min_coherence") is not None
                else None
            ),
        )

    @classmethod
    def from_config(cls, config_dir: Path | None = None) -> ScoringConfig:
        return cls.from_dict(load_yaml_config("scoring", config_dir))

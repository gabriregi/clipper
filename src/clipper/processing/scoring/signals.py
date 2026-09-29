"""Segnali economici del pre-filtro (PLAN §4b.4): volume, ritmo del parlato, enfasi, durata.

Tutto è calcolato dal transcript e dal WAV già estratto per l'ASR, senza dipendenze nuove:
il WAV si legge con `wave` della libreria standard. Ogni segnale è su scala 0–100 e può
essere `None` se non calcolabile (es. nessun audio): il combinatore lo ignora.
Eventi audio (risate, applausi) e motion (optical flow) del piano restano fuori (ADR 0015).
"""

from __future__ import annotations

import bisect
import math
import operator
import statistics
import sys
import wave
from array import array
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from clipper.contracts import Candidate, Transcript
from clipper.processing.candidates import is_sentence_end
from clipper.processing.scoring.config import AudioSignalConfig, SignalsConfig

PCM16_BYTES = 2
PCM16_FULL_SCALE = 32768.0
_EMPHASIS_MARKS = ("!", "?")
_TRAILING_QUOTES = "\"')]"


def loudness_per_window(wav_path: Path, config: AudioSignalConfig) -> tuple[float, ...]:
    """Volume RMS in dBFS per finestra di `window_s` secondi, dal WAV PCM a 16 bit."""
    values: list[float] = []
    with wave.open(str(wav_path), "rb") as wav:
        if wav.getsampwidth() != PCM16_BYTES:
            raise ValueError(f"{wav_path}: atteso PCM a 16 bit, trovato {wav.getsampwidth() * 8}")
        frames_per_window = max(1, round(wav.getframerate() * config.window_s))
        while raw := wav.readframes(frames_per_window):
            samples = array("h")
            samples.frombytes(raw)
            if sys.byteorder == "big":  # il WAV è little-endian
                samples.byteswap()
            sum_sq = sum(map(operator.mul, samples, samples))
            rms = math.sqrt(sum_sq / len(samples)) / PCM16_FULL_SCALE
            db = 20 * math.log10(rms) if rms > 0 else config.silence_floor_db
            values.append(max(db, config.silence_floor_db))
    return tuple(values)


def scale(value: float, low: float, high: float) -> float:
    """Mappa `value` linearmente su 0–100 tra `low` e `high`, con saturazione."""
    if high <= low:
        raise ValueError("high deve essere > low")
    return 100.0 * min(1.0, max(0.0, (value - low) / (high - low)))


def weighted_mean(values: Mapping[str, float | None], weights: Mapping[str, float]) -> float:
    """Media pesata dei valori presenti; `None` e pesi a 0 non contano (0 se non resta nulla)."""
    pairs = [(v, weights[k]) for k, v in values.items() if v is not None and weights.get(k, 0) > 0]
    total = sum(w for _, w in pairs)
    return sum(v * w for v, w in pairs) / total if total > 0 else 0.0


def _percentile(sorted_values: Sequence[float], q: float) -> float:
    index = min(len(sorted_values) - 1, max(0, math.ceil(q * len(sorted_values)) - 1))
    return sorted_values[index]


def _is_emphatic(word: str) -> bool:
    token = word.strip().rstrip(_TRAILING_QUOTES)
    return is_sentence_end(word) and token.endswith(_EMPHASIS_MARKS)


@dataclass(frozen=True, slots=True)
class PrefilterSignals:
    audio_peak: float | None
    speech_rate: float | None
    emphasis: float
    duration_fit: float

    def as_dict(self) -> dict[str, float | None]:
        return {
            "audio_peak": self.audio_peak,
            "speech_rate": self.speech_rate,
            "emphasis": self.emphasis,
            "duration_fit": self.duration_fit,
        }


@dataclass(frozen=True, slots=True)
class SignalContext:
    """Statistiche dell'intero video, calcolate una volta e riusate per ogni candidato."""

    word_starts: tuple[float, ...]
    emphatic: tuple[bool, ...]
    video_words_per_s: float | None
    loudness: tuple[float, ...]
    loudness_median: float | None
    config: SignalsConfig

    @classmethod
    def build(
        cls, transcript: Transcript, loudness: Sequence[float] | None, config: SignalsConfig
    ) -> SignalContext:
        words = transcript.words
        span = words[-1].end - words[0].start if words else 0.0
        levels = tuple(loudness or ())
        return cls(
            word_starts=tuple(w.start for w in words),
            emphatic=tuple(_is_emphatic(w.word) for w in words),
            video_words_per_s=len(words) / span if span > 0 else None,
            loudness=levels,
            loudness_median=statistics.median(levels) if levels else None,
            config=config,
        )

    def _word_range(self, start_s: float, end_s: float) -> range:
        lo = bisect.bisect_left(self.word_starts, start_s)
        hi = bisect.bisect_left(self.word_starts, end_s)
        return range(lo, hi)

    def audio_peak(self, start_s: float, end_s: float) -> float | None:
        """Percentile alto del volume della clip rispetto alla mediana del video."""
        if self.loudness_median is None:
            return None
        window = self.config.audio.window_s
        first = int(start_s // window)
        last = max(first + 1, math.ceil(end_s / window))
        levels = sorted(self.loudness[first:last])
        if not levels:
            return None
        delta = _percentile(levels, self.config.audio.peak_percentile) - self.loudness_median
        return scale(delta, self.config.audio.db_below_median, self.config.audio.db_above_median)

    def signals(self, candidate: Candidate) -> PrefilterSignals:
        start_s, end_s = candidate.start_ms / 1000, candidate.end_ms / 1000
        duration_s = end_s - start_s
        indices = self._word_range(start_s, end_s)
        cfg = self.config

        speech_rate: float | None = None
        if self.video_words_per_s:
            ratio = len(indices) / duration_s / self.video_words_per_s
            speech_rate = scale(ratio, cfg.speech_rate_min, cfg.speech_rate_max)

        emphatic_count = sum(1 for i in indices if self.emphatic[i])
        per_minute = emphatic_count / (duration_s / 60)
        emphasis = min(100.0, 100.0 * per_minute / cfg.emphasis_per_minute_full)

        return PrefilterSignals(
            audio_peak=self.audio_peak(start_s, end_s),
            speech_rate=speech_rate,
            emphasis=emphasis,
            duration_fit=duration_fit(duration_s, cfg.preferred_min_s, cfg.preferred_max_s),
        )


def duration_fit(duration_s: float, preferred_min_s: float, preferred_max_s: float) -> float:
    """100 dentro la durata ideale; fuori scende linearmente (a 0 a metà o al doppio)."""
    if preferred_min_s <= duration_s <= preferred_max_s:
        return 100.0
    if duration_s < preferred_min_s:
        return scale(duration_s, preferred_min_s / 2, preferred_min_s)
    return 100.0 - scale(duration_s, preferred_max_s, preferred_max_s * 2)

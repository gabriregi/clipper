"""Generazione dei candidati: finestre 15-60s allineate a frasi e cambi scena (PLAN §4b.3).

Il vincolo duro — "mai tagliare a metà parola" — è garantito per costruzione: un candidato usa
sempre `words[i].start` e `words[j-1].end` per una coppia di indici, mai un istante scelto a
caso dentro l'intervallo di una parola. I confini di frase (punteggiatura finale) e i cambi
scena sono i punti di taglio "naturali"; per ogni inizio di frase si genera un candidato per
ciascuna fine papabile che rientra nei limiti di durata (non una sola), perché è la fase di
scoring (WP-10) a scegliere quale finestra rendere. Quando nessun punto di taglio naturale
entra nei limiti, si cade su un confine di parola qualunque pur di restare nella finestra.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from clipper.contracts import Candidate, Transcript, Word
from clipper.settings import load_yaml_config

_SENTENCE_END = re.compile(r"[.!?]+[\"')\]]*$")


def is_sentence_end(word: str) -> bool:
    return bool(_SENTENCE_END.search(word.strip()))


@dataclass(frozen=True, slots=True)
class CandidateConfig:
    min_duration_s: float
    max_duration_s: float
    scene_snap_tolerance_s: float

    def __post_init__(self) -> None:
        if self.min_duration_s <= 0 or self.max_duration_s <= 0:
            raise ValueError("le durate devono essere positive")
        if self.min_duration_s > self.max_duration_s:
            raise ValueError(
                f"min_duration_s ({self.min_duration_s}) > max_duration_s ({self.max_duration_s})"
            )

    @classmethod
    def from_config(cls, config_dir: Path | None = None) -> CandidateConfig:
        data = load_yaml_config("candidates", config_dir)
        return cls(
            min_duration_s=float(data["min_duration_s"]),
            max_duration_s=float(data["max_duration_s"]),
            scene_snap_tolerance_s=float(data["scene_snap_tolerance_s"]),
        )


def _sentence_boundaries(words: Sequence[Word]) -> list[int]:
    """Indici di parola dopo cui è "naturale" tagliare: inizio, fine e fine di ogni frase."""
    boundaries = {0, len(words)}
    for i, w in enumerate(words):
        if is_sentence_end(w.word):
            boundaries.add(i + 1)
    return sorted(boundaries)


def _nearest_word_boundary(
    words: Sequence[Word], cut_time: float, tolerance_s: float
) -> int | None:
    """L'indice di fine parola più vicino a `cut_time`, se entro `tolerance_s`."""
    best: int | None = None
    best_dist = tolerance_s
    for j in range(1, len(words) + 1):
        dist = abs(words[j - 1].end - cut_time)
        if dist <= best_dist:
            best, best_dist = j, dist
    return best


def _make_candidate(words: Sequence[Word], start: int, end: int) -> Candidate:
    text = " ".join(w.word.strip() for w in words[start:end] if w.word.strip())
    return Candidate(
        start_ms=round(words[start].start * 1000),
        end_ms=round(words[end - 1].end * 1000),
        text=text,
    )


def generate_candidates(
    transcript: Transcript,
    config: CandidateConfig,
    scene_boundaries_s: Sequence[float] = (),
) -> list[Candidate]:
    """Un candidato per ogni coppia (inizio di frase, fine papabile) che rientra nei limiti.

    Le fini papabili sono i confini di frase più, se forniti, i confini di parola agganciati
    a un cambio scena entro `scene_snap_tolerance_s`.
    """
    words = transcript.words
    if not words:
        return []
    sentence_boundaries = _sentence_boundaries(words)
    scene_ends = [
        j
        for cut in scene_boundaries_s
        if (j := _nearest_word_boundary(words, cut, config.scene_snap_tolerance_s)) is not None
    ]
    end_points = sorted(set(sentence_boundaries) | set(scene_ends))

    seen: set[tuple[int, int]] = set()
    result: list[Candidate] = []
    for start in sentence_boundaries[:-1]:
        start_time = words[start].start
        valid_ends = [
            j
            for j in end_points
            if j > start
            and config.min_duration_s <= words[j - 1].end - start_time <= config.max_duration_s
        ]
        if not valid_ends:
            # nessun punto di taglio "naturale" adatto: un confine di parola qualunque va bene,
            # perché il vincolo duro è solo "mai a metà parola".
            valid_ends = [
                j
                for j in range(start + 1, len(words) + 1)
                if config.min_duration_s <= words[j - 1].end - start_time <= config.max_duration_s
            ]
        for end in valid_ends:
            if (start, end) in seen:
                continue
            seen.add((start, end))
            result.append(_make_candidate(words, start, end))
    return result

"""Hook optimization (PLAN §4b.5): se il momento migliore non è già l'inizio del segmento,
lo si antepone come cold open, poi si riparte dall'inizio.

Il "momento migliore" (`best_moment_ms`) non lo calcola questo modulo: prima di WP-10 è al
più un'euristica di loudness (`processing.audio`), dopo sarà lo scoring vero. `hook.py`
possiede solo la meccanica di piazzamento, così non va riscritta quando cambia la sorgente
del segnale. Non è ancora collegato al render (`render.py`): duplicare in coda un frammento
già mostrato richiederebbe risincronizzare le caption sulla timeline concatenata, lavoro che
ha senso fare quando "il momento migliore" sarà un segnale vero e non un proxy (ADR 0011).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ColdOpen:
    """Finestra da anteporre al segmento, nella stessa timeline del video sorgente."""

    start_ms: int
    end_ms: int

    @property
    def duration_ms(self) -> int:
        return self.end_ms - self.start_ms


def needs_cold_open(candidate_start_ms: int, best_moment_ms: int, start_threshold_s: float) -> bool:
    """Falso se il momento migliore è già nei primi `start_threshold_s` s del segmento."""
    return (best_moment_ms - candidate_start_ms) / 1000 > start_threshold_s


def plan_cold_open(
    candidate_start_ms: int,
    candidate_end_ms: int,
    best_moment_ms: int,
    cold_open_s: float,
    start_threshold_s: float,
) -> ColdOpen | None:
    """Finestra di `cold_open_s` centrata su `best_moment_ms`, o None se non serve un cold open.

    La finestra resta sempre dentro `[candidate_start_ms, candidate_end_ms]`: se il momento
    migliore cade a ridosso di un bordo, si trasla invece di uscire dal segmento.
    """
    if candidate_end_ms <= candidate_start_ms:
        raise ValueError("candidate_end_ms deve essere maggiore di candidate_start_ms")
    if not candidate_start_ms <= best_moment_ms <= candidate_end_ms:
        raise ValueError("best_moment_ms deve cadere dentro il segmento")
    if not needs_cold_open(candidate_start_ms, best_moment_ms, start_threshold_s):
        return None

    segment_ms = candidate_end_ms - candidate_start_ms
    window_ms = min(round(cold_open_s * 1000), segment_ms)
    start = round(best_moment_ms - window_ms / 2)
    start = max(candidate_start_ms, min(start, candidate_end_ms - window_ms))
    return ColdOpen(start, start + window_ms)

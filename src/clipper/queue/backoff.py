"""Backoff esponenziale con jitter per i retry dei job (PLAN §8)."""

from __future__ import annotations

import random
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from clipper.settings import load_yaml_config


class Jitter(StrEnum):
    NONE = "none"
    FULL = "full"
    EQUAL = "equal"


@dataclass(frozen=True, slots=True)
class BackoffPolicy:
    max_attempts: int
    base_delay_s: float
    max_delay_s: float
    jitter: Jitter

    @classmethod
    def from_config(cls, config_dir: Path | None = None) -> BackoffPolicy:
        data = load_yaml_config("queue", config_dir)["retry"]
        return cls(
            max_attempts=int(data["max_attempts"]),
            base_delay_s=float(data["base_delay_s"]),
            max_delay_s=float(data["max_delay_s"]),
            jitter=Jitter(data["jitter"]),
        )


def compute_delay(
    attempt: int,
    policy: BackoffPolicy,
    rng: Callable[[float, float], float] = random.uniform,
) -> float:
    """Ritardo prima del tentativo numero `attempt` (1 = primo retry dopo il primo fallimento).

    Esponenziale (`base * 2^(attempt-1)`, tetto a `max_delay_s`) più jitter (PLAN §8:
    "retry con exponential backoff + jitter"): "equal" tiene metà del ritardo fissa e
    randomizza l'altra metà (AWS, "Exponential Backoff and Jitter"), così i tentativi
    restano scaglionati ma non si azzerano mai come con "full".
    """
    if attempt < 1:
        raise ValueError("attempt deve essere >= 1")
    # base float (non int): `int ** int` è tipizzato Any in typeshed (può restituire float
    # se l'esponente è negativo), e propagherebbe Any fino al valore restituito.
    capped = min(policy.max_delay_s, policy.base_delay_s * (2.0 ** (attempt - 1)))
    if policy.jitter is Jitter.NONE:
        return capped
    if policy.jitter is Jitter.FULL:
        return rng(0, capped)
    return capped / 2 + rng(0, capped / 2)

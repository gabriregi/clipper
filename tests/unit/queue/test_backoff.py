from __future__ import annotations

from pathlib import Path

import pytest

from clipper.queue.backoff import BackoffPolicy, Jitter, compute_delay

ROOT = Path(__file__).resolve().parents[3]


def policy(jitter: Jitter = Jitter.NONE, max_delay_s: float = 300.0) -> BackoffPolicy:
    return BackoffPolicy(max_attempts=5, base_delay_s=2.0, max_delay_s=max_delay_s, jitter=jitter)


def test_config_from_repo() -> None:
    p = BackoffPolicy.from_config(ROOT / "config")
    assert p == BackoffPolicy(
        max_attempts=5, base_delay_s=2.0, max_delay_s=300.0, jitter=Jitter.EQUAL
    )


def test_no_jitter_doubles_each_attempt() -> None:
    delays = [compute_delay(a, policy()) for a in range(1, 5)]
    assert delays == [2.0, 4.0, 8.0, 16.0]


def test_delay_is_capped() -> None:
    assert compute_delay(10, policy(max_delay_s=50.0)) == 50.0


def test_attempt_below_one_is_rejected() -> None:
    with pytest.raises(ValueError, match="attempt"):
        compute_delay(0, policy())


@pytest.mark.parametrize("jitter", [Jitter.FULL, Jitter.EQUAL])
def test_jitter_uses_injected_rng(jitter: Jitter) -> None:
    calls: list[tuple[float, float]] = []

    def rng(lo: float, hi: float) -> float:
        calls.append((lo, hi))
        return hi  # bordo massimo: rende il risultato deterministico

    delay = compute_delay(3, policy(jitter=jitter), rng=rng)
    capped = 2.0 * 2**2  # 8.0
    if jitter is Jitter.FULL:
        assert calls == [(0, capped)]
        assert delay == capped
    else:
        assert calls == [(0, capped / 2)]
        assert delay == capped


def test_full_jitter_can_reach_zero() -> None:
    assert compute_delay(3, policy(jitter=Jitter.FULL), rng=lambda lo, hi: lo) == 0.0


def test_equal_jitter_never_goes_below_half() -> None:
    delay = compute_delay(3, policy(jitter=Jitter.EQUAL), rng=lambda lo, hi: lo)
    assert delay == pytest.approx(4.0)  # metà di 8.0


def test_increasing_failures_increase_the_floor_of_the_delay() -> None:
    """Con backoff crescente, il ritardo minimo possibile (jitter=0) cresce a ogni fallimento."""
    floors = [
        compute_delay(a, policy(jitter=Jitter.EQUAL), rng=lambda lo, hi: lo) for a in range(1, 5)
    ]
    assert floors == sorted(floors)
    assert len(set(floors)) == len(floors)

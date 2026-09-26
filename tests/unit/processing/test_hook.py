from __future__ import annotations

import pytest

from clipper.processing.hook import ColdOpen, needs_cold_open, plan_cold_open

START_THRESHOLD = 3.0
COLD_OPEN_S = 2.5


@pytest.mark.parametrize(
    ("candidate_start_ms", "best_moment_ms", "expected"),
    [
        (0, 0, False),
        (0, 2_900, False),
        (0, 3_001, True),
        (10_000, 12_500, False),  # 2.5s dopo l'inizio: sotto soglia
        (10_000, 14_000, True),
    ],
)
def test_needs_cold_open(candidate_start_ms: int, best_moment_ms: int, expected: bool) -> None:
    assert needs_cold_open(candidate_start_ms, best_moment_ms, START_THRESHOLD) is expected


def test_no_cold_open_when_best_moment_is_the_start() -> None:
    assert plan_cold_open(0, 30_000, 500, COLD_OPEN_S, START_THRESHOLD) is None


def test_cold_open_centered_on_best_moment() -> None:
    result = plan_cold_open(0, 30_000, 15_000, COLD_OPEN_S, START_THRESHOLD)
    assert result == ColdOpen(13_750, 16_250)
    assert result.duration_ms == 2_500


def test_cold_open_clamped_to_segment_start() -> None:
    """Una finestra più larga della soglia di attivazione può sporgere oltre l'inizio del
    segmento: qui serve config con cold_open_s/2 > start_threshold_s per osservarlo."""
    result = plan_cold_open(
        0, 30_000, best_moment_ms=1_500, cold_open_s=10.0, start_threshold_s=1.0
    )
    assert result is not None
    assert result.start_ms == 0
    assert result.end_ms == 10_000


def test_cold_open_clamped_to_segment_end() -> None:
    result = plan_cold_open(0, 30_000, 29_500, COLD_OPEN_S, START_THRESHOLD)
    assert result is not None
    assert result.end_ms == 30_000
    assert result.start_ms == 27_500


def test_cold_open_never_longer_than_the_segment() -> None:
    result = plan_cold_open(0, 1_000, 500, 2.5, 0.0)
    assert result == ColdOpen(0, 1_000)


def test_rejects_empty_or_inverted_segment() -> None:
    with pytest.raises(ValueError, match="end_ms"):
        plan_cold_open(1_000, 1_000, 1_000, COLD_OPEN_S, START_THRESHOLD)
    with pytest.raises(ValueError, match="end_ms"):
        plan_cold_open(2_000, 1_000, 1_500, COLD_OPEN_S, START_THRESHOLD)


@pytest.mark.parametrize("best_moment_ms", [-1, 30_001])
def test_rejects_best_moment_outside_segment(best_moment_ms: int) -> None:
    with pytest.raises(ValueError, match="segmento"):
        plan_cold_open(0, 30_000, best_moment_ms, COLD_OPEN_S, START_THRESHOLD)


def test_cold_open_stays_inside_segment_bounds_property() -> None:
    for best_moment_ms in range(0, 30_001, 137):
        result = plan_cold_open(0, 30_000, best_moment_ms, COLD_OPEN_S, START_THRESHOLD)
        if result is not None:
            assert result.start_ms >= 0
            assert result.end_ms <= 30_000
            assert result.start_ms < result.end_ms

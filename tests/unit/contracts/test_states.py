from __future__ import annotations

import itertools
import os
import subprocess
import sys

import pytest

from clipper.contracts import (
    ALLOWED_TRANSITIONS,
    TERMINAL_STATES,
    ClipState,
    IllegalTransitionError,
    Stage,
    can_transition,
    idempotency_key,
    transition,
)

S = ClipState

# Tabella attesa scritta a mano, indipendente dall'implementazione (ADR 0002).
EXPECTED_LEGAL: set[tuple[ClipState, ClipState]] = {
    (S.DISCOVERED, S.ACQUIRED),
    (S.DISCOVERED, S.REJECTED),
    (S.DISCOVERED, S.FAILED),
    (S.ACQUIRED, S.CLIPPED),
    (S.ACQUIRED, S.FAILED),
    (S.CLIPPED, S.SCORED),
    (S.CLIPPED, S.FAILED),
    (S.SCORED, S.APPROVED),
    (S.SCORED, S.IN_REVIEW),
    (S.SCORED, S.REJECTED),
    (S.SCORED, S.FAILED),
    (S.IN_REVIEW, S.APPROVED),
    (S.IN_REVIEW, S.REJECTED),
    (S.IN_REVIEW, S.FAILED),
    (S.APPROVED, S.SCHEDULED),
    (S.APPROVED, S.REJECTED),
    (S.APPROVED, S.FAILED),
    (S.SCHEDULED, S.PUBLISHED),
    (S.SCHEDULED, S.APPROVED),
    (S.SCHEDULED, S.FAILED),
    (S.PUBLISHED, S.MEASURED),
    (S.FAILED, S.DISCOVERED),
    (S.FAILED, S.ACQUIRED),
    (S.FAILED, S.CLIPPED),
    (S.FAILED, S.SCORED),
    (S.FAILED, S.APPROVED),
    (S.FAILED, S.SCHEDULED),
}
ALL_PAIRS = list(itertools.product(ClipState, repeat=2))
ILLEGAL = [p for p in ALL_PAIRS if p not in EXPECTED_LEGAL]


def test_every_state_has_an_entry() -> None:
    assert set(ALLOWED_TRANSITIONS) == set(ClipState)


def test_table_matches_expected() -> None:
    actual = {(a, b) for a, targets in ALLOWED_TRANSITIONS.items() for b in targets}
    assert actual == EXPECTED_LEGAL


@pytest.mark.parametrize(("current", "target"), sorted(EXPECTED_LEGAL))
def test_legal_transition(current: ClipState, target: ClipState) -> None:
    assert can_transition(current, target)
    assert transition(current, target) is target


@pytest.mark.parametrize(("current", "target"), ILLEGAL)
def test_illegal_transition_raises(current: ClipState, target: ClipState) -> None:
    assert not can_transition(current, target)
    with pytest.raises(IllegalTransitionError) as exc:
        transition(current, target)
    assert exc.value.current is current
    assert exc.value.target is target
    assert f"{current} -> {target}" in str(exc.value)


def test_no_self_transitions() -> None:
    assert all(s not in ALLOWED_TRANSITIONS[s] for s in ClipState)


def test_terminal_states_have_no_exit() -> None:
    assert {S.REJECTED, S.MEASURED} == TERMINAL_STATES
    assert all(not ALLOWED_TRANSITIONS[s] for s in TERMINAL_STATES)


def test_every_working_state_can_fail() -> None:
    working = set(ClipState) - TERMINAL_STATES - {S.FAILED, S.PUBLISHED}
    assert all(S.FAILED in ALLOWED_TRANSITIONS[s] for s in working)


def test_happy_path_is_reachable() -> None:
    path = [S.DISCOVERED, S.ACQUIRED, S.CLIPPED, S.SCORED, S.IN_REVIEW, S.APPROVED]
    path += [S.SCHEDULED, S.PUBLISHED, S.MEASURED]
    state = path[0]
    for nxt in path[1:]:
        state = transition(state, nxt)
    assert state is S.MEASURED


def test_table_is_read_only() -> None:
    with pytest.raises(TypeError):
        ALLOWED_TRANSITIONS[S.MEASURED] = frozenset({S.FAILED})  # type: ignore[index]


# --- idempotency_key ---------------------------------------------------------

GOLDEN = "processing:" + "a7a61cf74dbafe370acf9978d3d432c15a6bc5b1f932157472af199e97d96333"


def test_key_is_deterministic() -> None:
    a = idempotency_key("vid123", Stage.PROCESSING, "v1", "extra")
    b = idempotency_key("vid123", "processing", "v1", "extra")
    assert a == b
    assert a.startswith("processing:")
    assert len(a.split(":", 1)[1]) == 64


def test_key_matches_documented_formula() -> None:
    import hashlib

    digest = hashlib.sha256(b'["vid123","processing","v1"]').hexdigest()
    assert idempotency_key("vid123", "processing", "v1") == f"processing:{digest}"


def test_key_golden_value() -> None:
    assert idempotency_key("vid123", "processing", "v1") == GOLDEN


def test_key_stable_across_processes() -> None:
    code = (
        "from clipper.contracts import idempotency_key;"
        "print(idempotency_key('vid123', 'processing', 'v1'))"
    )
    outputs = {
        subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            text=True,
            check=True,
            env={**os.environ, "PYTHONHASHSEED": seed},
        ).stdout.strip()
        for seed in ("0", "1", "12345")
    }
    assert outputs == {GOLDEN}


@pytest.mark.parametrize(
    "args",
    [
        ("vid124", "processing", "v1"),
        ("vid123", "quality", "v1"),
        ("vid123", "processing", "v2"),
        ("vid123", "processing", "v1", "x"),
    ],
)
def test_key_changes_with_every_component(args: tuple[str, ...]) -> None:
    assert idempotency_key(*args) != GOLDEN


def test_key_components_are_not_ambiguous() -> None:
    assert idempotency_key("a", "s", "v", "b:c", "d") != idempotency_key("a", "s", "v", "b", "c:d")
    assert idempotency_key("a", "s", "v", "b,c") != idempotency_key("a", "s", "v", "b", "c")


def test_extra_order_matters() -> None:
    assert idempotency_key("a", "s", "v", "x", "y") != idempotency_key("a", "s", "v", "y", "x")


@pytest.mark.parametrize(
    "args", [("", "s", "v"), ("a", "", "v"), ("a", "s", " "), ("a", "s", "v", "")]
)
def test_key_rejects_empty_components(args: tuple[str, ...]) -> None:
    with pytest.raises(ValueError, match="vuota"):
        idempotency_key(*args)

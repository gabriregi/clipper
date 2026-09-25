"""State machine delle clip e chiavi di idempotenza.

Ogni cambio di stato passa da `transition()`: mai scrivere lo stato direttamente.
La tabella delle transizioni è motivata in docs/decisions/0002-contratti.md.
"""

from __future__ import annotations

import hashlib
import json
from enum import StrEnum
from types import MappingProxyType
from typing import Final


class ClipState(StrEnum):
    DISCOVERED = "DISCOVERED"
    ACQUIRED = "ACQUIRED"
    CLIPPED = "CLIPPED"
    SCORED = "SCORED"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    IN_REVIEW = "IN_REVIEW"
    SCHEDULED = "SCHEDULED"
    PUBLISHED = "PUBLISHED"
    MEASURED = "MEASURED"
    FAILED = "FAILED"


class Stage(StrEnum):
    """Stadi della pipeline (PLAN §1), usati nelle chiavi di idempotenza e nei log."""

    INGESTION = "ingestion"
    ACQUISITION = "acquisition"
    PROCESSING = "processing"
    QUALITY = "quality"
    REVIEW = "review"
    METADATA = "metadata"
    SCHEDULING = "scheduling"
    PUBLISH = "publish"
    ANALYTICS = "analytics"


_S = ClipState

# Stati da cui un job fallito può ripartire: l'ingresso di ciascuno stadio.
RETRY_ENTRY_STATES: Final = frozenset(
    {_S.DISCOVERED, _S.ACQUIRED, _S.CLIPPED, _S.SCORED, _S.APPROVED, _S.SCHEDULED}
)

TERMINAL_STATES: Final = frozenset({_S.REJECTED, _S.MEASURED})

ALLOWED_TRANSITIONS: Final[MappingProxyType[ClipState, frozenset[ClipState]]] = MappingProxyType(
    {
        _S.DISCOVERED: frozenset({_S.ACQUIRED, _S.REJECTED, _S.FAILED}),
        _S.ACQUIRED: frozenset({_S.CLIPPED, _S.FAILED}),
        _S.CLIPPED: frozenset({_S.SCORED, _S.FAILED}),
        _S.SCORED: frozenset({_S.APPROVED, _S.IN_REVIEW, _S.REJECTED, _S.FAILED}),
        _S.IN_REVIEW: frozenset({_S.APPROVED, _S.REJECTED, _S.FAILED}),
        _S.APPROVED: frozenset({_S.SCHEDULED, _S.REJECTED, _S.FAILED}),
        _S.SCHEDULED: frozenset({_S.PUBLISHED, _S.APPROVED, _S.FAILED}),
        _S.PUBLISHED: frozenset({_S.MEASURED}),
        _S.MEASURED: frozenset(),
        _S.REJECTED: frozenset(),
        _S.FAILED: RETRY_ENTRY_STATES,
    }
)


class IllegalTransitionError(ValueError):
    def __init__(self, current: ClipState, target: ClipState) -> None:
        allowed = ", ".join(sorted(ALLOWED_TRANSITIONS[current])) or "nessuna (stato finale)"
        super().__init__(f"transizione illegale {current} -> {target}; ammesse: {allowed}")
        self.current = current
        self.target = target


def can_transition(current: ClipState, target: ClipState) -> bool:
    return target in ALLOWED_TRANSITIONS[current]


def transition(current: ClipState, target: ClipState) -> ClipState:
    """Restituisce `target` se la transizione è ammessa, altrimenti solleva."""
    if not can_transition(current, target):
        raise IllegalTransitionError(current, target)
    return target


def idempotency_key(source_video_id: str, stage: str, version: str, *extra: str) -> str:
    """Chiave deterministica `<stage>:<sha256>` per job e publish.

    Dipende solo dagli argomenti (mai da `hash()`), quindi è stabile tra processi e run.
    Le componenti sono codificate in JSON prima dell'hash, così `("a:b", "c")` e
    `("a", "b:c")` producono chiavi diverse.
    """
    parts = [source_video_id, stage, version, *extra]
    for part in parts:
        if not isinstance(part, str) or not part.strip():
            raise ValueError(f"componente della chiave vuota o non stringa: {part!r}")
    payload = json.dumps([str(p) for p in parts], ensure_ascii=True, separators=(",", ":"))
    digest = hashlib.sha256(payload.encode("ascii")).hexdigest()
    return f"{stage}:{digest}"

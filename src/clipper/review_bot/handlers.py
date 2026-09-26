"""Logica del bot di review (PLAN §5): Approva/Scarta/Modifica titolo, timeout col default.

Solo qui si tocca il DB; `app.py` fa da collante con `python-telegram-bot`, `formatting.py`
produce testo e tastiera. Ogni funzione prende un `TelegramClient` e una `Session`: si testa
con un doppio in memoria, senza toccare né Telegram né un DB vero.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import structlog
from sqlalchemy.orm import Session

from clipper.contracts import ClipState, ScoredClip
from clipper.db import repository as repo
from clipper.db.models import ReviewDecision
from clipper.review_bot.client import TelegramClient
from clipper.review_bot.formatting import (
    APPROVE_ACTION,
    EDIT_TITLE_ACTION,
    REJECT_ACTION,
    build_review_card,
    format_decision_outcome,
    format_dlq_alert,
    format_timeout_outcome,
    format_title_applied,
    format_title_prompt,
)
from clipper.settings import load_yaml_config

log = structlog.get_logger(__name__)

_ACTION_TO_STATE = {APPROVE_ACTION: ClipState.APPROVED, REJECT_ACTION: ClipState.REJECTED}
_ACTION_TO_DECISION = {APPROVE_ACTION: ReviewDecision.APPROVE, REJECT_ACTION: ReviewDecision.REJECT}


class UnknownActionError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class ReviewConfig:
    timeout_s: float
    default_decision: str

    def __post_init__(self) -> None:
        if self.default_decision not in _ACTION_TO_STATE:
            raise ValueError(f"default_decision non valido: {self.default_decision!r}")

    @classmethod
    def from_config(cls, config_dir: Path | None = None) -> ReviewConfig:
        data = load_yaml_config("review", config_dir)
        return cls(
            timeout_s=float(data["timeout_s"]), default_decision=str(data["default_decision"])
        )


def parse_callback_data(data: str) -> tuple[str, str]:
    action, _, clip_id = data.partition(":")
    if not action or not clip_id:
        raise UnknownActionError(f"callback_data malformato: {data!r}")
    return action, clip_id


async def send_review_request(
    client: TelegramClient,
    session: Session,
    chat_id: int,
    clip: ScoredClip,
    watch_url: str | None = None,
    now: datetime | None = None,
) -> int:
    """Manda la card e porta la clip a IN_REVIEW (PLAN §5, la fascia intermedia di score)."""
    now = now or datetime.now(UTC)
    card = build_review_card(clip, watch_url)
    message_id = await client.send_message(chat_id, card.text, card.keyboard)
    repo.transition_clip(session, clip.clip_id, ClipState.IN_REVIEW)
    repo.set_review_requested_at(session, clip.clip_id, now)
    log.info("review_requested", clip_id=clip.clip_id, message_id=message_id)
    return message_id


async def handle_callback(
    client: TelegramClient,
    session: Session,
    *,
    callback_query_id: str,
    chat_id: int,
    message_id: int,
    callback_data: str,
    reviewer: str | None,
) -> None:
    """Il tap su un bottone della card (PLAN §5: Approva/Scarta/Modifica titolo)."""
    action, clip_id = parse_callback_data(callback_data)
    if action == EDIT_TITLE_ACTION:
        repo.record_review(
            session, clip_id, ReviewDecision.EDIT_TITLE, machine_score=None, reviewer=reviewer
        )
        await client.answer_callback_query(callback_query_id)
        await client.edit_message_text(chat_id, message_id, format_title_prompt(clip_id))
        return
    if action not in _ACTION_TO_STATE:
        raise UnknownActionError(f"azione sconosciuta: {action!r}")
    repo.record_review(
        session, clip_id, _ACTION_TO_DECISION[action], machine_score=None, reviewer=reviewer
    )
    repo.transition_clip(session, clip_id, _ACTION_TO_STATE[action])
    await client.answer_callback_query(callback_query_id)
    await client.edit_message_text(chat_id, message_id, format_decision_outcome(action, clip_id))


async def apply_title_edit(
    client: TelegramClient,
    session: Session,
    *,
    chat_id: int,
    message_id: int,
    clip_id: str,
    new_title: str,
    reviewer: str | None,
) -> None:
    """La risposta di testo dopo "Modifica titolo": registra il titolo e approva.

    Applicare il titolo ai metadata veri della clip è compito di WP-15 (non ancora
    costruito, non genera ancora `ClipMetadata`): qui il titolo corretto va solo in
    `reviews.note` come traccia per quando quello stadio esisterà.
    """
    repo.record_review(
        session,
        clip_id,
        ReviewDecision.EDIT_TITLE,
        machine_score=None,
        reviewer=reviewer,
        note=new_title,
    )
    repo.transition_clip(session, clip_id, ClipState.APPROVED)
    await client.edit_message_text(chat_id, message_id, format_title_applied(clip_id, new_title))


async def apply_timeout_defaults(
    client: TelegramClient,
    session: Session,
    chat_id: int,
    config: ReviewConfig,
    now: datetime | None = None,
) -> list[str]:
    """Applica l'azione di default alle clip il cui timeout di review è scaduto (PLAN §5).

    Non modifica la card originale (non teniamo `message_id` per clip): manda un messaggio
    nuovo nella stessa chat di review.
    """
    now = now or datetime.now(UTC)
    due = repo.clips_due_for_review_timeout(session, config.timeout_s, now)
    for row in due:
        repo.record_review(
            session,
            row.clip_id,
            ReviewDecision.TIMEOUT_DEFAULT,
            machine_score=row.score,
            reviewer=None,
        )
        repo.transition_clip(session, row.clip_id, _ACTION_TO_STATE[config.default_decision])
        await client.send_message(
            chat_id, format_timeout_outcome(row.clip_id, config.default_decision)
        )
        log.info(
            "review_timeout_applied", clip_id=row.clip_id, default_decision=config.default_decision
        )
    return [row.clip_id for row in due]


async def send_dlq_alert(
    client: TelegramClient,
    chat_id: int,
    stage: str,
    idempotency_key: str,
    attempts: int,
    error: str,
) -> None:
    """Alert per un job finito in dead-letter queue (PLAN §8, WP-04)."""
    await client.send_message(chat_id, format_dlq_alert(stage, idempotency_key, attempts, error))

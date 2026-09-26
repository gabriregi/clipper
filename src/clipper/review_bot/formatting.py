"""Testo e tastiera della card di review (PLAN §5), senza dipendere da `python-telegram-bot`:
solo stringhe e tuple, così si testano senza costruire nessun oggetto della libreria.
"""

from __future__ import annotations

from dataclasses import dataclass

from clipper.contracts import ScoredClip

APPROVE_ACTION = "approve"
REJECT_ACTION = "reject"
EDIT_TITLE_ACTION = "edit_title"


@dataclass(frozen=True, slots=True)
class InlineButton:
    text: str
    callback_data: str


# Una tupla di righe, ogni riga una tupla di bottoni: stesso layout di `InlineKeyboardMarkup`.
InlineKeyboard = tuple[tuple[InlineButton, ...], ...]


@dataclass(frozen=True, slots=True)
class ReviewCard:
    text: str
    keyboard: InlineKeyboard


def _callback(action: str, clip_id: str) -> str:
    return f"{action}:{clip_id}"


def review_keyboard(clip_id: str) -> InlineKeyboard:
    return (
        (
            InlineButton("✅ Approva", _callback(APPROVE_ACTION, clip_id)),
            InlineButton("❌ Scarta", _callback(REJECT_ACTION, clip_id)),
        ),
        (InlineButton("✏️ Modifica titolo", _callback(EDIT_TITLE_ACTION, clip_id)),),
    )


def build_review_card(clip: ScoredClip, watch_url: str | None = None) -> ReviewCard:
    """La card per una clip in fascia di review (PLAN §5: score tra le due soglie)."""
    duration_s = clip.candidate.duration_ms / 1000
    lines = [
        f"🎬 Clip {clip.clip_id}",
        f"Punteggio: {clip.score:.0f}/100",
        f"Durata: {duration_s:.0f}s",
        "",
        clip.candidate.text[:400],
    ]
    if not clip.checks_passed:
        failed = [c.name for c in clip.check_results if not c.passed]
        lines += ["", f"⚠️ Check falliti: {', '.join(failed)}"]
    if watch_url:
        lines += ["", f"Guarda: {watch_url}"]
    return ReviewCard(text="\n".join(lines), keyboard=review_keyboard(clip.clip_id))


def format_decision_outcome(action: str, clip_id: str) -> str:
    labels = {
        APPROVE_ACTION: "✅ Approvata",
        REJECT_ACTION: "❌ Scartata",
    }
    return f"{labels.get(action, action)} — {clip_id}"


def format_title_prompt(clip_id: str) -> str:
    return f"Rispondi a questo messaggio con il titolo corretto per {clip_id}."


def format_title_applied(clip_id: str, new_title: str) -> str:
    return f"✏️ Titolo aggiornato per {clip_id}: {new_title}\n✅ Approvata"


def format_timeout_outcome(clip_id: str, default_decision: str) -> str:
    verb = "approvata" if default_decision == APPROVE_ACTION else "scartata"
    return f"⏱️ Timeout su {clip_id}: {verb} automaticamente (nessuna risposta dal reviewer)."


def format_dlq_alert(stage: str, idempotency_key: str, attempts: int, error: str) -> str:
    return (
        f"🚨 Job in dead-letter: {stage}\n"
        f"chiave: {idempotency_key}\n"
        f"tentativi: {attempts}\n"
        f"errore: {error[:500]}"
    )

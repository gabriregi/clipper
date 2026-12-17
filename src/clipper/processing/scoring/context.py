"""Riassunto del video intero: il contesto che manca a chi vede solo un segmento (ADR 0023).

Il giudice, la rifinitura dei tagli e i testi del post vedono ciascuno 25–60 s di
trascrizione: senza sapere di cosa parla il video non possono accorgersi che "it" o "the
desk" non si capiscono, né scrivere un titolo che dica cosa si sta guardando. Una chiamata
LLM in più per video, sull'inizio della trascrizione, dove di solito c'è la premessa.
"""

from __future__ import annotations

from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict

from clipper.contracts import LLMProvider, Transcript
from clipper.language import language_name

CONTEXT_SYSTEM = """\
Ricevi la trascrizione di un video di un creator. Descrivi il video a un editor che deve \
ritagliarne delle clip e non l'ha visto.
- subject: il soggetto principale in poche parole, come lo diresti a chi non sa nulla \
(es. "a desk that wirelessly charges your phone anywhere, built by the creator").
- summary: 2-3 frasi: la premessa (perché il creator lo fa), cosa succede, come finisce.
Usa solo quello che c'è nella trascrizione. Scrivi in {language}.
Rispondi solo con l'oggetto JSON richiesto."""

CONTEXT_USER = """\
Trascrizione{truncated}:
\"\"\"{text}\"\"\""""


class VideoSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    subject: str
    summary: str


@dataclass(frozen=True, slots=True)
class ContextConfig:
    enabled: bool
    # Tetto alla trascrizione mandata al modello: si tiene l'inizio, dove c'è la premessa.
    max_transcript_chars: int

    def __post_init__(self) -> None:
        if self.max_transcript_chars <= 0:
            raise ValueError("context.max_transcript_chars deve essere > 0")


def transcript_text(transcript: Transcript) -> str:
    return " ".join(w.word.strip() for w in transcript.words if w.word.strip())


def summarize_video(
    llm: LLMProvider, transcript: Transcript, config: ContextConfig
) -> VideoSummary:
    """Una chiamata LLM; `LLMUnavailableError` e `LLMOutputError` passano al chiamante."""
    text = transcript_text(transcript)
    truncated = len(text) > config.max_transcript_chars
    if truncated:
        text = text[: config.max_transcript_chars].rstrip() + " …"
    system = CONTEXT_SYSTEM.format(
        language=language_name(transcript.language) or "la lingua della trascrizione"
    )
    user = CONTEXT_USER.format(truncated=" (solo l'inizio)" if truncated else "", text=text)
    return llm.generate_json(system, user, VideoSummary)


def context_line(summary: VideoSummary | None) -> str:
    """Il riassunto in una riga da mettere nei prompt, o stringa vuota."""
    if summary is None:
        return ""
    return f"{summary.subject.strip()}. {summary.summary.strip()}".strip(". ")

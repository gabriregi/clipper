"""Rifinitura dei tagli con l'LLM (ADR 0016).

I candidati nascono da regole geometriche (confini di frase + limiti di durata), quindi spesso
iniziano con una frase che rimanda al contesto ("Now with…", "come dicevo") o finiscono prima
del payoff. Per le migliori `top_m` clip giudicate si mostrano all'LLM le frasi numerate
di una finestra più larga (con `context_before_s`/`context_after_s` di margine) e gli si
chiede di scegliere la frase di inizio e quella di fine. Il candidato rifinito viene
rivalutato e sostituisce l'originale solo se il suo score è più alto.

I tagli restano sempre su confini di parola (inizio della prima parola, fine dell'ultima),
come in `generate_candidates`: il vincolo "mai a metà parola" vale anche qui.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import structlog
from pydantic import BaseModel, ConfigDict, Field

from clipper.contracts import Candidate, LLMProvider, Transcript, Word
from clipper.llm.base import LLMOutputError
from clipper.processing.candidates import is_sentence_end
from clipper.processing.scoring.config import ScoringConfig
from clipper.processing.scoring.judge import truncate
from clipper.processing.scoring.ranking import (
    RankedClip,
    clip_id,
    make_ranked,
    sort_key,
    try_judge,
)
from clipper.processing.scoring.signals import SignalContext

log = structlog.get_logger(__name__)

REFINE_SYSTEM = """\
Sei l'editor di un creator che ritaglia i propri video lunghi in clip verticali \
(YouTube Shorts, TikTok, Reels). Ricevi le frasi numerate di un passaggio del video, con \
i tempi in secondi. Scegli la frase di inizio e la frase di fine della clip migliore \
che si può ricavare da quel passaggio.

Regole:
- L'inizio deve reggersi da solo e agganciare subito: una domanda, un'affermazione forte o \
l'inizio di una storia. Chi guarda non ha visto il resto del video: meglio partire una o \
due frasi prima, dove si dice di cosa si parla, che da "it", "this", "the desk", "two \
hours later". Scarta frasi che rimandano a cose dette prima ("come dicevo", "questo", \
"now with…", "so…").
- La fine deve contenere il payoff: la risposta, la rivelazione, la battuta o la frase \
che chiude il ragionamento. Non fermarti prima della conclusione.
- La durata (fine dell'ultima frase meno inizio della prima) deve stare tra \
{min_s:.0f} e {max_s:.0f} secondi.
Rispondi solo con l'oggetto JSON richiesto; in `reason` spiega la scelta in una frase."""

REFINE_USER = """\
{context}Frasi del passaggio:
{lines}"""

CONTEXT = "Il video intero (chi guarda la clip NON lo conosce): {context}\n"


class BoundaryChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start_sentence: int = Field(ge=1)
    end_sentence: int = Field(ge=1)
    reason: str


@dataclass(frozen=True, slots=True)
class Sentence:
    first: int  # indice della prima parola nel transcript
    last: int  # indice dell'ultima parola (inclusa)
    start: float
    end: float
    text: str


def sentence_spans(words: Sequence[Word]) -> list[Sentence]:
    """Le frasi del transcript, divise sulla punteggiatura finale di `is_sentence_end`."""
    spans: list[Sentence] = []
    first = 0
    for i, w in enumerate(words):
        if is_sentence_end(w.word) or i == len(words) - 1:
            chunk = words[first : i + 1]
            text = " ".join(x.word.strip() for x in chunk if x.word.strip())
            spans.append(Sentence(first, i, words[first].start, w.end, text))
            first = i + 1
    return spans


def window_sentences(
    sentences: Sequence[Sentence], cand: Candidate, before_s: float, after_s: float
) -> list[Sentence]:
    """Le frasi che toccano `[inizio - before_s, fine + after_s]` del candidato."""
    lo = cand.start_ms / 1000 - before_s
    hi = cand.end_ms / 1000 + after_s
    return [s for s in sentences if s.end > lo and s.start < hi]


def refine_prompt(window: Sequence[Sentence], max_chars: int, video_context: str = "") -> str:
    lines = "\n".join(
        f"[{n}] {s.start:.1f}-{s.end:.1f}s: {s.text}" for n, s in enumerate(window, start=1)
    )
    return REFINE_USER.format(
        context=CONTEXT.format(context=video_context) if video_context else "",
        lines=truncate(lines, max_chars),
    )


def candidate_from_choice(
    words: Sequence[Word],
    window: Sequence[Sentence],
    choice: BoundaryChoice,
    min_s: float,
    max_s: float,
) -> Candidate | None:
    """Il candidato scelto dall'LLM, o None se le frasi non esistono o la durata è fuori."""
    if not 1 <= choice.start_sentence <= choice.end_sentence <= len(window):
        return None
    first = window[choice.start_sentence - 1]
    last = window[choice.end_sentence - 1]
    if not min_s <= last.end - first.start <= max_s:
        return None
    chunk = words[first.first : last.last + 1]
    return Candidate(
        start_ms=round(first.start * 1000),
        end_ms=round(last.end * 1000),
        text=" ".join(w.word.strip() for w in chunk if w.word.strip()),
    )


def refine_top(
    ranked: Sequence[RankedClip],
    transcript: Transcript,
    config: ScoringConfig,
    *,
    min_duration_s: float,
    max_duration_s: float,
    llm: LLMProvider,
    loudness: Sequence[float] | None = None,
    video_context: str = "",
) -> list[RankedClip]:
    """`ranked` con le migliori `top_m` clip giudicate eventualmente rifinite, riordinato.

    Al più 2 chiamate LLM per clip (scelta dei tagli + rivalutazione).
    `LLMUnavailableError` non viene intercettato, come in `score_candidates`.
    """
    refine = config.refine
    if not (refine.enabled and config.llm_enabled and refine.top_m > 0):
        return list(ranked)
    words = transcript.words
    sentences = sentence_spans(words)
    ctx = SignalContext.build(transcript, loudness, config.signals)
    system = REFINE_SYSTEM.format(min_s=min_duration_s, max_s=max_duration_s)

    result = list(ranked)
    targets = [r for r in ranked if r.judged][: refine.top_m]
    for item in targets:
        window = window_sentences(
            sentences, item.candidate, refine.context_before_s, refine.context_after_s
        )
        if len(window) < 2:
            continue
        cid = item.clip.clip_id
        try:
            choice = llm.generate_json(
                system,
                refine_prompt(window, config.max_transcript_chars, video_context),
                BoundaryChoice,
            )
        except LLMOutputError as exc:
            log.warning(
                "refine_invalid", stage="processing", clip_id=cid, error=exc.last_error[:200]
            )
            continue
        new = candidate_from_choice(words, window, choice, min_duration_s, max_duration_s)
        if new is None or (new.start_ms, new.end_ms) == (
            item.candidate.start_ms,
            item.candidate.end_ms,
        ):
            continue
        verdict = try_judge(llm, new, transcript, config, video_context)
        if verdict is None:
            continue
        refined = make_ranked(transcript, new, ctx, config, verdict, refined_from=item.candidate)
        log.info(
            "refine_result",
            stage="processing",
            clip_id=cid,
            refined_clip_id=clip_id(transcript.source_video_id, new),
            old_score=item.clip.score,
            new_score=refined.clip.score,
        )
        if refined.clip.score > item.clip.score:
            result[result.index(item)] = refined

    result.sort(key=sort_key)
    return result

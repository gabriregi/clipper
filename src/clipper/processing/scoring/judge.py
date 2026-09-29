"""Giudizio LLM sui top-K candidati (PLAN §4b.4): hook, coerenza, picco emotivo, payoff.

Passa da `LLMProvider.generate_json`, quindi eredita validazione Pydantic e retry con
l'errore nel prompt (ADR 0006). Lo schema è locale allo scoring, non un contratto: verso
gli altri stadi escono solo i campi di `SubScores`.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from clipper.contracts import Candidate, LLMProvider, SubScores

JUDGE_SYSTEM = """\
Sei l'editor di un canale di clip brevi (YouTube Shorts, TikTok, Reels).
Ricevi la trascrizione di un segmento di un video lungo e valuti se funziona come clip \
verticale autonoma. Il transcript può essere in qualsiasi lingua: valutalo nella sua lingua.

Dai quattro voti interi da 0 a 100:
- hook_strength: le prime 1-2 frasi fermano lo scroll? 90+ = domanda, affermazione \
sorprendente o conflitto immediato; 30 = inizio piatto o a metà di un discorso.
- standalone_coherence: si capisce senza aver visto il resto del video? 90+ = contesto \
chiaro, nessun riferimento a cose non mostrate; 30 = pronomi o fatti che mancano.
- emotional_peak: c'è un momento forte (sorpresa, risata, tensione, entusiasmo)?
- payoff: il segmento chiude con una risposta, una rivelazione o una battuta? 30 = finisce \
a metà o senza conclusione.

Sii severo: la maggior parte dei segmenti presi a caso vale 30-60. \
In `reason` spiega in una frase il punto di forza o il difetto principale.
Rispondi solo con l'oggetto JSON richiesto."""

JUDGE_USER = """\
Durata del segmento: {duration_s:.0f} s
Trascrizione:
\"\"\"{text}\"\"\""""


class ClipJudgement(BaseModel):
    """Output strutturato del giudizio; i nomi seguono il PLAN §4b.4."""

    model_config = ConfigDict(extra="forbid")

    hook_strength: int = Field(ge=0, le=100)
    standalone_coherence: int = Field(ge=0, le=100)
    emotional_peak: int = Field(ge=0, le=100)
    payoff: int = Field(ge=0, le=100)
    reason: str

    def sub_scores(self, audio_peak: float | None) -> SubScores:
        return SubScores(
            hook_score=self.hook_strength,
            coherence_score=self.standalone_coherence,
            emotional_peak=self.emotional_peak,
            payoff=self.payoff,
            audio_peak=audio_peak,
        )


def judge_prompt(candidate: Candidate, max_chars: int) -> str:
    text = candidate.text
    if len(text) > max_chars:
        text = text[:max_chars].rstrip() + " …"
    return JUDGE_USER.format(duration_s=candidate.duration_ms / 1000, text=text)


def judge_candidate(llm: LLMProvider, candidate: Candidate, max_chars: int) -> ClipJudgement:
    """Una sola chiamata logica all'LLM (i retry di validazione li gestisce il provider)."""
    return llm.generate_json(JUDGE_SYSTEM, judge_prompt(candidate, max_chars), ClipJudgement)

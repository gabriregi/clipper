"""Giudizio LLM sui top-K candidati (PLAN §4b.4): hook, coerenza, picco, payoff, viralità.

Passa da `LLMProvider.generate_json`, quindi eredita validazione Pydantic e retry con
l'errore nel prompt (ADR 0006). Lo schema è locale allo scoring, non un contratto: verso
gli altri stadi escono solo i campi di `SubScores` (`virality` → `trend_score`, ADR 0016).
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from clipper.contracts import Candidate, LLMProvider, SubScores
from clipper.language import language_name

JUDGE_SYSTEM = """\
Sei l'editor di un creator che ritaglia i propri video lunghi in clip verticali \
(YouTube Shorts, TikTok, Reels). Ricevi la trascrizione di un segmento e decidi se, \
pubblicato da solo, può fermare lo scroll e farsi guardare fino alla fine. \
Il transcript può essere in qualsiasi lingua: valutalo nella sua lingua.

Voti interi da 0 a 100:
- hook_strength: le prime 1-2 frasi (3 secondi) fermano lo scroll? 90+ = domanda che \
apre una curiosità, affermazione controintuitiva o forte, conflitto, promessa concreta \
("ecco perché…", "nessuno ti dice che…"). 20 = saluti, "allora", "come dicevo", inizio a \
metà frase o che rimanda a qualcosa detto prima ("questo", "come abbiamo visto").
- standalone_coherence: chi scorre non ha visto il video: sa solo quello che dice il \
segmento e il titolo in sovrimpressione. Capisce entro 5 secondi di cosa si parla (qual è \
il soggetto, cosa sta succedendo)? 90+ = il segmento presenta da solo il soggetto; 60 = \
si capisce solo grazie a un buon titolo; 30 o meno = parte a metà di una storia ("it", \
"the desk", "two hours later", "press it") senza dire di cosa si tratta. Penalizza \
pronomi e riferimenti senza antecedente, termini mai spiegati, "prima vi ho detto".
- emotional_peak: c'è un momento forte (sorpresa, risata, tensione, rivelazione, \
vulnerabilità, entusiasmo)?
- payoff: la curiosità aperta dall'inizio si chiude? 90+ = risposta, twist, battuta finale \
o frase citabile. 20 = finisce a metà ragionamento o promette qualcosa che non arriva \
("ora vi faccio un esempio…").
- virality: probabilità complessiva che la clip performi sui social: condivisibile, \
commentabile, utile o sorprendente, con un messaggio chiaro in una frase. Penalizza \
contenuto generico, didattico senza tensione, promozionale ("iscrivetevi", sponsor) o \
che richiede il resto del video.

Sii severo e usa tutta la scala: un segmento preso a caso vale 30-50, solo quelli che \
condivideresti davvero superano 75. In `reason` scrivi in una frase il punto di forza \
principale e il difetto principale.

In `hook_text` scrivi il titolo da mostrare in sovrimpressione nei primi secondi: al \
massimo 8 parole, nella lingua del transcript. Deve dire di cosa si parla (il soggetto del \
video, se il segmento non lo nomina) e aprire una curiosità senza svelare il finale: chi \
guarda deve capire subito cosa sta vedendo. Su un video in cui il creator costruisce una \
scrivania, "I built a desk that charges anything" è meglio di "Charge 3 devices at once?". \
Niente hashtag, emoji o virgolette.
Rispondi solo con l'oggetto JSON richiesto."""

JUDGE_USER = """\
{context}Durata del segmento: {duration_s:.0f} s
Trascrizione del segmento:
\"\"\"{text}\"\"\"{language}"""

# La lingua del titolo va detta per nome: con "nella lingua del transcript" e il prompt in
# italiano, il modello a volte scrive il titolo in italiano su un video in inglese (ADR 0022).
LANGUAGE_LINE = "\nScrivi hook_text in {name}, la lingua della trascrizione."

# Il riassunto del video intero (ADR 0023): serve a giudicare cosa manca a chi vede solo il
# segmento, non a premiare il segmento per cose che non dice.
CONTEXT = """\
Il video intero da cui viene il segmento (chi guarda la clip NON lo conosce): {context}
"""


class ClipJudgement(BaseModel):
    """Output strutturato del giudizio; i nomi seguono il PLAN §4b.4."""

    model_config = ConfigDict(extra="forbid")

    hook_strength: int = Field(ge=0, le=100)
    standalone_coherence: int = Field(ge=0, le=100)
    emotional_peak: int = Field(ge=0, le=100)
    payoff: int = Field(ge=0, le=100)
    virality: int = Field(ge=0, le=100)
    reason: str
    # Titolo in sovrimpressione nei primi secondi (ADR 0017).
    hook_text: str

    def sub_scores(self, audio_peak: float | None) -> SubScores:
        return SubScores(
            hook_score=self.hook_strength,
            coherence_score=self.standalone_coherence,
            emotional_peak=self.emotional_peak,
            payoff=self.payoff,
            trend_score=self.virality,
            audio_peak=audio_peak,
        )


def truncate(text: str, max_chars: int) -> str:
    return text if len(text) <= max_chars else text[:max_chars].rstrip() + " …"


def judge_prompt(
    candidate: Candidate, max_chars: int, language: str | None = None, video_context: str = ""
) -> str:
    name = language_name(language)
    return JUDGE_USER.format(
        context=CONTEXT.format(context=video_context) if video_context else "",
        duration_s=candidate.duration_ms / 1000,
        text=truncate(candidate.text, max_chars),
        language=LANGUAGE_LINE.format(name=name) if name else "",
    )


def judge_candidate(
    llm: LLMProvider,
    candidate: Candidate,
    max_chars: int,
    language: str | None = None,
    video_context: str = "",
) -> ClipJudgement:
    """Una sola chiamata logica all'LLM (i retry di validazione li gestisce il provider)."""
    prompt = judge_prompt(candidate, max_chars, language, video_context)
    return llm.generate_json(JUDGE_SYSTEM, prompt, ClipJudgement)

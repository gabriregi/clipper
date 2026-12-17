"""Generazione dei testi del post con l'LLM (PLAN §6, WP-15, ADR 0019).

Una chiamata per clip. L'LLM restituisce una `PostDraft` (stringhe libere); `finalize` la
porta nel contratto `ClipMetadata` applicando le regole. Se i testi contengono parole della
blocklist, affermazioni o numeri assenti dalla trascrizione (ADR 0021) si richiede con i
problemi nel prompt, fino a `max_retries`, poi `MetadataRejectedError`: la clip resta
renderizzata ma senza post, così non viene pubblicata con testi sbagliati.
"""

from __future__ import annotations

from clipper.contracts import ClipMetadata, LLMProvider
from clipper.language import is_other_language, language_name
from clipper.metadata.claims import unsupported_claims, unsupported_numbers
from clipper.metadata.config import EXAMPLE_FIELDS, MetadataConfig
from clipper.metadata.posts import PostDraft, blocklist_violations, finalize

SYSTEM = """\
Scrivi i testi per pubblicare una clip verticale del creator su YouTube Shorts, TikTok e \
Instagram Reels. Ricevi la trascrizione della clip e il titolo già scritto sul video.
{creator}
Regole:
- Lingua: {language}.
- youtube_title: max 70 caratteri, concreto e curioso, senza clickbait falso.
- youtube_caption: 1-2 frasi che riassumono il valore della clip.
- tiktok_caption: 1 frase breve e colloquiale, può essere una domanda che invita a commentare.
- instagram_caption: 2-3 frasi; la prima deve agganciare perché è l'unica visibile.
- Chi legge non ha visto il video: youtube_title e la prima frase di ogni caption devono \
far capire di cosa si parla, non solo incuriosire.
- Non ripetere parola per parola il titolo sul video; non inventare fatti che non sono nella \
trascrizione; niente emoji in eccesso (al massimo una per testo).
- Non mettere hashtag nei testi: vanno solo in hashtags_broad (1-2, argomento ampio) e \
hashtags_niche (2-4, specifici del contenuto), senza #fyp, #viral e simili.
- hook_variants: {hooks}
- Usa solo fatti, nomi e numeri detti nella trascrizione. claims: le affermazioni fattuali \
che usi nei testi, una per voce (vengono verificate sulla trascrizione).
{examples}Rispondi solo con l'oggetto JSON richiesto."""

EXAMPLES = """\
Esempi di post del creator che hanno funzionato: imitane tono, lunghezza e stile, non gli \
argomenti.
{items}
"""

EXAMPLE_LABELS = {
    "youtube_title": "Titolo YouTube",
    "tiktok_caption": "Caption TikTok",
    "instagram_caption": "Caption Instagram",
}

USER = """\
{context}Titolo sul video: {title}
Trascrizione della clip:
\"\"\"{text}\"\"\"{language}"""

# Ripetuta in fondo al messaggio: con il prompt in italiano il modello tende a scrivere in
# italiano anche su un video in inglese (ADR 0022).
LANGUAGE_LINE = "\nScrivi tutti i testi (titolo, caption, hook_variants) in {name}."

CONTEXT = "Di cosa parla il video intero (chi legge il post non l'ha visto): {context}\n"

RETRY = """\

La risposta precedente aveva questi problemi:
{problems}
Riscrivi i testi correggendoli."""


class MetadataRejectedError(RuntimeError):
    def __init__(self, problems: list[str]) -> None:
        super().__init__(f"testi del post rifiutati: {'; '.join(problems)}")
        self.problems = problems


def expected_language(config: MetadataConfig, transcript_language: str | None) -> str | None:
    """Codice della lingua dei testi: quella in config, o con `auto` quella del video."""
    return config.language if config.language != "auto" else transcript_language


def system_prompt(config: MetadataConfig, transcript_language: str | None) -> str:
    name = language_name(expected_language(config, transcript_language))
    language = name or "la stessa della trascrizione"
    creator = (
        f"Il creator si descrive così: {config.creator_description}\n"
        if config.creator_description
        else ""
    )
    hooks = (
        f"{config.hook_variants} ganci alternativi al titolo sul video, al massimo "
        f"{config.hook_max_words} parole ciascuno, ognuno con un angolo diverso (domanda, "
        "affermazione forte, curiosità)."
        if config.hook_variants
        else "lista vuota."
    )
    return SYSTEM.format(
        creator=creator, language=language, hooks=hooks, examples=examples_block(config)
    )


def examples_block(config: MetadataConfig) -> str:
    if not config.examples:
        return ""
    items = []
    for i, example in enumerate(config.examples, 1):
        lines = [
            f"  {EXAMPLE_LABELS[f]}: {getattr(example, f)}"
            for f in EXAMPLE_FIELDS
            if getattr(example, f)
        ]
        items.append(f"{i}.\n" + "\n".join(lines))
    return EXAMPLES.format(items="\n".join(items))


def problems_in(
    meta: ClipMetadata, clip_text: str, config: MetadataConfig, language: str | None = None
) -> list[str]:
    """Cosa c'è da correggere, in frasi che vanno così come sono nel prompt di retry."""
    problems = []
    if words := blocklist_violations(meta, config):
        problems.append(f"- parole vietate: {', '.join(words)}")
    labelled = {
        "titolo YouTube": meta.titles.youtube,
        **{f"caption {p.value}": meta.captions.for_platform(p) for p in config.platforms},
        **{f"hook_variants {i}": hook for i, hook in enumerate(meta.hook_variants, 1)},
    }
    wrong = [label for label, text in labelled.items() if is_other_language(text, language)]
    if wrong:
        problems.append(f"- non sono in {language_name(language)}: {', '.join(wrong)}")
    if config.claims.enabled:
        problems += [
            f'- affermazione non presente nella trascrizione: "{claim}" (toglila dai testi '
            "o riformulala con quello che si dice nella clip)"
            for claim in unsupported_claims(meta.claims, clip_text, config.claims)
        ]
        if config.claims.check_numbers:
            texts = [
                meta.titles.youtube,
                *(meta.captions.for_platform(p) for p in config.platforms),
                *meta.hook_variants,
            ]
            if numbers := unsupported_numbers(texts, clip_text):
                problems.append(
                    f"- numeri che nella trascrizione non ci sono: {', '.join(numbers)}"
                )
    return problems


def user_prompt(
    clip_text: str,
    on_screen_title: str,
    max_chars: int,
    language: str | None = None,
    video_context: str = "",
) -> str:
    text = clip_text if len(clip_text) <= max_chars else clip_text[:max_chars].rstrip() + " …"
    name = language_name(language)
    return USER.format(
        context=CONTEXT.format(context=video_context) if video_context else "",
        title=on_screen_title or "(nessuno)",
        text=text,
        language=LANGUAGE_LINE.format(name=name) if name else "",
    )


def generate_metadata(
    llm: LLMProvider,
    clip_text: str,
    on_screen_title: str,
    config: MetadataConfig,
    *,
    transcript_language: str | None = None,
    video_context: str = "",
) -> ClipMetadata:
    """`ClipMetadata` valido e ripulito, o `MetadataRejectedError` dopo `max_retries`.

    `LLMUnavailableError` e `LLMOutputError` del provider passano al chiamante."""
    language = expected_language(config, transcript_language)
    system = system_prompt(config, transcript_language)
    base = user_prompt(
        clip_text, on_screen_title, config.max_transcript_chars, language, video_context
    )
    # Fatti e numeri si verificano sulla clip più il riassunto del video: una caption che
    # spiega la premessa ("I built a desk…") non deve essere scambiata per un'invenzione.
    evidence = f"{clip_text}\n{video_context}" if video_context else clip_text
    user = base
    problems: list[str] = []
    for _ in range(config.max_retries + 1):
        draft = llm.generate_json(system, user, PostDraft)
        meta = finalize(draft, config, on_screen_title)
        problems = problems_in(meta, evidence, config, language)
        if not problems:
            return meta
        user = base + RETRY.format(problems="\n".join(problems))
    raise MetadataRejectedError(problems)

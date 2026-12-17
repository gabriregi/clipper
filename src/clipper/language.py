"""Lingua dei testi generati dall'LLM: nome da mettere nel prompt e controllo a posteriori.

I prompt sono in italiano e il modello, a volte, risponde in italiano anche su un video in
inglese (ADR 0022). La lingua attesa si dice esplicitamente nel prompt e poi si controlla
con un conteggio di parole funzionali: niente modelli di language-ID da scaricare.
"""

from __future__ import annotations

import re
from collections.abc import Mapping

LANGUAGE_NAMES: Mapping[str, str] = {
    "en": "English",
    "it": "Italian",
    "es": "Spanish",
    "fr": "French",
    "de": "German",
    "pt": "Portuguese",
    "nl": "Dutch",
}

# Parole funzionali frequenti; una parola può stare in più lingue e conta per tutte.
_FUNCTION_WORDS: Mapping[str, frozenset[str]] = {
    lang: frozenset(words.split())
    for lang, words in {
        "en": "the and you your is are this that with what how why of to for my was at on "
        "do does can not just it we they be have has i'm don't it's than",
        "it": "il lo la gli le di che non è per una un sono questo questa questi queste cosa "
        "come perché io ho hai ha mi ti con del della nel ma anche più tuo tua mia mio",
        "es": "el los las lo la que es por para una un con del esto esta qué cómo yo tengo "
        "mi pero más muy también",
        "fr": "le les des et est que pour une un avec du ce cette je pas mais plus très qui "
        "sur dans",
        "de": "der die das und ist nicht ich du ein eine mit für auf wie warum auch aber sehr zu",
        "pt": "os as não um uma com para por mas mais muito eu você isso esse essa meu",
        "nl": "de het een en is niet ik je dat dit met voor op maar ook wat waarom",
    }.items()
}
_TOKEN = re.compile(r"[^\W\d_]+(?:'[^\W\d_]+)?", re.UNICODE)


def language_name(code: str | None) -> str | None:
    """Nome della lingua per il prompt: `en` → English; codici sconosciuti restano così."""
    if not code:
        return None
    base = code.lower().split("-")[0]
    return LANGUAGE_NAMES.get(base, code)


def function_word_counts(text: str) -> dict[str, int]:
    tokens = [t.lower() for t in _TOKEN.findall(text)]
    return {lang: sum(t in words for t in tokens) for lang, words in _FUNCTION_WORDS.items()}


def is_other_language(text: str, expected: str | None, *, min_hits: int = 2) -> bool:
    """Vero se `text` è chiaramente in una lingua diversa da `expected`.

    "Chiaramente": la lingua più probabile ha almeno `min_hits` parole funzionali e più del
    doppio di quelle della lingua attesa. Testi brevi o ambigui non vengono mai segnalati.
    """
    if not expected:
        return False
    base = expected.lower().split("-")[0]
    if base not in _FUNCTION_WORDS:
        return False
    counts = function_word_counts(text)
    best = max(counts, key=lambda lang: counts[lang])
    return best != base and counts[best] >= min_hits and counts[base] * 2 < counts[best]

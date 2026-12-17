"""Verifica deterministica dei testi del post sulla trascrizione (PLAN §5 e §6, ADR 0021).

L'LLM elenca in `claims` le affermazioni fattuali che usa. Un claim è "supportato" se
abbastanza delle sue parole di contenuto compaiono nella trascrizione della clip; i numeri
scritti nei testi devono comparire nella trascrizione (in cifre o in lettere). Non è una
verifica semantica: serve a fermare le invenzioni evidenti (cifre, nomi, fatti nuovi),
che sono quelle che fanno danni in un post pubblicato.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass

_WORD = re.compile(r"\w+", re.UNICODE)
_NUMBER = re.compile(r"(?<![\w.,])\d+(?:[.,]\d+)*(?![\w])", re.UNICODE)


def _wordset(text: str) -> frozenset[str]:
    return frozenset(text.split())


# Parole funzionali lunghe almeno 4 lettere (le più corte sono già escluse dalla lunghezza).
STOPWORDS = _wordset(
    """
    anche ancora allora altro altri altra altre avere aveva abbiamo hanno sono sempre
    come cosa cose dove dopo prima perché perche quando quanto quello quella quelli
    questo questa questi queste molto molti molta poco tutto tutti tutta tutte ogni
    nella nelle nello negli della delle dello degli dalla dalle alla alle allo agli
    sulla sulle sullo sugli senza sopra sotto mentre però pero oppure quindi invece
    essere stato stata fare fatto può puoi posso devi deve voglio vuoi
    about after again also been before being could does doing from have having here
    into just more most only other over same should some such than that their them
    then there these they this those through very what when where which while will
    with would your yours
    """
)

# Numeri in lettere che Whisper a volte lascia così (it, en).
NUMBER_WORDS = {
    "zero": "0", "uno": "1", "una": "1", "due": "2", "tre": "3", "quattro": "4",
    "cinque": "5", "sei": "6", "sette": "7", "otto": "8", "nove": "9", "dieci": "10",
    "undici": "11", "dodici": "12", "venti": "20", "trenta": "30", "cento": "100",
    "mille": "1000", "one": "1", "two": "2", "three": "3", "four": "4", "five": "5",
    "six": "6", "seven": "7", "eight": "8", "nine": "9", "ten": "10", "eleven": "11",
    "twelve": "12", "twenty": "20", "thirty": "30", "hundred": "100", "thousand": "1000",
}  # fmt: skip


@dataclass(frozen=True, slots=True)
class ClaimsConfig:
    enabled: bool
    # Frazione delle parole di contenuto del claim che deve comparire nella trascrizione.
    min_support: float
    # Parole più corte non contano (articoli, preposizioni).
    min_word_chars: int
    # Le parole si confrontano sui primi N caratteri: "studiare" e "studio" coincidono.
    stem_chars: int
    check_numbers: bool

    def __post_init__(self) -> None:
        if not 0 <= self.min_support <= 1:
            raise ValueError("claims.min_support deve essere tra 0 e 1")
        if self.min_word_chars < 1 or self.stem_chars < 1:
            raise ValueError("claims.min_word_chars e claims.stem_chars devono essere >= 1")


def fold(text: str) -> str:
    """Minuscole e senza accenti: "Perché" → "perche"."""
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def _stems(text: str, config: ClaimsConfig) -> set[str]:
    # Al più `stem_chars` lettere, e mai l'ultima: "notti" e "notte" → "nott".
    return {
        word[: min(config.stem_chars, len(word) - 1)]
        for word in _WORD.findall(fold(text))
        if len(word) >= config.min_word_chars and word not in STOPWORDS and not word.isdigit()
    }


def support(claim: str, transcript: str, config: ClaimsConfig) -> float:
    """Frazione delle parole di contenuto di `claim` presenti nella trascrizione (1 se nessuna)."""
    words = _stems(claim, config)
    if not words:
        return 1.0
    return len(words & _stems(transcript, config)) / len(words)


def unsupported_claims(claims: Iterable[str], transcript: str, config: ClaimsConfig) -> list[str]:
    return [c for c in claims if support(c, transcript, config) < config.min_support]


def _normalize_number(raw: str) -> str:
    """Separatori delle migliaia via ("1.000" → "1000"), decimali col punto ("2,5" → "2.5").

    Un solo separatore seguito da 1–2 cifre è un decimale; altrimenti sono migliaia.
    """
    parts = re.split(r"[.,]", raw)
    if len(parts) == 2 and len(parts[1]) in (1, 2):
        return f"{parts[0]}.{parts[1]}"
    return "".join(parts)


def numbers_in(text: str) -> set[str]:
    found = {_normalize_number(n) for n in _NUMBER.findall(text)}
    found |= {NUMBER_WORDS[w] for w in _WORD.findall(fold(text)) if w in NUMBER_WORDS}
    return found


def unsupported_numbers(texts: Iterable[str], transcript: str) -> list[str]:
    """Numeri scritti nei testi del post che la trascrizione non contiene."""
    allowed = numbers_in(transcript)
    used: set[str] = set()
    for text in texts:
        used |= {_normalize_number(n) for n in _NUMBER.findall(text)}
    return sorted(used - allowed)

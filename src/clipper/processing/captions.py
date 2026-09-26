"""Generatore di caption ASS karaoke da `config/brand.yaml` (PLAN §4b.7).

I timestamp del file ASS sono relativi all'inizio del candidato (t=0 = `candidate.start_ms`),
perché il render taglia il sorgente su quella finestra prima di bruciare le caption: un file
ASS con i tempi assoluti del video originale sarebbe sfasato sulla clip.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from clipper.contracts import Candidate, Transcript, Word
from clipper.settings import load_yaml_config

_ASS_HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, \
Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, \
Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{font_name},{font_size},{font_color},{highlight_color},{outline_color},\
&H00000000,-1,0,0,0,100,100,0,0,1,{outline_width},0,2,{margin_lr},{margin_lr},{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


@dataclass(frozen=True, slots=True)
class BrandConfig:
    canvas_width: int
    canvas_height: int
    font_name: str
    font_size: int
    font_color: str
    highlight_color: str
    outline_color: str
    outline_width: int
    words_per_line_min: int
    words_per_line_max: int
    safe_bottom_fraction: float
    safe_right_fraction: float

    def __post_init__(self) -> None:
        if self.words_per_line_min < 1 or self.words_per_line_min > self.words_per_line_max:
            raise ValueError("words_per_line: min deve essere tra 1 e max")
        if not (0 <= self.safe_bottom_fraction < 1 and 0 <= self.safe_right_fraction < 1):
            raise ValueError("le frazioni di safe zone devono stare in [0, 1)")

    @property
    def margin_v(self) -> int:
        """Distanza dal bordo inferiore: mai meno del 20% coperto dall'interfaccia (PLAN §4b.7)."""
        return round(self.safe_bottom_fraction * self.canvas_height)

    @property
    def margin_lr(self) -> int:
        """Margine sinistro e destro: tiene il testo fuori dalla colonna delle icone."""
        return round(self.safe_right_fraction * self.canvas_width)

    @classmethod
    def from_config(cls, config_dir: Path | None = None) -> BrandConfig:
        data = load_yaml_config("brand", config_dir)
        return cls(
            canvas_width=int(data["canvas"]["width"]),
            canvas_height=int(data["canvas"]["height"]),
            font_name=str(data["font"]["name"]),
            font_size=int(data["font"]["size"]),
            font_color=str(data["font"]["color"]),
            highlight_color=str(data["font"]["highlight_color"]),
            outline_color=str(data["font"]["outline_color"]),
            outline_width=int(data["font"]["outline_width"]),
            words_per_line_min=int(data["words_per_line"]["min"]),
            words_per_line_max=int(data["words_per_line"]["max"]),
            safe_bottom_fraction=float(data["safe_zones"]["bottom_fraction"]),
            safe_right_fraction=float(data["safe_zones"]["right_fraction"]),
        )


def default_is_keyword(word: str) -> bool:
    """Euristica minima: parole tutte maiuscole o piuttosto lunghe fanno da enfasi."""
    letters = "".join(ch for ch in word if ch.isalpha())
    return (len(letters) >= 2 and letters.isupper()) or len(letters) >= 8


def format_ass_time(seconds: float) -> str:
    if seconds < 0:
        raise ValueError("i timestamp ASS non possono essere negativi")
    total_cs = round(seconds * 100)
    cs = total_cs % 100
    total_s = total_cs // 100
    s = total_s % 60
    total_m = total_s // 60
    m = total_m % 60
    h = total_m // 60
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _escape(text: str) -> str:
    return text.replace("\\", r"\\").replace("{", r"\{").replace("}", r"\}")


def chunk_words(words: Sequence[Word], min_n: int, max_n: int) -> list[list[Word]]:
    """Righe di `max_n` parole; l'ultima, se troppo corta, si unisce alla precedente."""
    chunks = [list(words[i : i + max_n]) for i in range(0, len(words), max_n)]
    if len(chunks) >= 2 and len(chunks[-1]) < min_n:
        chunks[-2].extend(chunks.pop())
    return chunks


def _override_color(ass_color: str) -> str:
    """`&HAABBGGRR` (colore di stile) -> `&HBBGGRR&` (tag inline `\\1c`, senza alfa)."""
    hex_digits = ass_color.removeprefix("&H")
    if len(hex_digits) != 8:
        raise ValueError(f"colore ASS atteso come &HAABBGGRR: {ass_color!r}")
    return f"&H{hex_digits[2:]}&"


def _line_text(
    words: Sequence[Word], is_keyword: Callable[[str], bool], highlight_color: str
) -> str:
    override = _override_color(highlight_color)
    parts = []
    for w in words:
        duration_cs = max(1, round((w.end - w.start) * 100))
        token = _escape(w.word.strip())
        if is_keyword(token):
            token = f"{{\\1c{override}}}{token}{{\\r}}"
        parts.append(f"{{\\k{duration_cs}}}{token}")
    return " ".join(parts)


def generate_ass(
    transcript: Transcript,
    candidate: Candidate,
    brand: BrandConfig,
    is_keyword: Callable[[str], bool] = default_is_keyword,
) -> str:
    """Il file ASS per una singola clip, con i tempi ribasati sull'inizio del candidato."""
    start_s, end_s = candidate.start_ms / 1000, candidate.end_ms / 1000
    # tolleranza di mezzo millisecondo: start_ms/end_ms vengono da un arrotondamento del
    # timestamp originale in secondi (WP-09), un confronto esatto potrebbe escludere la
    # prima o l'ultima parola per un errore di arrotondamento impercettibile.
    eps = 0.0005
    words = [w for w in transcript.words if w.start >= start_s - eps and w.end <= end_s + eps]
    lines = chunk_words(words, brand.words_per_line_min, brand.words_per_line_max)

    header = _ASS_HEADER.format(
        width=brand.canvas_width,
        height=brand.canvas_height,
        font_name=brand.font_name,
        font_size=brand.font_size,
        font_color=brand.font_color,
        highlight_color=brand.highlight_color,
        outline_color=brand.outline_color,
        outline_width=brand.outline_width,
        margin_lr=brand.margin_lr,
        margin_v=brand.margin_v,
    )
    events = []
    for line in lines:
        if not line:
            continue
        rebased = [
            Word(
                word=w.word,
                start=max(0.0, w.start - start_s),
                end=max(0.0, w.end - start_s),
                confidence=w.confidence,
            )
            for w in line
        ]
        text = _line_text(rebased, is_keyword, brand.highlight_color)
        events.append(
            f"Dialogue: 0,{format_ass_time(rebased[0].start)},{format_ass_time(rebased[-1].end)},"
            f"Default,,0,0,0,,{text}"
        )
    return header + "\n".join(events) + ("\n" if events else "")


def write_ass(
    transcript: Transcript,
    candidate: Candidate,
    brand: BrandConfig,
    path: Path,
    is_keyword: Callable[[str], bool] = default_is_keyword,
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(generate_ass(transcript, candidate, brand, is_keyword), encoding="utf-8")
    return path

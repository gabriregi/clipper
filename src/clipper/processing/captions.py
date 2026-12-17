"""Generatore di caption ASS karaoke da `config/brand.yaml` (PLAN §4b.7).

I timestamp del file ASS sono relativi all'inizio del candidato (t=0 = `candidate.start_ms`),
perché il render taglia il sorgente su quella finestra prima di bruciare le caption: un file
ASS con i tempi assoluti del video originale sarebbe sfasato sulla clip.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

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
{shadow_color},{bold},0,0,0,100,100,0,0,1,{outline_width},{shadow},2,{margin_lr},{margin_lr},\
{margin_v},1
{title_style}
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

# Titolo in alto (Alignment 8). `outline`: testo con contorno e ombra (BorderStyle 1);
# `box`: riquadro opaco (BorderStyle 3), che libass colora con OutlineColour usando Outline
# come margine interno (ADR 0017, 0018).
_TITLE_STYLE = (
    "Style: Title,{font_name},{font_size},{color},{color},{outline_color},{shadow_color},"
    "{bold},0,0,0,100,100,0,0,{border_style},{outline},{shadow},8,"
    "{margin_lr},{margin_lr},{margin_top},1\n"
)
# Ombra nera semitrasparente (alfa 0x64 ≈ 60% di opacità).
_SHADOW_COLOR = "&H64000000"
TITLE_STYLES = ("outline", "box")
# Caratteri fuori dal piano base Unicode (emoji): il font delle caption di solito non li ha.
_NON_BMP = re.compile(r"[^\u0000-\uFFFF]")


@dataclass(frozen=True, slots=True)
class TitleConfig:
    enabled: bool
    # None = per tutta la clip.
    duration_s: float | None
    style: str
    font_size: int
    color: str
    outline_color: str
    outline_width: int
    shadow: int
    box_text_color: str
    box_color: str
    box_padding: int
    margin_top_fraction: float
    max_words: int
    max_chars_per_line: int
    fade_in_ms: int
    fade_out_ms: int

    def __post_init__(self) -> None:
        if self.duration_s is not None and self.duration_s <= 0:
            raise ValueError("title.duration_s deve essere > 0 (o null per tutta la clip)")
        if self.style not in TITLE_STYLES:
            raise ValueError(f"title.style deve essere uno di {TITLE_STYLES}")
        if not 0 <= self.margin_top_fraction < 1:
            raise ValueError("title.margin_top_fraction deve stare in [0, 1)")
        if self.max_words < 1 or self.max_chars_per_line < 1:
            raise ValueError("title: max_words e max_chars_per_line devono essere >= 1")

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TitleConfig:
        return cls(
            enabled=bool(data["enabled"]),
            duration_s=float(data["duration_s"]) if data.get("duration_s") is not None else None,
            style=str(data["style"]),
            font_size=int(data["font_size"]),
            color=str(data["color"]),
            outline_color=str(data["outline_color"]),
            outline_width=int(data["outline_width"]),
            shadow=int(data["shadow"]),
            box_text_color=str(data["box_text_color"]),
            box_color=str(data["box_color"]),
            box_padding=int(data["box_padding"]),
            margin_top_fraction=float(data["margin_top_fraction"]),
            max_words=int(data["max_words"]),
            max_chars_per_line=int(data["max_chars_per_line"]),
            fade_in_ms=int(data["fade_in_ms"]),
            fade_out_ms=int(data["fade_out_ms"]),
        )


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
    title: TitleConfig | None = None
    # Cartella di font per libass (ADR 0018); None = solo i font di sistema.
    fonts_dir: Path | None = None
    bold: bool = True
    shadow: int = 0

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
            title=TitleConfig.from_dict(data["title"]) if "title" in data else None,
            fonts_dir=Path(str(data["fonts_dir"])) if data.get("fonts_dir") else None,
            bold=bool(data["font"].get("bold", True)),
            shadow=int(data["font"].get("shadow", 0)),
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


def _ass_bool(value: bool) -> int:
    """In ASS `-1` è vero e `0` falso."""
    return -1 if value else 0


def wrap_title(text: str, max_words: int, max_chars_per_line: int) -> list[str]:
    """Titolo ripulito (niente emoji, virgolette esterne, spazi doppi), tagliato a `max_words`
    parole e diviso in righe di al più `max_chars_per_line` caratteri (una parola più lunga
    sta da sola sulla sua riga). Serve perché il file usa `WrapStyle: 2` (a capo manuali)."""
    clean = _NON_BMP.sub("", text).strip().strip("\"'«»“”").strip()
    words = clean.split()[:max_words]
    lines: list[str] = []
    for word in words:
        if lines and len(lines[-1]) + 1 + len(word) <= max_chars_per_line:
            lines[-1] = f"{lines[-1]} {word}"
        else:
            lines.append(word)
    return lines


def title_event(title: str, config: TitleConfig, clip_duration_s: float) -> str | None:
    """La riga `Dialogue` del titolo, o None se il titolo è vuoto dopo la pulizia."""
    lines = wrap_title(title, config.max_words, config.max_chars_per_line)
    if not lines:
        return None
    end_s = (
        clip_duration_s if config.duration_s is None else min(config.duration_s, clip_duration_s)
    )
    text = "\\N".join(_escape(line) for line in lines)
    fade = f"{{\\fad({config.fade_in_ms},{config.fade_out_ms})}}"
    return f"Dialogue: 1,{format_ass_time(0)},{format_ass_time(end_s)},Title,,0,0,0,,{fade}{text}"


def generate_ass(
    transcript: Transcript,
    candidate: Candidate,
    brand: BrandConfig,
    is_keyword: Callable[[str], bool] = default_is_keyword,
    title: str | None = None,
) -> str:
    """Il file ASS per una singola clip, con i tempi ribasati sull'inizio del candidato.

    Con `title` e `brand.title` abilitato aggiunge il titolo in alto nei primi secondi."""
    start_s, end_s = candidate.start_ms / 1000, candidate.end_ms / 1000
    # tolleranza di mezzo millisecondo: start_ms/end_ms vengono da un arrotondamento del
    # timestamp originale in secondi (WP-09), un confronto esatto potrebbe escludere la
    # prima o l'ultima parola per un errore di arrotondamento impercettibile.
    eps = 0.0005
    words = [w for w in transcript.words if w.start >= start_s - eps and w.end <= end_s + eps]
    lines = chunk_words(words, brand.words_per_line_min, brand.words_per_line_max)

    title_cfg = brand.title if brand.title is not None and brand.title.enabled else None
    title_style = ""
    if title_cfg is not None and title:
        boxed = title_cfg.style == "box"
        title_style = _TITLE_STYLE.format(
            font_name=brand.font_name,
            font_size=title_cfg.font_size,
            color=title_cfg.box_text_color if boxed else title_cfg.color,
            outline_color=title_cfg.box_color if boxed else title_cfg.outline_color,
            shadow_color=_SHADOW_COLOR,
            bold=_ass_bool(brand.bold),
            border_style=3 if boxed else 1,
            outline=title_cfg.box_padding if boxed else title_cfg.outline_width,
            shadow=0 if boxed else title_cfg.shadow,
            margin_lr=brand.margin_lr,
            margin_top=round(title_cfg.margin_top_fraction * brand.canvas_height),
        )
    header = _ASS_HEADER.format(
        title_style=title_style,
        width=brand.canvas_width,
        height=brand.canvas_height,
        font_name=brand.font_name,
        font_size=brand.font_size,
        font_color=brand.font_color,
        highlight_color=brand.highlight_color,
        outline_color=brand.outline_color,
        outline_width=brand.outline_width,
        shadow_color=_SHADOW_COLOR,
        shadow=brand.shadow,
        bold=_ass_bool(brand.bold),
        margin_lr=brand.margin_lr,
        margin_v=brand.margin_v,
    )
    events = []
    if title_style and title_cfg is not None and title:
        event = title_event(title, title_cfg, (candidate.end_ms - candidate.start_ms) / 1000)
        if event is not None:
            events.append(event)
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
    title: str | None = None,
) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = generate_ass(transcript, candidate, brand, is_keyword, title=title)
    path.write_text(text, encoding="utf-8")
    return path

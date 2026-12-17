"""Regole deterministiche sui testi e composizione del post per piattaforma (ADR 0019).

L'LLM propone; qui si impone: hashtag ripuliti e deduplicati, blocklist, `#Shorts` solo dove
è richiesto, lunghezze massime, disclosure obbligatorie. Tutto ciò che è una regola sta nel
codice (e nella config), non nella speranza che il modello la rispetti.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from clipper.contracts import ClipMetadata, Hashtags, Platform, PlatformTexts
from clipper.metadata.config import MetadataConfig

_HASHTAG_BODY = re.compile(r"[^\w]", re.UNICODE)
_INLINE_HASHTAG = re.compile(r"(?<!\w)#\w+", re.UNICODE)
_SPACES = re.compile(r"[ \t]+")
ELLIPSIS = "…"


class PostDraft(BaseModel):
    """Output grezzo dell'LLM: stringhe libere, ripulite poi da `finalize`."""

    model_config = ConfigDict(extra="forbid")

    youtube_title: str
    youtube_caption: str
    tiktok_caption: str
    instagram_caption: str
    hashtags_broad: list[str]
    hashtags_niche: list[str]
    claims: list[str]
    hook_variants: list[str]


@dataclass(frozen=True, slots=True)
class PlatformPost:
    title: str | None
    text: str
    hashtags: tuple[str, ...]


def normalize_hashtag(tag: str) -> str | None:
    """`# Dieta Mediterranea!` → `#DietaMediterranea`; None se non resta nulla."""
    body = _HASHTAG_BODY.sub("", tag.strip().lstrip("#"))
    return f"#{body}" if body else None


def clean_hashtags(
    tags: Iterable[str], blocklist: frozenset[str], limit: int, seen: set[str]
) -> list[str]:
    """Hashtag validi, non vietati, non già visti (senza distinzione di maiuscole), al più `limit`.

    `#Shorts` non passa mai da qui: lo aggiunge solo la piattaforma che lo richiede.
    """
    out: list[str] = []
    for raw in tags:
        tag = normalize_hashtag(raw)
        if tag is None or len(out) >= limit:
            continue
        key = tag.lower()
        if key in seen or key in blocklist or key == "#shorts":
            continue
        seen.add(key)
        out.append(tag)
    return out


def strip_hashtags(text: str) -> str:
    """Toglie gli hashtag scritti dentro il testo: si aggiungono in fondo, una volta sola."""
    lines = [_SPACES.sub(" ", _INLINE_HASHTAG.sub("", line)).strip() for line in text.split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def truncate(text: str, max_chars: int) -> str:
    """Taglia a `max_chars` su un confine di parola, con i puntini; mai oltre il limite."""
    if len(text) <= max_chars:
        return text
    if max_chars <= len(ELLIPSIS):
        return ""
    cut = text[: max_chars - len(ELLIPSIS)]
    if " " in cut:
        cut = cut[: cut.rfind(" ")]
    return cut.rstrip(" ,;:.-") + ELLIPSIS


def clean_hook_variants(
    variants: Iterable[str], hook_text: str, count: int, max_words: int
) -> tuple[str, ...]:
    """Ganci alternativi: senza hashtag, al più `max_words` parole, diversi tra loro e dal
    titolo sul video (senza distinzione di maiuscole e punteggiatura finale)."""
    seen = {hook_text.strip().rstrip(".!?").lower()}
    out: list[str] = []
    for raw in variants:
        words = strip_hashtags(raw).split()
        hook = " ".join(words[:max_words]).strip()
        key = hook.rstrip(".!?").lower()
        if hook and key not in seen and len(out) < count:
            seen.add(key)
            out.append(hook)
    return tuple(out)


def finalize(draft: PostDraft, config: MetadataConfig, on_screen_title: str) -> ClipMetadata:
    """La bozza dell'LLM ripulita e trasformata nel contratto `ClipMetadata`."""
    # Senza titolo sul video (o scartato perché in un'altra lingua) si ripiega sul titolo
    # YouTube, poi sul primo gancio: mai un testo fisso, che sarebbe in una lingua sola.
    fallback = (
        on_screen_title.strip()
        or strip_hashtags(draft.youtube_title)
        or next((h for h in (strip_hashtags(v) for v in draft.hook_variants) if h), "")
        or "…"
    )
    seen: set[str] = set()
    niche = clean_hashtags(draft.hashtags_niche, config.blocklist, config.niche_max, seen)
    broad = clean_hashtags(draft.hashtags_broad, config.blocklist, config.broad_max, seen)

    def text_or(value: str) -> str:
        return strip_hashtags(value) or fallback

    title = text_or(draft.youtube_title)
    return ClipMetadata(
        hook_text=fallback,
        titles=PlatformTexts(youtube=title, tiktok=fallback, instagram=fallback),
        captions=PlatformTexts(
            youtube=text_or(draft.youtube_caption),
            tiktok=text_or(draft.tiktok_caption),
            instagram=text_or(draft.instagram_caption),
        ),
        hashtags=Hashtags(broad=tuple(broad), niche=tuple(niche)),
        claims=tuple(c.strip() for c in draft.claims if c.strip()),
        required_disclosures=config.required_disclosures,
        hook_variants=clean_hook_variants(
            draft.hook_variants, fallback, config.hook_variants, config.hook_max_words
        ),
    )


def blocklist_violations(meta: ClipMetadata, config: MetadataConfig) -> list[str]:
    """Parole vietate (non hashtag: quelli si tolgono da soli) presenti in titoli o caption."""
    words = [w for w in config.blocklist if not w.startswith("#")]
    texts = [
        meta.titles.youtube,
        meta.captions.youtube,
        meta.captions.tiktok,
        meta.captions.instagram,
    ]
    found = []
    for word in words:
        pattern = re.compile(rf"(?<!\w){re.escape(word)}(?!\w)", re.IGNORECASE)
        if any(pattern.search(t) for t in texts):
            found.append(word)
    return sorted(found)


def compose(meta: ClipMetadata, config: MetadataConfig) -> dict[Platform, PlatformPost]:
    """Il post finale per ogni piattaforma: titolo (se previsto) e testo con hashtag in fondo."""
    posts: dict[Platform, PlatformPost] = {}
    for platform, rules in config.platforms.items():
        seen: set[str] = set()
        required = [t for t in (normalize_hashtag(h) for h in rules.required_hashtags) if t]
        tags: list[str] = []
        for tag in [*required, *meta.hashtags.niche, *meta.hashtags.broad]:
            if tag.lower() not in seen and len(tags) < rules.max_hashtags:
                seen.add(tag.lower())
                tags.append(tag)

        cta = config.call_to_action if platform is not Platform.YOUTUBE else ""
        tail = [part for part in (cta, " ".join(tags), " ".join(meta.required_disclosures)) if part]
        tail_len = sum(len(p) for p in tail) + 2 * len(tail)  # "\n\n" prima di ogni parte
        body = truncate(meta.captions.for_platform(platform), rules.caption_max_chars - tail_len)
        text = "\n\n".join(part for part in (body, *tail) if part)

        title = None
        if rules.title_max_chars is not None:
            title = truncate(meta.titles.for_platform(platform), rules.title_max_chars)
        posts[platform] = PlatformPost(title=title, text=text, hashtags=tuple(tags))
    return posts


def post_files(out_dir: Path, clip_stem: str) -> tuple[Path, Path]:
    return out_dir / f"{clip_stem}.post.json", out_dir / f"{clip_stem}.post.txt"


def write_post_files(
    out_dir: Path,
    clip: Path,
    meta: ClipMetadata,
    posts: Mapping[Platform, PlatformPost],
) -> Path:
    """`<clip>.post.json` (per la pubblicazione automatica) e `<clip>.post.txt` (da leggere)."""
    json_path, txt_path = post_files(out_dir, clip.stem)
    payload = {
        "clip": clip.name,
        "metadata": meta.model_dump(mode="json"),
        "posts": {p.value: asdict(post) for p, post in posts.items()},
    }
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    txt_path.write_text(_readable(clip.name, meta, posts), encoding="utf-8")
    return json_path


def _readable(clip_name: str, meta: ClipMetadata, posts: Mapping[Platform, PlatformPost]) -> str:
    sections: list[str] = [clip_name, ""]
    for platform, post in posts.items():
        sections.append(f"===== {platform.value.upper()} =====")
        if post.title is not None:
            sections.append(f"Titolo: {post.title}")
        sections.extend([post.text, ""])
    if meta.hook_variants:
        sections.append("===== GANCI ALTERNATIVI (A/B) =====")
        sections.extend([f"- {hook}" for hook in meta.hook_variants] + [""])
    return "\n".join(sections)

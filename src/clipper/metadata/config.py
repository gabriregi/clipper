"""Configurazione dei testi dei post da `config/metadata.yaml` (WP-15, ADR 0019)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any

from clipper.contracts import Platform
from clipper.metadata.claims import ClaimsConfig
from clipper.settings import load_yaml_config

EXAMPLE_FIELDS = ("youtube_title", "tiktok_caption", "instagram_caption")


@dataclass(frozen=True, slots=True)
class PlatformRules:
    caption_max_chars: int
    max_hashtags: int
    required_hashtags: tuple[str, ...]
    title_max_chars: int | None = None

    def __post_init__(self) -> None:
        if self.caption_max_chars <= 0 or self.max_hashtags < 0:
            raise ValueError("caption_max_chars deve essere > 0 e max_hashtags >= 0")
        if self.title_max_chars is not None and self.title_max_chars <= 0:
            raise ValueError("title_max_chars deve essere > 0")
        if len(self.required_hashtags) > self.max_hashtags:
            raise ValueError("required_hashtags supera max_hashtags")


@dataclass(frozen=True, slots=True)
class PostExample:
    """Un post del creator che ha funzionato: few-shot per tono e stile (PLAN §6)."""

    youtube_title: str = ""
    tiktok_caption: str = ""
    instagram_caption: str = ""

    def __post_init__(self) -> None:
        if not any(getattr(self, f).strip() for f in EXAMPLE_FIELDS):
            raise ValueError(f"metadata.examples: ogni esempio ha almeno uno tra {EXAMPLE_FIELDS}")


@dataclass(frozen=True, slots=True)
class MetadataConfig:
    enabled: bool
    creator_description: str
    language: str
    call_to_action: str
    required_disclosures: tuple[str, ...]
    blocklist: frozenset[str]
    broad_max: int
    niche_max: int
    platforms: MappingProxyType[Platform, PlatformRules]
    max_retries: int
    max_transcript_chars: int
    examples: tuple[PostExample, ...]
    max_examples: int
    hook_variants: int
    hook_max_words: int
    claims: ClaimsConfig

    def __post_init__(self) -> None:
        missing = set(Platform) - set(self.platforms)
        if missing:
            raise ValueError(f"metadata.platforms: mancano {sorted(p.value for p in missing)}")
        if self.broad_max < 0 or self.niche_max < 0 or self.max_retries < 0:
            raise ValueError("broad_max, niche_max e max_retries devono essere >= 0")
        if self.max_transcript_chars <= 0:
            raise ValueError("max_transcript_chars deve essere > 0")
        if len(self.examples) > self.max_examples:
            raise ValueError(
                f"metadata.examples: {len(self.examples)} esempi, massimo {self.max_examples}"
            )
        if self.hook_variants < 0 or self.hook_max_words <= 0:
            raise ValueError("hook_variants.count >= 0 e hook_variants.max_words > 0")

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MetadataConfig:
        creator = data["creator"]
        platforms = {
            Platform(name): PlatformRules(
                caption_max_chars=int(rules["caption_max_chars"]),
                max_hashtags=int(rules["max_hashtags"]),
                required_hashtags=tuple(str(h) for h in rules.get("required_hashtags") or ()),
                title_max_chars=(
                    int(rules["title_max_chars"]) if "title_max_chars" in rules else None
                ),
            )
            for name, rules in data["platforms"].items()
        }
        return cls(
            enabled=bool(data["enabled"]),
            creator_description=str(creator.get("description") or "").strip(),
            language=str(creator.get("language") or "auto").strip(),
            call_to_action=str(creator.get("call_to_action") or "").strip(),
            required_disclosures=tuple(str(d) for d in data.get("required_disclosures") or ()),
            blocklist=frozenset(str(b).lower() for b in data.get("blocklist") or ()),
            broad_max=int(data["hashtags"]["broad_max"]),
            niche_max=int(data["hashtags"]["niche_max"]),
            platforms=MappingProxyType(platforms),
            max_retries=int(data["max_retries"]),
            max_transcript_chars=int(data["max_transcript_chars"]),
            examples=tuple(
                PostExample(**{f: str(e.get(f) or "").strip() for f in EXAMPLE_FIELDS})
                for e in data.get("examples") or ()
            ),
            max_examples=int(data["max_examples"]),
            hook_variants=int(data["hook_variants"]["count"]),
            hook_max_words=int(data["hook_variants"]["max_words"]),
            claims=ClaimsConfig(
                enabled=bool(data["claims"]["enabled"]),
                min_support=float(data["claims"]["min_support"]),
                min_word_chars=int(data["claims"]["min_word_chars"]),
                stem_chars=int(data["claims"]["stem_chars"]),
                check_numbers=bool(data["claims"]["check_numbers"]),
            ),
        )

    @classmethod
    def from_config(cls, config_dir: Path | None = None) -> MetadataConfig:
        return cls.from_dict(load_yaml_config("metadata", config_dir))

"""Titoli, caption e hashtag per piattaforma (PLAN §6, WP-15, ADR 0019)."""

from clipper.metadata.claims import ClaimsConfig
from clipper.metadata.config import MetadataConfig, PlatformRules, PostExample
from clipper.metadata.generate import MetadataRejectedError, generate_metadata
from clipper.metadata.posts import (
    PlatformPost,
    PostDraft,
    compose,
    finalize,
    normalize_hashtag,
    write_post_files,
)

__all__ = [
    "ClaimsConfig",
    "MetadataConfig",
    "MetadataRejectedError",
    "PlatformPost",
    "PlatformRules",
    "PostDraft",
    "PostExample",
    "compose",
    "finalize",
    "generate_metadata",
    "normalize_hashtag",
    "write_post_files",
]

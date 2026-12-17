"""Clip finte come le scrive `clipper batch`: mp4 + post.json veri di WP-15 (senza LLM)."""

from __future__ import annotations

import os
from datetime import UTC, datetime
from pathlib import Path

from clipper.metadata import MetadataConfig, PostDraft, compose, finalize, write_post_files
from clipper.publishing import PublishingConfig

ROOT = Path(__file__).resolve().parents[3]
METADATA = MetadataConfig.from_config(ROOT / "config")
CONFIG = PublishingConfig.from_config(ROOT / "config")
# Lunedì 5 ottobre 2026, 06:00 UTC = 08:00 ad Amsterdam (inizio della fascia).
MONDAY_8 = datetime(2026, 10, 5, 6, 0, tzinfo=UTC)


def draft(n: int) -> PostDraft:
    return PostDraft(
        youtube_title=f"I built a desk, part {n}",
        youtube_caption="A desk that charges your phone anywhere.",
        tiktok_caption="Would you use this desk?",
        instagram_caption="This desk charges your phone anywhere you put it.",
        hashtags_broad=["#tech"],
        hashtags_niche=["#desksetup"],
        claims=[],
        hook_variants=[],
    )


def make_video(root: Path, name: str, clips: int, mtime: float | None = None) -> Path:
    video = root / name
    video.mkdir(parents=True)
    for i in range(clips):
        mp4 = video / f"clip_{i:02d}.mp4"
        mp4.write_bytes(b"\x00" * (1000 + i))
        meta = finalize(draft(i), METADATA, f"Title {i}")
        write_post_files(video, mp4, meta, compose(meta, METADATA))
    if mtime is not None:
        os.utime(video, (mtime, mtime))
    return video

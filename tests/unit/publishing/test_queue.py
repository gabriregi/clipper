"""Coda di pubblicazione e slot (WP-16, ADR 0024)."""

from __future__ import annotations

import dataclasses
import itertools
from datetime import timedelta
from pathlib import Path
from types import MappingProxyType

import pytest

from clipper.contracts import Platform, PublishMode, PublishRequest
from clipper.publishing import (
    PlatformSchedule,
    PublishingConfig,
    PublishQueue,
    discover_clips,
    plan,
)
from clipper.publishing.queue import (
    QUEUE_NAME,
    ItemStatus,
    daily_slots,
    interleave,
    next_free_slot,
    publish_key,
)
from tests.unit.publishing.helpers import CONFIG, MONDAY_8, make_video


def only(platform: Platform, per_day: int) -> PublishingConfig:
    platforms = {
        p: PlatformSchedule(enabled=(p is platform), posts_per_day=per_day, account="main")
        for p in Platform
    }
    return dataclasses.replace(CONFIG, platforms=MappingProxyType(platforms))


def test_config_from_repo() -> None:
    assert CONFIG.enabled_platforms() == [Platform.INSTAGRAM]  # gli altri publisher non ci sono
    assert CONFIG.platforms[Platform.INSTAGRAM].posts_per_day == 10
    assert str(CONFIG.timezone) == "Europe/Amsterdam"


def test_daily_slots_spread_over_the_window() -> None:
    slots = daily_slots(MONDAY_8.date(), 10, CONFIG)
    assert [s.strftime("%H:%M") for s in slots[:3]] == ["08:00", "09:30", "11:00"]
    assert slots[-1].strftime("%H:%M") == "21:30"
    assert len(slots) == 10


def test_key_matches_publish_request() -> None:
    req = PublishRequest(
        clip_id="clip_00",
        source_video_id="TEST1__abcd1234",
        platform=Platform.INSTAGRAM,
        account_id="main",
        publish_mode=PublishMode.API,
        video_key="x.mp4",
        title="t",
    )
    assert publish_key("TEST1__abcd1234", "clip_00", Platform.INSTAGRAM, "main") == (
        req.idempotency_key
    )


def test_discover_and_interleave(tmp_path: Path) -> None:
    make_video(tmp_path, "old__1", 3, mtime=1_000)
    make_video(tmp_path, "new__2", 2, mtime=2_000)
    (tmp_path / "new__2" / "clip_01.mp4").unlink()  # senza video non si pubblica
    (tmp_path / "empty").mkdir()
    clips = discover_clips(tmp_path)
    assert [c.clip for c in clips] == [
        "old__1/clip_00.mp4",
        "old__1/clip_01.mp4",
        "old__1/clip_02.mp4",
        "new__2/clip_00.mp4",
    ]
    order = [c.clip for c in interleave(clips)]
    assert order == [
        "old__1/clip_00.mp4",
        "new__2/clip_00.mp4",
        "old__1/clip_01.mp4",
        "old__1/clip_02.mp4",
    ]


def test_plan_fills_slots_once_and_alternates_videos(tmp_path: Path) -> None:
    make_video(tmp_path, "a", 3, mtime=1_000)
    make_video(tmp_path, "b", 3, mtime=2_000)
    config = only(Platform.INSTAGRAM, 2)
    queue = PublishQueue(tmp_path / QUEUE_NAME)

    added = plan(queue, discover_clips(tmp_path), config, MONDAY_8)

    assert [i.clip for i in added] == [
        "a/clip_00.mp4", "b/clip_00.mp4", "a/clip_01.mp4",
        "b/clip_01.mp4", "a/clip_02.mp4", "b/clip_02.mp4",
    ]  # fmt: skip
    times = [i.scheduled_at.astimezone(CONFIG.timezone) for i in added]
    assert [t.strftime("%a %H:%M") for t in times] == [
        "Mon 15:30", "Tue 08:00", "Tue 15:30", "Wed 08:00", "Wed 15:30", "Thu 08:00",
    ]  # fmt: skip
    assert all(i.status is ItemStatus.QUEUED for i in added)
    assert plan(queue, discover_clips(tmp_path), config, MONDAY_8) == []


def test_never_two_posts_closer_than_the_slot_spacing(tmp_path: Path) -> None:
    for n in range(4):
        make_video(tmp_path, f"v{n}", 5, mtime=1_000 + n)
    queue = PublishQueue(tmp_path / QUEUE_NAME)
    plan(queue, discover_clips(tmp_path), CONFIG, MONDAY_8)
    times = sorted(i.scheduled_at for i in queue.for_platform(Platform.INSTAGRAM))
    assert len(times) == 20
    gaps = [b - a for a, b in itertools.pairwise(times)]
    assert min(gaps) >= timedelta(minutes=90)
    per_day = {t.astimezone(CONFIG.timezone).date() for t in times}
    assert len(per_day) == 3  # 10 + 10 al giorno: lunedì (dalle 09:30), martedì, mercoledì


def test_new_clips_go_after_the_existing_queue(tmp_path: Path) -> None:
    make_video(tmp_path, "a", 2, mtime=1_000)
    config = only(Platform.INSTAGRAM, 2)
    queue = PublishQueue(tmp_path / QUEUE_NAME)
    first = plan(queue, discover_clips(tmp_path), config, MONDAY_8)
    make_video(tmp_path, "b", 1, mtime=2_000)
    [late] = plan(queue, discover_clips(tmp_path), config, MONDAY_8)
    assert late.clip == "b/clip_00.mp4"
    assert late.scheduled_at > max(i.scheduled_at for i in first)


def test_queue_roundtrip_and_find(tmp_path: Path) -> None:
    make_video(tmp_path, "a", 2)
    queue = PublishQueue(tmp_path / QUEUE_NAME)
    plan(queue, discover_clips(tmp_path), CONFIG, MONDAY_8)
    queue.save()
    loaded = PublishQueue.load(tmp_path / QUEUE_NAME)
    assert loaded.items == queue.items
    item = next(iter(loaded.items.values()))
    assert loaded.find(item.short_id) == item
    assert loaded.find("zzzz") is None


def test_next_free_slot_skips_taken(tmp_path: Path) -> None:
    make_video(tmp_path, "a", 1)
    config = only(Platform.INSTAGRAM, 2)
    queue = PublishQueue(tmp_path / QUEUE_NAME)
    [item] = plan(queue, discover_clips(tmp_path), config, MONDAY_8)
    slot = next_free_slot(queue, Platform.INSTAGRAM, config, MONDAY_8)
    assert slot > item.scheduled_at


def test_window_must_be_valid() -> None:
    with pytest.raises(ValueError, match="window"):
        dataclasses.replace(CONFIG, window_start=CONFIG.window_end)


def test_single_process_output_is_one_video(tmp_path: Path) -> None:
    video = make_video(tmp_path, "test_mio6", 2)
    clips = discover_clips(video)
    assert [(c.video, c.clip) for c in clips] == [
        ("test_mio6", "clip_00.mp4"),
        ("test_mio6", "clip_01.mp4"),
    ]

"""Un giro di pubblicazione: sicurezza (kill switch, DRY_RUN), ritardi, errori (ADR 0024)."""

from __future__ import annotations

import dataclasses
from datetime import datetime, timedelta
from pathlib import Path

from clipper.contracts import Platform, PublishRequest, PublishResult, PublishStatus
from clipper.publishing import (
    ItemStatus,
    PublishQueue,
    PublishReport,
    build_request,
    run_publishing,
)
from clipper.publishing.queue import QUEUE_NAME
from tests.unit.publishing.helpers import CONFIG, MONDAY_8, make_video


class FakePublisher:
    platform = Platform.INSTAGRAM

    def __init__(self, status: PublishStatus = PublishStatus.PUBLISHED) -> None:
        self.status = status
        self.requests: list[PublishRequest] = []

    def publish(self, req: PublishRequest) -> PublishResult:
        self.requests.append(req)
        status = PublishStatus.DRY_RUN if req.dry_run else self.status
        return PublishResult(
            clip_id=req.clip_id,
            platform=req.platform,
            account_id=req.account_id,
            idempotency_key=req.idempotency_key,
            status=status,
            platform_post_id="9001" if status is PublishStatus.PUBLISHED else None,
            permalink="https://www.instagram.com/reel/X/"
            if status is PublishStatus.PUBLISHED
            else None,
            error="HTTP 500: boom" if status is PublishStatus.FAILED else None,
        )


def run(
    root: Path, pub: FakePublisher, now: datetime, *, dry_run: bool = False, kill: bool = False
) -> PublishReport:
    return run_publishing(
        root, CONFIG, {Platform.INSTAGRAM: pub}, dry_run=dry_run, kill_switch_active=kill, now=now
    )


def queue(root: Path) -> PublishQueue:
    return PublishQueue.load(root / QUEUE_NAME)


def first_slot(root: Path) -> datetime:
    return min(i.scheduled_at for i in queue(root).items.values())


def test_kill_switch_only_plans(tmp_path: Path) -> None:
    make_video(tmp_path, "a", 2)
    pub = FakePublisher()
    report = run(tmp_path, pub, MONDAY_8, kill=True)
    assert report.kill_switch
    assert report.planned == 2
    assert pub.requests == []
    assert all(i.status is ItemStatus.QUEUED for i in queue(tmp_path).items.values())


def test_nothing_before_its_time(tmp_path: Path) -> None:
    make_video(tmp_path, "a", 2)
    pub = FakePublisher()
    run(tmp_path, pub, MONDAY_8)
    assert pub.requests == []  # il primo slot è alle 09:30


def test_publishes_one_due_post_with_the_right_texts(tmp_path: Path) -> None:
    make_video(tmp_path, "a", 2)
    run(tmp_path, FakePublisher(), MONDAY_8)
    due = first_slot(tmp_path) + timedelta(minutes=5)
    pub = FakePublisher()

    report = run(tmp_path, pub, due)

    [req] = pub.requests
    assert req.clip_id == "clip_00"
    assert req.caption.startswith("This desk charges your phone anywhere")
    assert "#desksetup" in req.caption
    assert Path(req.video_key).is_file()
    assert not req.dry_run
    [item] = report.published
    assert item.permalink == "https://www.instagram.com/reel/X/"
    stored = queue(tmp_path).items[item.key]
    assert stored.status is ItemStatus.PUBLISHED
    assert stored.post_id == "9001"

    # Mai due volte: il giro dopo non ripubblica la stessa clip.
    again = FakePublisher()
    run(tmp_path, again, due + timedelta(minutes=15))
    assert again.requests == []


def test_dry_run_simulates_once_and_keeps_the_post_queued(tmp_path: Path) -> None:
    make_video(tmp_path, "a", 1)
    run(tmp_path, FakePublisher(), MONDAY_8, dry_run=True)
    due = first_slot(tmp_path) + timedelta(minutes=5)
    pub = FakePublisher()
    report = run(tmp_path, pub, due, dry_run=True)
    assert [r.dry_run for r in pub.requests] == [True]
    assert len(report.simulated) == 1
    [item] = queue(tmp_path).items.values()
    assert item.status is ItemStatus.QUEUED
    assert item.dry_run_at == due
    run(tmp_path, pub, due + timedelta(minutes=15), dry_run=True)
    assert len(pub.requests) == 1  # niente simulazioni ripetute


def test_late_posts_move_to_the_next_slot_instead_of_piling_up(tmp_path: Path) -> None:
    make_video(tmp_path, "a", 3)
    run(tmp_path, FakePublisher(), MONDAY_8)
    much_later = first_slot(tmp_path) + timedelta(hours=5)  # PC spento per ore
    pub = FakePublisher()
    report = run(tmp_path, pub, much_later)
    assert len(pub.requests) <= 1  # al più un post per piattaforma per giro
    assert report.rescheduled
    for item in report.rescheduled:
        assert item.scheduled_at > much_later


def test_failure_is_retried_then_given_up(tmp_path: Path) -> None:
    make_video(tmp_path, "a", 1)
    config = dataclasses.replace(CONFIG, max_attempts=2)
    run_publishing(tmp_path, config, {}, dry_run=False, kill_switch_active=False, now=MONDAY_8)
    now = first_slot(tmp_path) + timedelta(minutes=1)
    pub = FakePublisher(PublishStatus.FAILED)

    run_publishing(
        tmp_path,
        config,
        {Platform.INSTAGRAM: pub},
        dry_run=False,
        kill_switch_active=False,
        now=now,
    )
    [item] = queue(tmp_path).items.values()
    assert (item.status, item.attempts) == (ItemStatus.QUEUED, 1)
    assert item.scheduled_at == now + timedelta(minutes=CONFIG.retry_delay_minutes)

    retry = item.scheduled_at + timedelta(minutes=1)
    report = run_publishing(
        tmp_path,
        config,
        {Platform.INSTAGRAM: pub},
        dry_run=False,
        kill_switch_active=False,
        now=retry,
    )
    [item] = queue(tmp_path).items.values()
    assert (item.status, item.attempts) == (ItemStatus.FAILED, 2)
    assert item.error == "HTTP 500: boom"
    assert not report.ok


def test_crash_during_publish_is_never_retried_automatically(tmp_path: Path) -> None:
    make_video(tmp_path, "a", 1)
    run(tmp_path, FakePublisher(), MONDAY_8)
    q = queue(tmp_path)
    [item] = q.items.values()
    q.update(item.key, status=ItemStatus.PUBLISHING)  # il run precedente è morto qui

    pub = FakePublisher()
    report = run(tmp_path, pub, item.scheduled_at + timedelta(minutes=5))

    assert pub.requests == []
    assert [i.key for i in report.to_verify] == [item.key]
    assert queue(tmp_path).items[item.key].status is ItemStatus.VERIFY


def test_build_request_uses_platform_texts(tmp_path: Path) -> None:
    make_video(tmp_path, "a", 1)
    run(tmp_path, FakePublisher(), MONDAY_8)
    [item] = queue(tmp_path).items.values()
    req = build_request(tmp_path, item, dry_run=True)
    assert req.title == "Title 0"  # Instagram non ha un campo titolo: il titolo sul video
    assert req.idempotency_key == item.key
    assert req.dry_run

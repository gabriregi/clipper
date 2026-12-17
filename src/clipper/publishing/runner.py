"""Un giro di pubblicazione: coda aggiornata, al più un post per piattaforma (ADR 0024).

Pensato per un'attività pianificata ogni 15 minuti. Regole di sicurezza:
- kill switch attivo (default) → nessun post, la coda si aggiorna soltanto;
- `DRY_RUN=true` (default) → il publisher simula, la voce resta in coda;
- una voce viene segnata `publishing` e salvata *prima* della chiamata: se il run muore a
  metà, al giro dopo diventa `verify` e non viene ripubblicata da sola (meglio un post in
  meno che un doppione pubblico);
- al più un post per piattaforma per giro, e un post in ritardo di più di
  `max_delay_minutes` (PC spento) va al prossimo slot libero invece di uscire subito.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

import structlog

from clipper.contracts import (
    Platform,
    Publisher,
    PublishMode,
    PublishRequest,
    PublishResult,
    PublishStatus,
)
from clipper.publishing.config import PublishingConfig
from clipper.publishing.queue import (
    QUEUE_NAME,
    ItemStatus,
    PublishQueue,
    QueueItem,
    discover_clips,
    next_free_slot,
    plan,
)

ERROR_MAX_CHARS = 500
INTERRUPTED = "run interrotto durante la pubblicazione: controlla sul social se il post c'è"

log = structlog.get_logger(__name__)


@dataclass(slots=True)
class PublishReport:
    planned: int = 0
    kill_switch: bool = False
    published: list[QueueItem] = field(default_factory=list)
    simulated: list[QueueItem] = field(default_factory=list)
    failed: list[QueueItem] = field(default_factory=list)
    rescheduled: list[QueueItem] = field(default_factory=list)
    to_verify: list[QueueItem] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.failed and not self.to_verify


def build_request(root: Path, item: QueueItem, *, dry_run: bool) -> PublishRequest:
    """La richiesta di pubblicazione dai testi in `clip_XX.post.json` (WP-15)."""
    clip = root / item.clip
    post_file = clip.with_name(clip.stem + ".post.json")
    data = json.loads(post_file.read_text(encoding="utf-8"))
    post = data["posts"][item.platform.value]
    meta = data["metadata"]
    title = (post.get("title") or meta["titles"][item.platform.value] or meta["hook_text"]).strip()
    return PublishRequest(
        clip_id=clip.stem,
        source_video_id=item.video,
        platform=item.platform,
        account_id=item.account,
        publish_mode=PublishMode.API,
        video_key=str(clip.resolve()),
        title=title,
        caption=post["text"],
        disclosures=tuple(meta.get("required_disclosures") or ()),
        scheduled_at=item.scheduled_at,
        dry_run=dry_run,
    )


def run_publishing(
    root: Path,
    config: PublishingConfig,
    publishers: Mapping[Platform, Publisher],
    *,
    dry_run: bool,
    kill_switch_active: bool,
    now: datetime,
) -> PublishReport:
    report = PublishReport(kill_switch=kill_switch_active)
    queue = PublishQueue.load(root / QUEUE_NAME)

    stuck = [i.key for i in queue.items.values() if i.status is ItemStatus.PUBLISHING]
    for key in stuck:
        report.to_verify.append(queue.update(key, status=ItemStatus.VERIFY, error=INTERRUPTED))

    report.planned = len(plan(queue, discover_clips(root), config, now))
    queue.save()
    if kill_switch_active:
        log.info("publish_kill_switch_active", stage="publish", planned=report.planned)
        return report

    for platform in config.enabled_platforms():
        publisher = publishers.get(platform)
        if publisher is None:
            continue
        due = _next_due(queue, platform, config, now, report, dry_run=dry_run)
        if due is not None:
            _publish_one(root, queue, due, publisher, config, now, report, dry_run=dry_run)
    return report


def _next_due(
    queue: PublishQueue,
    platform: Platform,
    config: PublishingConfig,
    now: datetime,
    report: PublishReport,
    *,
    dry_run: bool,
) -> QueueItem | None:
    """La prima voce arrivata all'ora giusta; quelle troppo in ritardo vanno più avanti."""
    max_delay = timedelta(minutes=config.max_delay_minutes)
    for item in queue.for_platform(platform):
        if item.status is not ItemStatus.QUEUED or item.scheduled_at > now:
            continue
        if dry_run and item.dry_run_at is not None:
            continue  # già simulata: niente log ripetuti a ogni giro
        if now - item.scheduled_at > max_delay:
            slot = next_free_slot(queue, platform, config, now)
            report.rescheduled.append(queue.update(item.key, scheduled_at=slot))
            log.info("publish_rescheduled", stage="publish", key=item.key, slot=slot.isoformat())
            continue
        return item
    return None


def _publish_one(
    root: Path,
    queue: PublishQueue,
    item: QueueItem,
    publisher: Publisher,
    config: PublishingConfig,
    now: datetime,
    report: PublishReport,
    *,
    dry_run: bool,
) -> None:
    try:
        req = build_request(root, item, dry_run=dry_run)
    except (OSError, KeyError, ValueError) as exc:
        report.failed.append(
            queue.update(
                item.key,
                status=ItemStatus.FAILED,
                error=f"testi del post illeggibili: {exc}"[:ERROR_MAX_CHARS],
            )
        )
        return
    if not req.dry_run:
        item = queue.update(item.key, status=ItemStatus.PUBLISHING)
    result = publisher.publish(req)
    log.info(
        "publish_result",
        stage="publish",
        idempotency_key=req.idempotency_key,
        clip_id=req.clip_id,
        platform=req.platform.value,
        status=result.status.value,
    )
    _apply(queue, item, result, config, now, report)


def _apply(
    queue: PublishQueue,
    item: QueueItem,
    result: PublishResult,
    config: PublishingConfig,
    now: datetime,
    report: PublishReport,
) -> None:
    match result.status:
        case PublishStatus.DRY_RUN:
            report.simulated.append(
                queue.update(item.key, status=ItemStatus.QUEUED, dry_run_at=now)
            )
        case PublishStatus.PUBLISHED | PublishStatus.DUPLICATE:
            report.published.append(
                queue.update(
                    item.key,
                    status=ItemStatus.PUBLISHED,
                    post_id=result.platform_post_id,
                    permalink=result.permalink,
                    published_at=result.published_at or now,
                    error=None,
                )
            )
        case PublishStatus.BLOCKED:
            queue.update(item.key, status=ItemStatus.QUEUED)
        case _:  # FAILED e stati non previsti per questo publisher
            attempts = item.attempts + 1
            error = (result.error or result.status.value)[:ERROR_MAX_CHARS]
            if attempts >= config.max_attempts:
                updated = queue.update(
                    item.key, status=ItemStatus.FAILED, attempts=attempts, error=error
                )
            else:
                updated = queue.update(
                    item.key,
                    status=ItemStatus.QUEUED,
                    attempts=attempts,
                    error=error,
                    scheduled_at=now + timedelta(minutes=config.retry_delay_minutes),
                )
            report.failed.append(updated)

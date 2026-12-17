"""Coda di pubblicazione su file e pianificazione degli slot (WP-16, ADR 0024).

La coda vive in `<clips>/publish_queue.json`: una voce per (clip, piattaforma), con l'orario
previsto e l'esito. Le clip arrivano dall'output di `clipper batch` / `clipper process`:
ogni `clip_XX.post.json` accanto al suo `clip_XX.mp4` è una clip pronta.

Pianificazione: ogni piattaforma ha `posts_per_day` slot distribuiti in modo uniforme nella
fascia oraria; le clip nuove prendono i primi slot liberi, alternando i video (prima la
clip migliore di ogni video, poi la seconda…), così non escono due clip dello stesso video
di fila.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Any

from clipper.contracts import Platform
from clipper.contracts.models import PUBLISH_KEY_VERSION
from clipper.contracts.states import Stage, idempotency_key
from clipper.publishing.config import PublishingConfig

QUEUE_NAME = "publish_queue.json"
QUEUE_VERSION = 1
POST_SUFFIX = ".post.json"
SHORT_ID_CHARS = 8
# Quanto prima dell'ora giusta si può riempire uno slot: niente slot già passati.
MIN_LEAD = timedelta(minutes=2)
# Giorni in avanti in cui cercare slot liberi: 10 post al giorno per un anno bastano.
MAX_DAYS_AHEAD = 366


class ItemStatus(StrEnum):
    QUEUED = "queued"
    PUBLISHING = "publishing"  # in corso, o run morto a metà: va verificato a mano
    PUBLISHED = "published"
    FAILED = "failed"
    VERIFY = "verify"  # un run è morto durante la pubblicazione: controllare sul social


@dataclass(frozen=True, slots=True)
class ClipPost:
    """Una clip pronta: il video, i suoi testi e la posizione nel ranking del suo video."""

    video: str  # nome della cartella del video (es. "TEST1__a1b2c3d4")
    clip: str  # percorso relativo alla radice delle clip, con "/"
    rank: int  # 0 = la migliore del video
    post: dict[str, Any]  # contenuto di clip_XX.post.json

    @property
    def clip_stem(self) -> str:
        return Path(self.clip).stem


@dataclass(frozen=True, slots=True)
class QueueItem:
    key: str
    video: str
    clip: str
    platform: Platform
    account: str
    scheduled_at: datetime
    status: ItemStatus = ItemStatus.QUEUED
    attempts: int = 0
    post_id: str | None = None
    permalink: str | None = None
    published_at: datetime | None = None
    dry_run_at: datetime | None = None
    error: str | None = None

    @property
    def short_id(self) -> str:
        return self.key.split(":")[-1][:SHORT_ID_CHARS]

    def to_json(self) -> dict[str, Any]:
        data = asdict(self)
        for name in ("scheduled_at", "published_at", "dry_run_at"):
            value = data[name]
            data[name] = value.isoformat() if value is not None else None
        data["platform"] = self.platform.value
        data["status"] = self.status.value
        return data

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> QueueItem:
        def when(name: str) -> datetime | None:
            value = data.get(name)
            return datetime.fromisoformat(value) if value else None

        scheduled = when("scheduled_at")
        if scheduled is None:
            raise ValueError(f"voce {data.get('key')} senza scheduled_at")
        return cls(
            key=data["key"],
            video=data["video"],
            clip=data["clip"],
            platform=Platform(data["platform"]),
            account=data["account"],
            scheduled_at=scheduled,
            status=ItemStatus(data["status"]),
            attempts=int(data.get("attempts", 0)),
            post_id=data.get("post_id"),
            permalink=data.get("permalink"),
            published_at=when("published_at"),
            dry_run_at=when("dry_run_at"),
            error=data.get("error"),
        )


def publish_key(video: str, clip_stem: str, platform: Platform, account: str) -> str:
    """Stessa chiave di `PublishRequest.idempotency_key`: una sola volta per clip e account."""
    return idempotency_key(video, Stage.PUBLISH, PUBLISH_KEY_VERSION, clip_stem, platform, account)


class PublishQueue:
    def __init__(self, path: Path, items: dict[str, QueueItem] | None = None) -> None:
        self.path = path
        self.items: dict[str, QueueItem] = dict(items or {})

    @classmethod
    def load(cls, path: Path) -> PublishQueue:
        if not path.exists():
            return cls(path)
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("version") != QUEUE_VERSION:
            raise ValueError(f"{path}: versione della coda non supportata: {data.get('version')}")
        items = {i["key"]: QueueItem.from_json(i) for i in data["items"]}
        return cls(path, items)

    def save(self) -> None:
        """Scrittura atomica: mai una coda scritta a metà (ci sono in gioco post pubblici)."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        ordered = sorted(self.items.values(), key=lambda i: (i.scheduled_at, i.platform, i.clip))
        payload = {"version": QUEUE_VERSION, "items": [i.to_json() for i in ordered]}
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)

    def update(self, key: str, **changes: Any) -> QueueItem:
        item = replace(self.items[key], **changes)
        self.items[key] = item
        self.save()
        return item

    def for_platform(self, platform: Platform) -> list[QueueItem]:
        return sorted(
            (i for i in self.items.values() if i.platform is platform),
            key=lambda i: i.scheduled_at,
        )

    def find(self, short_id: str) -> QueueItem | None:
        matches = [i for i in self.items.values() if i.short_id.startswith(short_id)]
        return matches[0] if len(matches) == 1 else None


# --- scoperta delle clip ------------------------------------------------------------


def discover_clips(root: Path) -> list[ClipPost]:
    """Le clip pronte sotto `root`, video più vecchi prima, ognuna con il suo rank.

    Una clip è pronta se ha `clip_XX.mp4` e `clip_XX.post.json` (senza testi non si pubblica).
    `root` è la cartella di `clipper batch` (una sottocartella per video) oppure l'output di
    un singolo `clipper process` (clip direttamente dentro): in quel caso è un video solo.
    """
    if not root.is_dir():
        return []
    if any(root.glob(f"clip_*{POST_SUFFIX}")):
        videos = [root]
    else:
        videos = sorted(
            (d for d in root.iterdir() if d.is_dir() and any(d.glob(f"clip_*{POST_SUFFIX}"))),
            key=lambda d: (d.stat().st_mtime, d.name),
        )
    clips: list[ClipPost] = []
    for video in videos:
        posts = sorted(video.glob(f"clip_*{POST_SUFFIX}"))
        rank = 0
        for post_path in posts:
            mp4 = video / (post_path.name.removesuffix(POST_SUFFIX) + ".mp4")
            if not mp4.is_file():
                continue
            data = json.loads(post_path.read_text(encoding="utf-8"))
            clips.append(
                ClipPost(video.resolve().name, mp4.relative_to(root).as_posix(), rank, data)
            )
            rank += 1
    return clips


def interleave(clips: Sequence[ClipPost]) -> list[ClipPost]:
    """Prima la migliore di ogni video, poi la seconda, ecc. (video più vecchi prima)."""
    order = list(dict.fromkeys(c.video for c in clips))
    by_rank = sorted(clips, key=lambda c: (c.rank, order.index(c.video)))
    return by_rank


# --- slot ---------------------------------------------------------------------------


def daily_slots(day: date, posts_per_day: int, config: PublishingConfig) -> list[datetime]:
    """`posts_per_day` orari distribuiti in modo uniforme nella fascia del giorno."""
    tz = config.timezone
    start = datetime.combine(day, config.window_start, tz)
    end = datetime.combine(day, config.window_end, tz)
    step = (end - start) / posts_per_day
    return [start + step * i for i in range(posts_per_day)]


def free_slots(
    occupied: set[datetime], now: datetime, posts_per_day: int, config: PublishingConfig
) -> Iterator[datetime]:
    """Gli slot futuri non ancora occupati, in ordine."""
    first_day = now.astimezone(config.timezone).date()
    taken = {t.astimezone(config.timezone) for t in occupied}
    for offset in range(MAX_DAYS_AHEAD):
        for slot in daily_slots(first_day + timedelta(days=offset), posts_per_day, config):
            if slot >= now + MIN_LEAD and slot not in taken:
                yield slot


def plan(
    queue: PublishQueue, clips: Sequence[ClipPost], config: PublishingConfig, now: datetime
) -> list[QueueItem]:
    """Aggiunge alla coda le (clip, piattaforma) nuove nei primi slot liberi. Non salva."""
    added: list[QueueItem] = []
    for platform in config.enabled_platforms():
        schedule = config.platforms[platform]
        occupied = {i.scheduled_at for i in queue.for_platform(platform)}
        slots = free_slots(occupied, now, schedule.posts_per_day, config)
        for clip in interleave(clips):
            if platform.value not in clip.post.get("posts", {}):
                continue
            key = publish_key(clip.video, clip.clip_stem, platform, schedule.account)
            if key in queue.items:
                continue
            item = QueueItem(
                key=key,
                video=clip.video,
                clip=clip.clip,
                platform=platform,
                account=schedule.account,
                scheduled_at=next(slots),
            )
            queue.items[key] = item
            added.append(item)
    return added


def next_free_slot(
    queue: PublishQueue, platform: Platform, config: PublishingConfig, now: datetime
) -> datetime:
    occupied = {
        i.scheduled_at
        for i in queue.for_platform(platform)
        if i.status in (ItemStatus.QUEUED, ItemStatus.PUBLISHING)
    }
    return next(free_slots(occupied, now, config.platforms[platform].posts_per_day, config))

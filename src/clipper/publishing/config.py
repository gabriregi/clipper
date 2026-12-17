"""Configurazione della pubblicazione da `config/publishing.yaml` (ADR 0024)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import time
from pathlib import Path
from types import MappingProxyType
from typing import Any
from zoneinfo import ZoneInfo

from clipper.contracts import Platform
from clipper.settings import load_yaml_config


@dataclass(frozen=True, slots=True)
class PlatformSchedule:
    enabled: bool
    posts_per_day: int
    account: str

    def __post_init__(self) -> None:
        if self.posts_per_day < 1:
            raise ValueError("posts_per_day deve essere >= 1")
        if not self.account.strip():
            raise ValueError("account non può essere vuoto")


@dataclass(frozen=True, slots=True)
class InstagramConfig:
    graph_host: str
    graph_version: str
    share_to_feed: bool
    poll_interval_s: float
    max_wait_s: float
    refresh_before_days: float

    def __post_init__(self) -> None:
        if self.poll_interval_s <= 0 or self.max_wait_s <= 0:
            raise ValueError("instagram: poll_interval_s e max_wait_s devono essere > 0")

    @property
    def base_url(self) -> str:
        return f"{self.graph_host.rstrip('/')}/{self.graph_version}"


@dataclass(frozen=True, slots=True)
class PublishingConfig:
    timezone: ZoneInfo
    window_start: time
    window_end: time
    max_delay_minutes: float
    max_attempts: int
    retry_delay_minutes: float
    platforms: MappingProxyType[Platform, PlatformSchedule]
    instagram: InstagramConfig

    def __post_init__(self) -> None:
        if self.window_start >= self.window_end:
            raise ValueError("window: start deve essere prima di end (stesso giorno)")
        if self.max_attempts < 1:
            raise ValueError("max_attempts deve essere >= 1")
        if self.max_delay_minutes < 0 or self.retry_delay_minutes < 0:
            raise ValueError("max_delay_minutes e retry_delay_minutes devono essere >= 0")

    def enabled_platforms(self) -> list[Platform]:
        return [p for p, s in self.platforms.items() if s.enabled]

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PublishingConfig:
        ig = data["instagram"]
        return cls(
            timezone=ZoneInfo(str(data["timezone"])),
            window_start=time.fromisoformat(str(data["window"]["start"])),
            window_end=time.fromisoformat(str(data["window"]["end"])),
            max_delay_minutes=float(data["max_delay_minutes"]),
            max_attempts=int(data["max_attempts"]),
            retry_delay_minutes=float(data["retry_delay_minutes"]),
            platforms=MappingProxyType(
                {
                    Platform(name): PlatformSchedule(
                        enabled=bool(p["enabled"]),
                        posts_per_day=int(p["posts_per_day"]),
                        account=str(p["account"]),
                    )
                    for name, p in data["platforms"].items()
                }
            ),
            instagram=InstagramConfig(
                graph_host=str(ig["graph_host"]),
                graph_version=str(ig["graph_version"]),
                share_to_feed=bool(ig["share_to_feed"]),
                poll_interval_s=float(ig["poll_interval_s"]),
                max_wait_s=float(ig["max_wait_s"]),
                refresh_before_days=float(ig["refresh_before_days"]),
            ),
        )

    @classmethod
    def from_config(cls, config_dir: Path | None = None) -> PublishingConfig:
        return cls.from_dict(load_yaml_config("publishing", config_dir))

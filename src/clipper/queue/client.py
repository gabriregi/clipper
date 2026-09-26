"""Client Redis condiviso da coda, limiti e kill switch."""

from __future__ import annotations

from redis import Redis

from clipper.settings import Settings


def make_redis_client(settings: Settings) -> Redis:
    """`decode_responses=True`: la coda e il kill switch lavorano su stringhe, non bytes."""
    return Redis.from_url(settings.redis_url, decode_responses=True)

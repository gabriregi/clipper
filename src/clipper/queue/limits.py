"""Token bucket per le quote API e semaforo per i job pesanti, condivisi su Redis (PLAN §8).

Entrambi usano uno script Lua eseguito con `EVAL`: su Redis un singolo comando (script
incluso) è atomico, quindi due worker che controllano il limite nello stesso istante non
vedono mai uno stato a metà. Servono un Redis vero: non hanno un doppio unitario, solo
test di integrazione (`tests/integration/test_queue.py`).
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, Field

from clipper.settings import load_yaml_config

# ARGV: capacity, refill_per_s, now, cost. Rifornisce i token in base al tempo trascorso
# dall'ultima chiamata, poi li scala se ce ne sono abbastanza.
_TOKEN_BUCKET_SCRIPT = """
local key = KEYS[1]
local capacity = tonumber(ARGV[1])
local refill_per_s = tonumber(ARGV[2])
local now = tonumber(ARGV[3])
local cost = tonumber(ARGV[4])

local data = redis.call('HMGET', key, 'tokens', 'ts')
local tokens = tonumber(data[1])
local ts = tonumber(data[2])
if tokens == nil then
  tokens = capacity
  ts = now
end
local elapsed = now - ts
if elapsed < 0 then elapsed = 0 end
tokens = math.min(capacity, tokens + elapsed * refill_per_s)

local allowed = 0
if tokens >= cost then
  tokens = tokens - cost
  allowed = 1
end
redis.call('HSET', key, 'tokens', tostring(tokens), 'ts', tostring(now))
redis.call('EXPIRE', key, 172800)
return allowed
"""

# ARGV: holder, now, ttl, capacity. Finestra scorrevole: un titolare più vecchio di `ttl`
# libera lo slot da solo, anche se il worker che l'aveva preso è morto senza rilasciarlo.
_SEMAPHORE_ACQUIRE_SCRIPT = """
local key = KEYS[1]
local holder = ARGV[1]
local now = tonumber(ARGV[2])
local ttl = tonumber(ARGV[3])
local capacity = tonumber(ARGV[4])

redis.call('ZREMRANGEBYSCORE', key, '-inf', now - ttl)
local count = redis.call('ZCARD', key)
if count < capacity then
  redis.call('ZADD', key, now, holder)
  redis.call('EXPIRE', key, ttl)
  return 1
end
return 0
"""


class EvalRedis(Protocol):
    def eval(self, script: str, numkeys: int, *keys_and_args: Any) -> Any: ...
    def zrem(self, key: str, *members: str) -> int: ...
    def zremrangebyscore(self, key: str, min: Any, max: Any) -> int: ...
    def zcard(self, key: str) -> int: ...


class RateLimitConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    capacity: float = Field(gt=0)
    refill_per_day: float = Field(gt=0)

    @classmethod
    def load_all(cls, config_dir: Path | None = None) -> dict[str, RateLimitConfig]:
        data = load_yaml_config("queue", config_dir)["rate_limits"]
        return {name: cls.model_validate(v) for name, v in data.items()}


class TokenBucket:
    """Un bucket per nome (es. `youtube_publish`), condiviso tra tutti i worker."""

    def __init__(self, redis: EvalRedis, name: str, config: RateLimitConfig) -> None:
        self.redis = redis
        self.key = f"clipper:ratelimit:{name}"
        self.capacity = config.capacity
        self.refill_per_s = config.refill_per_day / 86400

    def try_acquire(self, cost: float = 1.0, now: float | None = None) -> bool:
        now = time.time() if now is None else now
        allowed = self.redis.eval(
            _TOKEN_BUCKET_SCRIPT, 1, self.key, self.capacity, self.refill_per_s, now, cost
        )
        return bool(int(allowed))


class ConcurrencyLimitReachedError(RuntimeError):
    pass


class Semaphore:
    """Limita quanti job pesanti (ASR, render, LLM) girano insieme (PLAN §4a, §8)."""

    def __init__(self, redis: EvalRedis, name: str, capacity: int, ttl_s: float = 600) -> None:
        self.redis = redis
        self.key = f"clipper:semaphore:{name}"
        self.capacity = capacity
        self.ttl_s = ttl_s

    def try_acquire(self, holder: str | None = None, now: float | None = None) -> str | None:
        holder = holder or uuid.uuid4().hex
        now = time.time() if now is None else now
        acquired = self.redis.eval(
            _SEMAPHORE_ACQUIRE_SCRIPT, 1, self.key, holder, now, self.ttl_s, self.capacity
        )
        return holder if int(acquired) else None

    def release(self, holder: str) -> None:
        self.redis.zrem(self.key, holder)

    def current_count(self, now: float | None = None) -> int:
        now = time.time() if now is None else now
        self.redis.zremrangebyscore(self.key, "-inf", now - self.ttl_s)
        return int(self.redis.zcard(self.key))

    @contextmanager
    def acquire(self, holder: str | None = None, now: float | None = None) -> Iterator[str]:
        """Solleva `ConcurrencyLimitReachedError` se non c'è posto; non aspetta in coda."""
        acquired = self.try_acquire(holder, now)
        if acquired is None:
            raise ConcurrencyLimitReachedError(self.key)
        try:
            yield acquired
        finally:
            self.release(acquired)

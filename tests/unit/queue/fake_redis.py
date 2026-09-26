"""Fake minimale di redis-py: solo le operazioni di liste/stringhe/zset che `JobQueue`,
`KillSwitch` e i loro test usano. Non implementa `eval` (token bucket e semaforo hanno solo
test di integrazione contro un Redis vero, vedi `src/clipper/queue/limits.py`).
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any


class FakePipeline:
    def __init__(self, redis: FakeRedis) -> None:
        self._redis = redis
        self._ops: list[tuple[str, tuple[Any, ...]]] = []

    def lpush(self, key: str, value: str) -> FakePipeline:
        self._ops.append(("lpush", (key, value)))
        return self

    def zremrangebyscore(self, key: str, min: Any, max: Any) -> FakePipeline:
        self._ops.append(("zremrangebyscore", (key, min, max)))
        return self

    def execute(self) -> list[Any]:
        results = [getattr(self._redis, name)(*args) for name, args in self._ops]
        self._ops.clear()
        return results


class FakeRedis:
    def __init__(self) -> None:
        self._strings: dict[str, str] = {}
        self._lists: dict[str, list[str]] = defaultdict(list)
        self._zsets: dict[str, dict[str, float]] = defaultdict(dict)

    # strings (kill switch) ------------------------------------------------------

    def get(self, key: str) -> str | None:
        return self._strings.get(key)

    def set(self, key: str, value: str) -> None:
        self._strings[key] = str(value)

    def delete(self, key: str) -> None:
        self._strings.pop(key, None)

    # liste (coda pendente e DLQ) --------------------------------------------------

    def lpush(self, key: str, value: str) -> int:
        self._lists[key].insert(0, value)
        return len(self._lists[key])

    def rpop(self, key: str) -> str | None:
        values = self._lists.get(key)
        return values.pop() if values else None

    def llen(self, key: str) -> int:
        return len(self._lists.get(key, []))

    def lrange(self, key: str, start: int, end: int) -> list[str]:
        values = self._lists.get(key, [])
        return values[start:] if end == -1 else values[start : end + 1]

    # sorted set (retry ritardati) ---------------------------------------------------

    def zadd(self, key: str, mapping: dict[str, float]) -> int:
        added = sum(member not in self._zsets[key] for member in mapping)
        self._zsets[key].update(mapping)
        return added

    def zrangebyscore(self, key: str, min: Any, max: Any) -> list[str]:
        lo = float("-inf") if min == "-inf" else float(min)
        hi = float("inf") if max in ("+inf", "inf") else float(max)
        items = sorted(self._zsets.get(key, {}).items(), key=lambda kv: kv[1])
        return [member for member, score in items if lo <= score <= hi]

    def zremrangebyscore(self, key: str, min: Any, max: Any) -> int:
        to_remove = self.zrangebyscore(key, min, max)
        for member in to_remove:
            self._zsets[key].pop(member, None)
        return len(to_remove)

    def zcard(self, key: str) -> int:
        return len(self._zsets.get(key, {}))

    def pipeline(self) -> FakePipeline:
        return FakePipeline(self)

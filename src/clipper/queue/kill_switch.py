"""Kill switch globale (PLAN §8): un flag su Redis, letto da tutti i worker e i publisher.

Di default segue `Settings.kill_switch` (attivo) finché nessuno lo tocca; un comando
amministrativo (CLI ora, bot Telegram in WP-12) lo disattiva scrivendo su Redis, senza
bisogno di riavviare nulla.
"""

from __future__ import annotations

from typing import Any, Protocol

from clipper.queue._util import to_str_or_none

KILL_SWITCH_KEY = "clipper:kill_switch"
_ON = "1"
_OFF = "0"


class GetSetRedis(Protocol):
    def get(self, key: str) -> Any: ...
    def set(self, key: str, value: str) -> object: ...
    def delete(self, key: str) -> object: ...


class KillSwitch:
    def __init__(self, redis: GetSetRedis, default_active: bool) -> None:
        self.redis = redis
        self.default_active = default_active

    def is_active(self) -> bool:
        value = to_str_or_none(self.redis.get(KILL_SWITCH_KEY))
        return self.default_active if value is None else value == _ON

    def activate(self) -> None:
        self.redis.set(KILL_SWITCH_KEY, _ON)

    def deactivate(self) -> None:
        self.redis.set(KILL_SWITCH_KEY, _OFF)

    def reset_to_default(self) -> None:
        """Torna a seguire `Settings.kill_switch` invece del valore esplicito su Redis."""
        self.redis.delete(KILL_SWITCH_KEY)

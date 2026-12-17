"""Kill switch locale su file, per chi usa il batch senza Redis (ADR 0024).

Stessa semantica di `clipper.queue.kill_switch.KillSwitch` (che si riusa così com'è): se
nessuno l'ha toccato vale `KILL_SWITCH` di `.env` (attivo di default); `clipper publish
kill-switch on|off` lo scrive qui e vince su `.env`.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

FLAGS_NAME = ".publish_flags.json"


class FileFlags:
    """Il minimo di Redis che serve a `KillSwitch` (get/set/delete), su un file JSON."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def _read(self) -> dict[str, str]:
        if not self.path.exists():
            return {}
        data: dict[str, str] = json.loads(self.path.read_text(encoding="utf-8"))
        return data

    def _write(self, data: dict[str, str]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)

    def get(self, key: str) -> Any:
        return self._read().get(key)

    def set(self, key: str, value: str) -> object:
        data = self._read()
        data[key] = value
        self._write(data)
        return True

    def delete(self, key: str) -> object:
        data = self._read()
        existed = data.pop(key, None) is not None
        self._write(data)
        return existed

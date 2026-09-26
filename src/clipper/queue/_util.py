"""Normalizzazione bytes/str: redis-py restituisce bytes se decode_responses=False.

I nostri client si creano sempre con `decode_responses=True` (`client.py`), ma i tipi
dichiarati da redis-py restano `bytes | str` indipendentemente dal flag: queste funzioni
tengono il resto del codice a `str` senza sparpagliare `isinstance` ovunque.
"""

from __future__ import annotations

from typing import Any


def to_str(value: Any) -> str:
    return value.decode("utf-8") if isinstance(value, bytes) else str(value)


def to_str_or_none(value: Any) -> str | None:
    return None if value is None else to_str(value)

from __future__ import annotations

import pytest

from clipper.queue.kill_switch import KillSwitch
from tests.unit.queue.fake_redis import FakeRedis


@pytest.mark.parametrize("default_active", [True, False])
def test_follows_default_until_set(default_active: bool) -> None:
    switch = KillSwitch(FakeRedis(), default_active)
    assert switch.is_active() is default_active


def test_activate_and_deactivate_override_the_default() -> None:
    switch = KillSwitch(FakeRedis(), default_active=False)
    switch.activate()
    assert switch.is_active() is True
    switch.deactivate()
    assert switch.is_active() is False


def test_reset_returns_to_the_default() -> None:
    switch = KillSwitch(FakeRedis(), default_active=True)
    switch.deactivate()
    assert switch.is_active() is False
    switch.reset_to_default()
    assert switch.is_active() is True


def test_shared_across_instances_on_the_same_redis() -> None:
    """Simula più worker: leggono lo stesso flag scritto da uno di loro."""
    redis = FakeRedis()
    writer = KillSwitch(redis, default_active=True)
    reader = KillSwitch(redis, default_active=True)
    writer.deactivate()
    assert reader.is_active() is False


def test_tolerates_bytes_values_from_a_non_decoding_client() -> None:
    """Se un client non decodifica (decode_responses=False) i valori arrivano come bytes."""

    class BytesRedis:
        def __init__(self) -> None:
            self.value: bytes | None = None

        def get(self, key: str) -> bytes | None:
            return self.value

        def set(self, key: str, value: str) -> None:
            self.value = value.encode()

        def delete(self, key: str) -> None:
            self.value = None

    switch = KillSwitch(BytesRedis(), default_active=True)
    switch.deactivate()
    assert switch.is_active() is False
    switch.activate()
    assert switch.is_active() is True

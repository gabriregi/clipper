from __future__ import annotations

import pytest
from typer.testing import CliRunner

import clipper.queue as queue_module
from clipper import cli
from tests.unit.queue.fake_redis import FakeRedis


@pytest.fixture
def fake_redis(monkeypatch: pytest.MonkeyPatch) -> FakeRedis:
    redis = FakeRedis()
    monkeypatch.setattr(queue_module, "make_redis_client", lambda settings: redis)
    return redis


def test_queue_status_reports_counts_and_kill_switch(fake_redis: FakeRedis) -> None:
    fake_redis.lpush("clipper:queue:processing:pending", "job-1")
    result = CliRunner().invoke(cli.app, ["queue", "status", "processing"])
    assert result.exit_code == 0
    assert "pending=1" in result.output
    assert "retry=0" in result.output
    assert "dlq=0" in result.output
    assert "kill_switch=attivo" in result.output  # default di Settings.kill_switch


def test_queue_kill_switch_on_off_status(fake_redis: FakeRedis) -> None:
    runner = CliRunner()
    assert "disattivo" in runner.invoke(cli.app, ["queue", "kill-switch", "off"]).output
    assert "disattivo" in runner.invoke(cli.app, ["queue", "kill-switch", "status"]).output
    assert "attivo" in runner.invoke(cli.app, ["queue", "kill-switch", "on"]).output


def test_queue_kill_switch_rejects_unknown_action(fake_redis: FakeRedis) -> None:
    result = CliRunner().invoke(cli.app, ["queue", "kill-switch", "sideways"])
    assert result.exit_code != 0

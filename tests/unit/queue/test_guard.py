from __future__ import annotations

from clipper.contracts import Platform, PublishMode, PublishRequest, PublishResult, PublishStatus
from clipper.queue.guard import GuardedPublisher
from clipper.queue.kill_switch import KillSwitch
from tests.unit.queue.fake_redis import FakeRedis


class RecordingPublisher:
    platform = Platform.YOUTUBE

    def __init__(self) -> None:
        self.received: list[PublishRequest] = []

    def publish(self, req: PublishRequest) -> PublishResult:
        self.received.append(req)
        return PublishResult(
            clip_id=req.clip_id,
            platform=req.platform,
            account_id=req.account_id,
            idempotency_key=req.idempotency_key,
            status=PublishStatus.PUBLISHED if not req.dry_run else PublishStatus.DRY_RUN,
            platform_post_id="p1" if not req.dry_run else None,
        )


def request(**overrides: object) -> PublishRequest:
    data: dict[str, object] = {
        "clip_id": "c1",
        "source_video_id": "vid1",
        "platform": Platform.YOUTUBE,
        "account_id": "acc1",
        "publish_mode": PublishMode.API,
        "video_key": "render/vid1/v1/c1.mp4",
        "title": "t",
    }
    return PublishRequest.model_validate(data | overrides)


def test_exposes_the_inner_platform() -> None:
    guarded = GuardedPublisher(RecordingPublisher(), KillSwitch(FakeRedis(), False), False)
    assert guarded.platform is Platform.YOUTUBE


def test_kill_switch_blocks_every_publish_without_calling_inner() -> None:
    inner = RecordingPublisher()
    switch = KillSwitch(FakeRedis(), default_active=True)
    guarded = GuardedPublisher(inner, switch, force_dry_run=False)

    result = guarded.publish(request())

    assert result.status is PublishStatus.BLOCKED
    assert result.error == "kill switch attivo"
    assert result.idempotency_key == request().idempotency_key
    assert inner.received == []  # non ha nemmeno provato a pubblicare


def test_publishes_when_kill_switch_is_off() -> None:
    inner = RecordingPublisher()
    guarded = GuardedPublisher(
        inner, KillSwitch(FakeRedis(), default_active=False), force_dry_run=False
    )
    result = guarded.publish(request(dry_run=False))
    assert result.status is PublishStatus.PUBLISHED
    assert inner.received[0].dry_run is False


def test_force_dry_run_overrides_a_false_request() -> None:
    inner = RecordingPublisher()
    guarded = GuardedPublisher(
        inner, KillSwitch(FakeRedis(), default_active=False), force_dry_run=True
    )

    guarded.publish(request(dry_run=False))

    assert inner.received[0].dry_run is True


def test_force_dry_run_does_not_touch_an_already_true_request() -> None:
    inner = RecordingPublisher()
    guarded = GuardedPublisher(
        inner, KillSwitch(FakeRedis(), default_active=False), force_dry_run=True
    )

    req = request(dry_run=True)
    guarded.publish(req)

    assert inner.received[0] is req  # nessuna copia inutile


def test_force_dry_run_false_lets_a_real_publish_through() -> None:
    inner = RecordingPublisher()
    guarded = GuardedPublisher(
        inner, KillSwitch(FakeRedis(), default_active=False), force_dry_run=False
    )
    guarded.publish(request(dry_run=False))
    assert inner.received[0].dry_run is False


def test_kill_switch_wins_over_dry_run_forcing() -> None:
    inner = RecordingPublisher()
    guarded = GuardedPublisher(
        inner, KillSwitch(FakeRedis(), default_active=True), force_dry_run=True
    )
    result = guarded.publish(request(dry_run=False))
    assert result.status is PublishStatus.BLOCKED
    assert inner.received == []

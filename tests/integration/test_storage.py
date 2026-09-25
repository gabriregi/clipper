"""S3Storage contro MinIO (`docker compose up -d`)."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from clipper.contracts import ClipState
from clipper.settings import Settings
from clipper.storage.retention import RetentionFacts, RetentionPolicy, run_retention
from clipper.storage.s3 import S3Storage, make_client

pytestmark = pytest.mark.integration


@pytest.fixture
def storage() -> Iterator[S3Storage]:
    settings = Settings()
    s = S3Storage(make_client(settings), f"clipper-test-{uuid.uuid4().hex[:8]}")
    s.ensure_bucket()
    yield s
    s.delete(o.key for o in s.list_objects())
    s.client.delete_bucket(Bucket=s.bucket)


def test_put_get_presigned(storage: S3Storage, tmp_path: Path) -> None:
    src = tmp_path / "clip.mp4"
    src.write_bytes(b"\x00fake-mp4")
    key = storage.put(src, "render/vid/v1/clip.mp4")
    assert storage.get(key, tmp_path / "out.mp4").read_bytes() == b"\x00fake-mp4"
    response = httpx.get(storage.presigned_url(key, ttl_s=60))
    assert response.status_code == 200
    assert response.content == b"\x00fake-mp4"


def test_retention_deletes_only_what_policy_allows(storage: S3Storage, tmp_path: Path) -> None:
    now = datetime.now(UTC)
    keys = [
        "raw/done/v1/s.mp4",
        "raw/busy/v1/s.mp4",
        "render/done/v1/c1.mp4",
        "metadata/done/v1/c1.json",
    ]
    for i, key in enumerate(keys):
        f = tmp_path / str(i)
        f.write_bytes(key.encode())
        storage.put(f, key)
    policy = RetentionPolicy(
        render_days_after_publish=14,
        raw_release_states=frozenset({ClipState.REJECTED, ClipState.PUBLISHED, ClipState.MEASURED}),
    )
    facts = RetentionFacts(
        raw_releasable_videos=frozenset({"done"}),
        clip_first_published_at={"c1": now - timedelta(days=15)},
    )
    run_retention(storage, facts, policy, now, dry_run=False)
    assert {o.key for o in storage.list_objects()} == {
        "raw/busy/v1/s.mp4",
        "metadata/done/v1/c1.json",
    }

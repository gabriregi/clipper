"""S3Storage contro moto (S3 emulato in-process, nessuna rete)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import boto3
import pytest
from botocore.config import Config
from moto import mock_aws

from clipper.contracts import Storage
from clipper.settings import Settings
from clipper.storage.s3 import ArtifactConflictError, S3Storage, make_client

BUCKET = "clipper-test"


@pytest.fixture
def storage(monkeypatch: pytest.MonkeyPatch) -> Iterator[S3Storage]:
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    with mock_aws():
        client = boto3.client(
            "s3", region_name="us-east-1", config=Config(signature_version="s3v4")
        )
        s = S3Storage(client, BUCKET)
        s.ensure_bucket()
        yield s


def write(path: Path, data: bytes) -> Path:
    path.write_bytes(data)
    return path


def test_implements_storage_protocol(storage: S3Storage) -> None:
    assert isinstance(storage, Storage)


def test_put_get_roundtrip(storage: S3Storage, tmp_path: Path) -> None:
    src = write(tmp_path / "a.json", b'{"ok": true}')
    key = storage.put(src, "transcript/vid/v1/a.json")
    assert storage.exists(key)
    out = storage.get(key, tmp_path / "nested" / "dir" / "a.json")
    assert out.read_bytes() == b'{"ok": true}'


def test_put_same_content_is_idempotent(storage: S3Storage, tmp_path: Path) -> None:
    src = write(tmp_path / "a.bin", b"x" * 10)
    storage.put(src, "raw/vid/v1/a.bin")
    assert storage.put(src, "raw/vid/v1/a.bin") == "raw/vid/v1/a.bin"


def test_put_different_content_is_rejected(storage: S3Storage, tmp_path: Path) -> None:
    storage.put(write(tmp_path / "a", b"one"), "raw/vid/v1/a")
    with pytest.raises(ArtifactConflictError):
        storage.put(write(tmp_path / "b", b"two"), "raw/vid/v1/a")


def test_presigned_url(storage: S3Storage, tmp_path: Path) -> None:
    storage.put(write(tmp_path / "c.mp4", b"video"), "render/vid/v1/c.mp4")
    url = storage.presigned_url("render/vid/v1/c.mp4", ttl_s=600)
    assert "render/vid/v1/c.mp4" in url
    assert "X-Amz-Expires=600" in url


def test_list_and_delete(storage: S3Storage, tmp_path: Path) -> None:
    for i in range(3):
        storage.put(write(tmp_path / f"{i}", bytes([i])), f"render/vid/v1/{i}.mp4")
    storage.put(write(tmp_path / "t", b"t"), "transcript/vid/v1/t.json")
    keys = [o.key for o in storage.list_objects("render/")]
    assert len(keys) == 3
    assert storage.delete(keys[:2]) == 2
    remaining = {o.key for o in storage.list_objects()}
    assert remaining == {keys[2], "transcript/vid/v1/t.json"}
    assert not storage.exists(keys[0])


def test_make_client_uses_settings() -> None:
    settings = Settings(_env_file=None, s3_endpoint_url="http://minio:9000")  # type: ignore[call-arg]
    client = make_client(settings)
    assert client.meta.endpoint_url == "http://minio:9000"
    assert client.meta.region_name == "us-east-1"

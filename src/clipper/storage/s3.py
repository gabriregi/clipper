"""Client S3 per MinIO (sviluppo) e Cloudflare R2 (produzione). Implementa `Storage`."""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from clipper.settings import Settings

if TYPE_CHECKING:
    from mypy_boto3_s3.client import S3Client

SHA256_METADATA = "sha256"
DELETE_BATCH = 1000  # limite di DeleteObjects dell'API S3
_CHUNK = 1024 * 1024


class ArtifactConflictError(RuntimeError):
    """La chiave esiste già con un contenuto diverso: gli artifact sono immutabili."""


@dataclass(frozen=True, slots=True)
class StoredObject:
    key: str
    size: int
    last_modified: datetime


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(_CHUNK):
            digest.update(chunk)
    return digest.hexdigest()


def make_client(settings: Settings) -> S3Client:
    return boto3.client(
        "s3",
        endpoint_url=settings.s3_endpoint_url,
        aws_access_key_id=settings.s3_access_key,
        aws_secret_access_key=settings.s3_secret_key.get_secret_value(),
        region_name=settings.s3_region,
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
    )


class S3Storage:
    def __init__(self, client: S3Client, bucket: str) -> None:
        self.client = client
        self.bucket = bucket

    @classmethod
    def from_settings(cls, settings: Settings) -> S3Storage:
        return cls(make_client(settings), settings.s3_bucket)

    def ensure_bucket(self) -> None:
        try:
            self.client.head_bucket(Bucket=self.bucket)
        except ClientError:
            self.client.create_bucket(Bucket=self.bucket)

    def _remote_sha256(self, key: str) -> str | None:
        """sha256 salvato nei metadata, "" se l'oggetto non lo ha, None se non esiste."""
        try:
            head = self.client.head_object(Bucket=self.bucket, Key=key)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in {"404", "NoSuchKey", "NotFound"}:
                return None
            raise
        return head.get("Metadata", {}).get(SHA256_METADATA, "")

    def exists(self, key: str) -> bool:
        return self._remote_sha256(key) is not None

    def put(self, local: Path, key: str) -> str:
        """Carica `local` su `key`. Rieseguire con lo stesso file non fa nulla;
        con un file diverso solleva `ArtifactConflictError`."""
        digest = file_sha256(local)
        remote = self._remote_sha256(key)
        if remote == digest:
            return key
        if remote is not None:
            raise ArtifactConflictError(f"{key} esiste già con contenuto diverso")
        self.client.upload_file(
            str(local), self.bucket, key, ExtraArgs={"Metadata": {SHA256_METADATA: digest}}
        )
        return key

    def get(self, key: str, local: Path) -> Path:
        local.parent.mkdir(parents=True, exist_ok=True)
        self.client.download_file(self.bucket, key, str(local))
        return local

    def presigned_url(self, key: str, ttl_s: int) -> str:
        return self.client.generate_presigned_url(
            "get_object", Params={"Bucket": self.bucket, "Key": key}, ExpiresIn=ttl_s
        )

    def list_objects(self, prefix: str = "") -> Iterator[StoredObject]:
        paginator = self.client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self.bucket, Prefix=prefix):
            for obj in page.get("Contents", []):
                yield StoredObject(obj["Key"], obj["Size"], obj["LastModified"])

    def delete(self, keys: Iterable[str]) -> int:
        batch: list[str] = []
        deleted = 0
        for key in keys:
            batch.append(key)
            if len(batch) == DELETE_BATCH:
                deleted += self._delete_batch(batch)
                batch = []
        if batch:
            deleted += self._delete_batch(batch)
        return deleted

    def _delete_batch(self, keys: list[str]) -> int:
        response = self.client.delete_objects(
            Bucket=self.bucket,
            Delete={"Objects": [{"Key": k} for k in keys], "Quiet": True},
        )
        errors = response.get("Errors", [])
        if errors:
            raise RuntimeError(f"cancellazione fallita per {len(errors)} oggetti: {errors[:3]}")
        return len(keys)

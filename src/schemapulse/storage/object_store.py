"""MinIO S3-compatible object store with local filesystem fallback."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

from schemapulse.config import Settings
from schemapulse.logging_setup import log_event


class ObjectStore:
    """Stores schema snapshots, migration plans, and raw datasets in MinIO or local disk."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.bucket = settings.minio_bucket
        self.local_dir = Path(settings.local_object_dir)
        self.local_dir.mkdir(parents=True, exist_ok=True)
        self._client: Any = None
        self.mode = "local"
        if not settings.is_local_mode:
            self._connect_minio()

    def _connect_minio(self) -> None:
        try:
            from minio import Minio

            client = Minio(
                self.settings.minio_endpoint,
                access_key=self.settings.minio_access_key,
                secret_key=self.settings.minio_secret_key,
                secure=self.settings.minio_secure,
            )
            if not client.bucket_exists(self.bucket):
                client.make_bucket(self.bucket)
            self._client = client
            self.mode = "minio"
            log_event("storage.minio_connected", endpoint=self.settings.minio_endpoint, bucket=self.bucket)
        except Exception as exc:
            log_event("storage.minio_fallback", level="WARNING", error=str(exc), fallback="local-disk")
            self._client = None
            self.mode = "local"

    def put_json(self, key: str, payload: Any) -> str:
        raw = json.dumps(payload, indent=2, default=str).encode("utf-8")
        if self._client is not None:
            try:
                self._client.put_object(
                    self.bucket,
                    key,
                    io.BytesIO(raw),
                    length=len(raw),
                    content_type="application/json",
                )
                return f"s3://{self.bucket}/{key}"
            except Exception as exc:
                log_event("storage.minio_put_failed", level="WARNING", key=key, error=str(exc))

        path = self.local_dir / key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        return str(path)

    def list_objects(self, prefix: str = "") -> list[str]:
        if self._client is not None:
            try:
                return [obj.object_name for obj in self._client.list_objects(self.bucket, prefix=prefix, recursive=True)]
            except Exception:
                pass
        base = self.local_dir
        results = []
        for fp in base.rglob("*"):
            if fp.is_file():
                rel = fp.relative_to(base).as_posix()
                if rel.startswith(prefix):
                    results.append(rel)
        return sorted(results)

    def health(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "bucket": self.bucket,
            "endpoint": self.settings.minio_endpoint if self.mode == "minio" else str(self.local_dir),
            "object_count": len(self.list_objects()),
        }

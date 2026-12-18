"""Redis hot cache with transparent in-memory TTL fallback."""

from __future__ import annotations

import json
import threading
import time
from typing import Any

from schemapulse.config import Settings
from schemapulse.logging_setup import log_event


class SchemaCache:
    """Caches /schema/context contracts and tenant policy lookups."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.default_ttl = settings.schema_cache_ttl_seconds
        self._client: Any = None
        self._memory: dict[str, tuple[float, str]] = {}
        self._lock = threading.Lock()
        self.mode = "memory"
        if not settings.is_local_mode:
            self._connect_redis()

    def _connect_redis(self) -> None:
        try:
            import redis

            client = redis.Redis.from_url(self.settings.redis_url, socket_connect_timeout=2.0, decode_responses=True)
            client.ping()
            self._client = client
            self.mode = "redis"
            log_event("storage.redis_connected", url=self.settings.redis_url)
        except Exception as exc:
            log_event("storage.redis_fallback", level="WARNING", error=str(exc), fallback="memory")
            self._client = None
            self.mode = "memory"

    def get_json(self, key: str) -> Any | None:
        if self._client is not None:
            try:
                raw = self._client.get(key)
                return json.loads(raw) if raw else None
            except Exception:
                pass
        with self._lock:
            entry = self._memory.get(key)
            if entry is None:
                return None
            exp, raw = entry
            if time.monotonic() > exp:
                self._memory.pop(key, None)
                return None
            return json.loads(raw)

    def set_json(self, key: str, value: Any, ttl_seconds: int | None = None) -> None:
        ttl = self.default_ttl if ttl_seconds is None else ttl_seconds
        raw = json.dumps(value, default=str)
        if self._client is not None:
            try:
                self._client.setex(key, ttl, raw)
                return
            except Exception:
                pass
        with self._lock:
            self._memory[key] = (time.monotonic() + ttl, raw)

    def invalidate_prefix(self, prefix: str) -> None:
        if self._client is not None:
            try:
                keys = list(self._client.scan_iter(match=f"{prefix}*"))
                if keys:
                    self._client.delete(*keys)
            except Exception:
                pass
        with self._lock:
            for k in [k for k in self._memory if k.startswith(prefix)]:
                self._memory.pop(k, None)

    def health(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "url": self.settings.redis_url if self.mode == "redis" else "in-memory-ttl",
        }

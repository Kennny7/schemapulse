"""Structured JSON logging with file persistence, in-memory ring buffer, and optional Logstash shipper."""

from __future__ import annotations

import json
import logging
import sys
import threading
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

_RING_BUFFER: deque[dict[str, Any]] = deque(maxlen=500)
_LOCK = threading.Lock()
_CONFIGURED = False
_LOGSTASH_URL = ""
_LOG_FILE_PATH: Path | None = None


def configure_logging(
    level: str = "INFO",
    log_file_path: str = "./logs/schemapulse.jsonl",
    logstash_http_url: str = "",
) -> None:
    """Initialize structured JSON logging once per process."""
    global _CONFIGURED, _LOGSTASH_URL, _LOG_FILE_PATH
    _LOGSTASH_URL = logstash_http_url.strip()
    _LOG_FILE_PATH = Path(log_file_path)
    _LOG_FILE_PATH.parent.mkdir(parents=True, exist_ok=True)

    root = logging.getLogger("schemapulse")
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    if not _CONFIGURED:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(logging.Formatter("%(message)s"))
        root.handlers.clear()
        root.addHandler(handler)
        root.propagate = False
        _CONFIGURED = True


def log_event(
    event: str,
    level: str = "INFO",
    **fields: Any,
) -> dict[str, Any]:
    """Emit a structured JSON event to stdout, JSONL file, ring buffer, and optional Logstash."""
    record: dict[str, Any] = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "service": "schemapulse",
        "level": level.upper(),
        "event": event,
        **fields,
    }
    line = json.dumps(record, default=str, ensure_ascii=False)

    with _LOCK:
        _RING_BUFFER.appendleft(record)
        if _LOG_FILE_PATH is not None:
            try:
                with _LOG_FILE_PATH.open("a", encoding="utf-8") as fp:
                    fp.write(line + "\n")
            except OSError:
                pass

    logger = logging.getLogger("schemapulse")
    log_fn = getattr(logger, level.lower(), logger.info)
    log_fn(line)

    if _LOGSTASH_URL:
        threading.Thread(
            target=_ship_to_logstash,
            args=(_LOGSTASH_URL, record),
            daemon=True,
        ).start()

    return record


def _ship_to_logstash(url: str, payload: dict[str, Any]) -> None:
    try:
        with httpx.Client(timeout=2.0) as client:
            client.post(url, json=payload)
    except Exception:
        # Never block or crash primary API calls if ELK is offline.
        pass


def get_recent_logs(
    limit: int = 100,
    event_prefix: str | None = None,
    level: str | None = None,
) -> list[dict[str, Any]]:
    """Return newest structured log records from the in-memory ring buffer."""
    with _LOCK:
        items = list(_RING_BUFFER)

    if event_prefix:
        items = [r for r in items if str(r.get("event", "")).startswith(event_prefix)]
    if level:
        target = level.upper()
        items = [r for r in items if str(r.get("level", "")).upper() == target]

    return items[: max(1, min(limit, 500))]


def clear_log_buffer() -> None:
    """Clear ring buffer (useful in tests)."""
    with _LOCK:
        _RING_BUFFER.clear()

"""Dynamic LLM capability prober, fallback router, and logged auto-tuner.

Features:
- Probes primary OpenAI-compatible endpoint (e.g. vLLM, llama.cpp at 10.210.8.154:8080/v1).
- If offline or unreachable, switches automatically to LLM_FALLBACK_BASE_URL (e.g. local Ollama).
- Inspects /v1/models and Ollama /api/show to discover the active model's real context window.
- Applies LLM_TOKEN_MODE ("unlimited" omits artificial output cap, "auto" adapts to context,
  "fixed" honors LLM_MAX_TOKENS) and computes optimal chunk_size / chunk_overlap dynamically.
- Logs every single parameter or endpoint change as structured event "llm.adapted" and keeps
  an auditable history exposed via GET /llm/status.
"""

from __future__ import annotations

import threading
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any

import httpx

from schemapulse.config import Settings
from schemapulse.logging_setup import log_event
from schemapulse.telemetry import LLM_ADAPTATIONS


@dataclass
class AdaptationRecord:
    """Single logged dynamic tuning decision."""

    timestamp: str
    parameter: str
    previous_value: str
    new_value: str
    reason: str


@dataclass
class ActiveLLMProfile:
    """Resolved runtime LLM settings after probing endpoints and capabilities."""

    status: str = "unprobed"  # "online" | "fallback" | "offline"
    active_base_url: str = ""
    active_model: str = ""
    detected_backend: str = "unknown"  # "vllm" | "llama.cpp" | "ollama" | "openai-compatible" | "none"
    context_window: int = 8192
    token_mode: str = "unlimited"
    effective_max_tokens: int | None = None  # None means unlimited / server default
    chunk_size: int = 1500
    chunk_overlap: int = 200
    primary_reachable: bool = False
    fallback_reachable: bool = False
    fallback_endpoints: list[dict[str, Any]] = field(default_factory=list)
    last_probe_error: str = ""
    last_probed_at: str = ""
    adaptations: list[AdaptationRecord] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["effective_max_tokens_label"] = (
            "unlimited" if self.effective_max_tokens is None else str(self.effective_max_tokens)
        )
        return payload


class DynamicLLMAdapter:
    """Auto-adapting OpenAI-compatible LLM client with full change audit logging."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._lock = threading.Lock()
        self.profile = ActiveLLMProfile(
            active_base_url=settings.llm_base_url.rstrip("/"),
            active_model=settings.llm_model,
            token_mode=settings.llm_token_mode.lower(),
            context_window=settings.llm_context_window or 8192,
            chunk_size=settings.chunk_size or 1500,
            chunk_overlap=settings.chunk_overlap or 200,
        )
        self._last_probe_ts = 0.0
        self._down_until: dict[str, float] = {}

    def _record_adaptation(
        self,
        parameter: str,
        previous_value: Any,
        new_value: Any,
        reason: str,
    ) -> None:
        prev_str = "unlimited" if previous_value is None else str(previous_value)
        new_str = "unlimited" if new_value is None else str(new_value)
        if prev_str == new_str:
            return
        rec = AdaptationRecord(
            timestamp=datetime.now(timezone.utc).isoformat(),
            parameter=parameter,
            previous_value=prev_str,
            new_value=new_str,
            reason=reason,
        )
        self.profile.adaptations.insert(0, rec)
        self.profile.adaptations = self.profile.adaptations[:100]
        LLM_ADAPTATIONS.labels(parameter=parameter).inc()
        log_event(
            "llm.adapted",
            level="INFO",
            parameter=parameter,
            previous_value=prev_str,
            new_value=new_str,
            reason=reason,
            active_base_url=self.profile.active_base_url,
            active_model=self.profile.active_model,
        )

    def probe(self, force: bool = False, probe_timeout: float = 2.5) -> ActiveLLMProfile:
        """Probe primary and fallback LLM endpoints and dynamically tune settings."""
        with self._lock:
            now = time.monotonic()
            if not force and self._last_probe_ts > 0 and (now - self._last_probe_ts) < 30.0:
                return self.profile

            old_url = self.profile.active_base_url
            old_model = self.profile.active_model
            old_ctx = self.profile.context_window
            old_max_tok = self.profile.effective_max_tokens
            old_chunk = self.profile.chunk_size
            old_overlap = self.profile.chunk_overlap

            primary_url = self.settings.llm_base_url.rstrip("/")
            api_key = self.settings.llm_api_key

            chosen_url = ""
            chosen_model = self.settings.llm_model
            backend = "none"
            detected_ctx = 0
            primary_ok = False
            fallback_ok = False
            fallback_endpoints: list[dict[str, Any]] = []
            error_msg = ""

            # 1. Probe primary endpoint
            ok, models, ctx, detected_backend, err = _probe_endpoint(
                primary_url, self.settings.llm_model, api_key, probe_timeout
            )
            if ok:
                primary_ok = True
                chosen_url = primary_url
                backend = detected_backend
                detected_ctx = ctx
                chosen_model = _pick_model(self.settings.llm_model, models)
                self.profile.status = "online"
            else:
                error_msg = f"Primary ({primary_url}) unreachable: {err}"

            # 2. Probe ordered fallback chain (supports multi-endpoint failover)
            for fb_url, fb_pref_model in self.settings.llm_fallback_chain:
                ok_fb, models_fb, ctx_fb, backend_fb, err_fb = _probe_endpoint(
                    fb_url, fb_pref_model, "", probe_timeout
                )
                picked_fb = _pick_model(fb_pref_model, models_fb) if ok_fb else fb_pref_model
                fallback_endpoints.append(
                    {
                        "base_url": fb_url,
                        "model": picked_fb,
                        "reachable": ok_fb,
                        "backend": backend_fb if ok_fb else "none",
                        "context_window": ctx_fb if ok_fb else 0,
                        "models": models_fb,
                        "error": "" if ok_fb else err_fb,
                    }
                )
                if ok_fb:
                    fallback_ok = True
                    if not chosen_url:
                        chosen_url = fb_url
                        backend = backend_fb
                        detected_ctx = ctx_fb
                        chosen_model = picked_fb
                        self.profile.status = "fallback"
                elif not chosen_url:
                    error_msg = f"{error_msg}; Fallback ({fb_url}) unreachable: {err_fb}"

            self.profile.fallback_endpoints = fallback_endpoints

            if not chosen_url:
                self.profile.status = "offline"
                self.profile.primary_reachable = False
                self.profile.fallback_reachable = False
                self.profile.last_probe_error = error_msg
                self.profile.last_probed_at = datetime.now(timezone.utc).isoformat()
                self._record_adaptation(
                    "status",
                    "online" if old_url else "unprobed",
                    "offline",
                    f"No LLM endpoints reachable; deterministic catalog fallback active ({error_msg})",
                )
                self._last_probe_ts = now
                return self.profile

            # 3. Compute optimal context window, max_tokens, and chunking
            effective_ctx = self.settings.llm_context_window or detected_ctx or _infer_context_window(chosen_model)
            token_mode = self.settings.llm_token_mode.strip().lower()
            if token_mode == "unlimited":
                effective_max_tokens: int | None = None
                tok_reason = (
                    f"LLM_TOKEN_MODE=unlimited configured; omitting artificial max_tokens cap "
                    f"so {chosen_model} can use its full {effective_ctx}-token context."
                )
            elif token_mode == "fixed" and self.settings.llm_max_tokens > 0:
                effective_max_tokens = min(self.settings.llm_max_tokens, max(256, effective_ctx // 2))
                tok_reason = (
                    f"LLM_TOKEN_MODE=fixed capped to {effective_max_tokens} within {effective_ctx} context."
                )
            else:
                # auto mode: scale output cap proportionally to context window
                if effective_ctx >= 32768:
                    effective_max_tokens = None  # unlimited for large-context models
                    tok_reason = f"Auto mode detected large context ({effective_ctx}); removing output cap."
                elif effective_ctx >= 16384:
                    effective_max_tokens = 4096
                    tok_reason = f"Auto mode tuned max_tokens=4096 for {effective_ctx}-token window."
                else:
                    effective_max_tokens = 2048
                    tok_reason = f"Auto mode tuned max_tokens=2048 for {effective_ctx}-token window."

            if self.settings.chunk_size > 0:
                chunk_size = self.settings.chunk_size
            elif effective_ctx >= 32768:
                chunk_size = 2400
            elif effective_ctx >= 16384:
                chunk_size = 1500
            else:
                chunk_size = 900

            if self.settings.chunk_overlap > 0:
                chunk_overlap = self.settings.chunk_overlap
            else:
                chunk_overlap = max(120, int(chunk_size * 0.14))

            # 4. Update profile and log every change explicitly
            self.profile.active_base_url = chosen_url
            self.profile.active_model = chosen_model
            self.profile.detected_backend = backend
            self.profile.context_window = effective_ctx
            self.profile.token_mode = token_mode
            self.profile.effective_max_tokens = effective_max_tokens
            self.profile.chunk_size = chunk_size
            self.profile.chunk_overlap = chunk_overlap
            self.profile.primary_reachable = primary_ok
            self.profile.fallback_reachable = fallback_ok
            self.profile.last_probe_error = error_msg
            self.profile.last_probed_at = datetime.now(timezone.utc).isoformat()
            self._last_probe_ts = now

            if chosen_url != old_url:
                reason = (
                    f"Switched to fallback {backend} endpoint because primary was offline ({error_msg})"
                    if fallback_ok
                    else f"Connected to primary {backend} endpoint"
                )
                self._record_adaptation("active_base_url", old_url, chosen_url, reason)
            if chosen_model != old_model:
                self._record_adaptation(
                    "active_model",
                    old_model,
                    chosen_model,
                    f"Selected available model reported by {chosen_url}",
                )
            if effective_ctx != old_ctx:
                self._record_adaptation(
                    "context_window",
                    old_ctx,
                    effective_ctx,
                    f"Detected/inferred context window for {chosen_model} on {backend}",
                )
            if effective_max_tokens != old_max_tok:
                self._record_adaptation(
                    "effective_max_tokens",
                    old_max_tok,
                    effective_max_tokens,
                    tok_reason,
                )
            if chunk_size != old_chunk:
                self._record_adaptation(
                    "chunk_size",
                    old_chunk,
                    chunk_size,
                    f"Adaptive chunking sized for {effective_ctx}-token context window",
                )
            if chunk_overlap != old_overlap:
                self._record_adaptation(
                    "chunk_overlap",
                    old_overlap,
                    chunk_overlap,
                    "Overlap scaled to ~14% of chunk_size to preserve context boundaries",
                )

            return self.profile

    def override_config(
        self,
        base_url: str | None = None,
        model: str | None = None,
        token_mode: str | None = None,
        max_tokens: int | None = None,
        context_window: int | None = None,
        chunk_size: int | None = None,
        chunk_overlap: int | None = None,
    ) -> ActiveLLMProfile:
        """Dynamically reconfigure endpoint/model/mode at runtime and re-probe."""
        if base_url is not None:
            self.settings.llm_base_url = base_url.strip()
        if model is not None:
            self.settings.llm_model = model.strip()
        if token_mode is not None:
            self.settings.llm_token_mode = token_mode.strip().lower()
        if max_tokens is not None:
            self.settings.llm_max_tokens = max(0, int(max_tokens))
        if context_window is not None:
            self.settings.llm_context_window = max(0, int(context_window))
        if chunk_size is not None:
            self.settings.chunk_size = max(0, int(chunk_size))
        if chunk_overlap is not None:
            self.settings.chunk_overlap = max(0, int(chunk_overlap))
        return self.probe(force=True)

    def _candidate_targets(self) -> list[tuple[str, str, str, str, str]]:
        prof = self.probe(force=False)
        primary_url = self.settings.llm_base_url.rstrip("/")
        ordered: list[tuple[str, str, str, str, str]] = []
        seen: set[tuple[str, str]] = set()
        now = time.monotonic()

        def _add(url: str, model: str, backend: str, key: str, tier: str) -> None:
            clean_url = url.rstrip("/")
            if not clean_url or not model or (clean_url, model) in seen:
                return
            seen.add((clean_url, model))
            ordered.append((clean_url, model, backend, key, tier))

        if prof.status != "offline" and prof.active_base_url:
            active_key = self.settings.llm_api_key if prof.active_base_url == primary_url else ""
            active_tier = "primary" if prof.active_base_url == primary_url else "fallback"
            _add(prof.active_base_url, prof.active_model, prof.detected_backend, active_key, active_tier)

        if prof.primary_reachable:
            _add(primary_url, self.settings.llm_model, "primary", self.settings.llm_api_key, "primary")

        for ep in prof.fallback_endpoints:
            if ep.get("reachable") and ep.get("base_url") and ep.get("model"):
                _add(
                    ep["base_url"],
                    ep["model"],
                    ep.get("backend") or "fallback",
                    "",
                    "fallback",
                )

        healthy = [c for c in ordered if now >= self._down_until.get(c[0], 0.0)]
        return healthy if healthy else ordered

    def complete(self, system_prompt: str, user_prompt: str, temperature: float | None = None) -> str | None:
        """Send chat completion with ordered multi-endpoint failover; return None if offline."""
        prof = self.probe(force=False)
        candidates = self._candidate_targets()
        if not candidates:
            return None

        effort = (self.settings.llm_reasoning_effort or "").strip()
        temp = self.settings.llm_temperature if temperature is None else temperature

        for idx, (base_url, model, backend, api_key, tier) in enumerate(candidates):
            url = f"{base_url}/chat/completions"
            headers = {"Content-Type": "application/json"}
            if api_key:
                headers["Authorization"] = f"Bearer {api_key}"

            body: dict[str, Any] = {
                "model": model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                "temperature": temp,
            }
            if effort:
                body["reasoning_effort"] = effort
            if prof.effective_max_tokens is not None:
                body["max_tokens"] = prof.effective_max_tokens

            try:
                with httpx.Client(timeout=self.settings.llm_timeout) as client:
                    resp = client.post(url, headers=headers, json=body)
                    resp.raise_for_status()
                    data = resp.json()
                    choices = data.get("choices") or []
                    text = (
                        str((choices[0].get("message") or {}).get("content", "")).strip()
                        if choices
                        else ""
                    )
                    if text:
                        self._down_until.pop(base_url, None)
                        if idx > 0:
                            old_url = self.profile.active_base_url
                            old_model = self.profile.active_model
                            self.profile.active_base_url = base_url
                            self.profile.active_model = model
                            self.profile.detected_backend = backend
                            self.profile.status = "online" if tier == "primary" else "fallback"
                            self._record_adaptation(
                                "active_base_url",
                                old_url,
                                base_url,
                                f"Mid-request failover switched to {tier} endpoint ({model}).",
                            )
                            self._record_adaptation(
                                "active_model",
                                old_model,
                                model,
                                f"Active model updated by mid-request failover to {base_url}.",
                            )
                        return text
                    log_event(
                        "llm.empty_completion",
                        level="WARNING",
                        endpoint=url,
                        model=model,
                    )
            except Exception as exc:
                log_event(
                    "llm.completion_failed",
                    level="WARNING",
                    endpoint=url,
                    model=model,
                    error=str(exc),
                )

            self._down_until[base_url] = time.monotonic() + 60.0
            if idx + 1 < len(candidates):
                log_event(
                    "llm.failover_attempt",
                    level="WARNING",
                    failed_endpoint=base_url,
                    failed_model=model,
                    next_endpoint=candidates[idx + 1][0],
                    next_model=candidates[idx + 1][1],
                )
        return None


def _probe_endpoint(
    base_url: str,
    preferred_model: str,
    api_key: str,
    timeout: float,
) -> tuple[bool, list[str], int, str, str]:
    if not base_url:
        return False, [], 0, "none", "empty URL"
    headers: dict[str, str] = {}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    root_url = base_url[:-3] if base_url.endswith("/v1") else base_url
    try:
        with httpx.Client(timeout=timeout) as client:
            resp = client.get(f"{base_url}/models", headers=headers)
            resp.raise_for_status()
            payload = resp.json()
            models: list[str] = []
            max_model_len = 0
            entries = payload.get("data") or payload.get("models") or []
            for item in entries:
                mid = str(item.get("id") or item.get("name") or "").strip()
                if mid:
                    models.append(mid)
                for key in ("max_model_len", "context_length", "n_ctx"):
                    val = item.get(key)
                    if isinstance(val, int) and val > max_model_len:
                        max_model_len = val
                meta = item.get("meta")
                if isinstance(meta, dict):
                    for key in ("n_ctx", "n_ctx_train", "context_length"):
                        val = meta.get(key)
                        if isinstance(val, int) and val > max_model_len:
                            max_model_len = val

            backend = _detect_backend(root_url, client, payload)
            selected = _pick_model(preferred_model, models)
            if backend == "ollama" and selected and max_model_len == 0:
                max_model_len = _query_ollama_context(root_url, selected, client)

            return True, models, max_model_len, backend, ""
    except Exception as exc:
        return False, [], 0, "none", str(exc)


def _detect_backend(root_url: str, client: httpx.Client, models_payload: dict[str, Any]) -> str:
    raw = str(models_payload).lower()
    if "vllm" in raw:
        return "vllm"
    if "llamacpp" in raw or "llama.cpp" in raw or "gguf" in raw:
        return "llama.cpp"
    try:
        r = client.get(f"{root_url}/api/tags")
        if r.status_code == 200 and "models" in r.json():
            return "ollama"
    except Exception:
        pass
    return "openai-compatible"


def _query_ollama_context(root_url: str, model: str, client: httpx.Client) -> int:
    try:
        r = client.post(f"{root_url}/api/show", json={"name": model})
        if r.status_code == 200:
            info = r.json().get("model_info") or {}
            for k, v in info.items():
                if k.endswith(".context_length") and isinstance(v, int) and v > 0:
                    return v
    except Exception:
        pass
    return 0


def _pick_model(preferred: str, available: list[str]) -> str:
    if not available:
        return preferred
    # Prefer exact match, then case-insensitive substring, then first non-embedding model
    if preferred in available:
        return preferred
    pref_low = preferred.lower()
    for m in available:
        if pref_low and pref_low in m.lower():
            return m
    chat_models = [m for m in available if "embed" not in m.lower()]
    return chat_models[0] if chat_models else available[0]


def _infer_context_window(model: str) -> int:
    low = model.lower()
    if "inkling" in low:
        return 655360
    if any(k in low for k in ("gemma-4", "gemma4", "qwen3.6")):
        return 262144
    if "gpt-oss" in low:
        return 131072
    if any(k in low for k in ("qwen38", "qwen3.8", "mistral", "mixtral", "deepseek")):
        return 16384
    if any(k in low for k in ("qwen2.5", "llama-3.1", "llama3.1")):
        return 32768
    return 8192

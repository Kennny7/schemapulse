"""Embedding generator supporting Ollama, OpenAI-compatible endpoints, and deterministic hash fallback."""

from __future__ import annotations

import hashlib
import math
import re

import httpx

from schemapulse.config import Settings
from schemapulse.logging_setup import log_event

_TOKEN_RE = re.compile(r"[a-z0-9_]+")


class EmbeddingService:
    """Produces fixed-dimension L2-normalized vectors for semantic schema indexing."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.dim = settings.embedding_dim
        self.last_provider_used = "uninitialized"

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        provider = self.settings.embedding_provider.strip().lower()
        if provider == "ollama":
            vecs = self._embed_ollama(texts)
            if vecs is not None:
                self.last_provider_used = f"ollama:{self.settings.embedding_model}"
                return vecs
        elif provider == "openai":
            vecs = self._embed_openai(texts)
            if vecs is not None:
                self.last_provider_used = f"openai:{self.settings.embedding_model}"
                return vecs

        # Deterministic local fallback so CI, zero-Docker demos, and offline runs always succeed.
        if self.last_provider_used != "hash-fallback":
            log_event(
                "embedding.fallback",
                level="INFO",
                configured_provider=provider,
                active_provider="hash-fallback",
                dim=self.dim,
                reason="Configured embedding endpoint unavailable or hash provider selected.",
            )
        self.last_provider_used = "hash-fallback"
        return [self._hash_embed(t) for t in texts]

    def _embed_ollama(self, texts: list[str]) -> list[list[float]] | None:
        base = self.settings.embedding_base_url.rstrip("/")
        try:
            with httpx.Client(timeout=15.0) as client:
                resp = client.post(
                    f"{base}/api/embed",
                    json={"model": self.settings.embedding_model, "input": texts},
                )
                if resp.status_code == 200:
                    embs = resp.json().get("embeddings") or []
                    if len(embs) == len(texts):
                        return [self._fit_dim(v) for v in embs]
        except Exception:
            return None
        return None

    def _embed_openai(self, texts: list[str]) -> list[list[float]] | None:
        base = self.settings.embedding_base_url.rstrip("/")
        headers = {"Content-Type": "application/json"}
        if self.settings.embedding_api_key:
            headers["Authorization"] = f"Bearer {self.settings.embedding_api_key}"
        try:
            with httpx.Client(timeout=15.0) as client:
                resp = client.post(
                    f"{base}/embeddings",
                    headers=headers,
                    json={"model": self.settings.embedding_model, "input": texts},
                )
                if resp.status_code == 200:
                    data = sorted(resp.json().get("data", []), key=lambda x: x.get("index", 0))
                    if len(data) == len(texts):
                        return [self._fit_dim(d["embedding"]) for d in data]
        except Exception:
            return None
        return None

    def _fit_dim(self, vec: list[float]) -> list[float]:
        if len(vec) > self.dim:
            trimmed = vec[: self.dim]
        elif len(vec) < self.dim:
            trimmed = list(vec) + [0.0] * (self.dim - len(vec))
        else:
            trimmed = list(vec)
        norm = math.sqrt(sum(x * x for x in trimmed)) or 1.0
        return [x / norm for x in trimmed]

    def _hash_embed(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        low = text.lower()
        tokens = _TOKEN_RE.findall(low)
        # Include sub-tokens split on underscore so cryptic names match plain words too.
        expanded: list[str] = []
        for tok in tokens:
            expanded.append(tok)
            if "_" in tok:
                expanded.extend(part for part in tok.split("_") if len(part) >= 2)
        for tok in expanded:
            digest = hashlib.sha256(tok.encode("utf-8")).digest()
            idx = int.from_bytes(digest[:4], "big") % self.dim
            sign = 1.0 if digest[4] % 2 == 0 else -1.0
            vec[idx] += sign
        norm = math.sqrt(sum(x * x for x in vec)) or 1.0
        return [x / norm for x in vec]

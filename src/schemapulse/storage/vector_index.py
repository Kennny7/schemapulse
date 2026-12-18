"""Milvus Standalone semantic data-dictionary index with persisted local numpy cosine fallback."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

import numpy as np

from schemapulse.config import Settings
from schemapulse.logging_setup import log_event
from schemapulse.storage.embeddings import EmbeddingService


class DictionaryVectorIndex:
    """Indexes plain-English table/column catalog definitions for semantic schema lookup."""

    def __init__(self, settings: Settings, embedder: EmbeddingService) -> None:
        self.settings = settings
        self.embedder = embedder
        self.collection_name = settings.milvus_collection
        self.dim = settings.embedding_dim
        self.mode = "local-cosine"
        self._lock = threading.Lock()
        self._local_path = Path(settings.local_object_dir) / "dictionary_vectors.json"
        self._docs: list[dict[str, Any]] = []
        self._vectors: np.ndarray | None = None
        self._milvus: Any = None
        self._load_local()

        if settings.should_init_milvus:
            self._connect_milvus()

    def _connect_milvus(self) -> None:
        try:
            from pymilvus import CollectionSchema, DataType, FieldSchema, MilvusClient

            client = MilvusClient(uri=f"http://{self.settings.milvus_host}:{self.settings.milvus_port}")
            if not client.has_collection(self.collection_name):
                fields = [
                    FieldSchema(name="entry_id", dtype=DataType.VARCHAR, is_primary=True, max_length=256),
                    FieldSchema(name="source_name", dtype=DataType.VARCHAR, max_length=64),
                    FieldSchema(name="table_name", dtype=DataType.VARCHAR, max_length=128),
                    FieldSchema(name="object_type", dtype=DataType.VARCHAR, max_length=32),
                    FieldSchema(name="summary", dtype=DataType.VARCHAR, max_length=2048),
                    FieldSchema(name="vector", dtype=DataType.FLOAT_VECTOR, dim=self.dim),
                ]
                schema = CollectionSchema(fields=fields, description="SchemaPulse semantic data dictionary")
                index_params = client.prepare_index_params()
                index_params.add_index(
                    field_name="vector",
                    index_type="HNSW",
                    metric_type="COSINE",
                    params={"M": 16, "efConstruction": 64},
                )
                client.create_collection(
                    collection_name=self.collection_name,
                    schema=schema,
                    index_params=index_params,
                )
            self._milvus = client
            self.mode = "milvus"
            log_event(
                "storage.milvus_connected",
                host=self.settings.milvus_host,
                port=self.settings.milvus_port,
                collection=self.collection_name,
            )
        except Exception as exc:
            log_event("storage.milvus_fallback", level="WARNING", error=str(exc), fallback="local-cosine")
            self._milvus = None
            self.mode = "local-cosine"

    def upsert_entries(self, entries: list[dict[str, Any]]) -> int:
        if not entries:
            return 0
        texts = [str(e["embed_text"]) for e in entries]
        vectors = self.embedder.embed(texts)

        if self._milvus is not None:
            try:
                rows = [
                    {
                        "entry_id": str(e["entry_id"])[:256],
                        "source_name": str(e["source_name"])[:64],
                        "table_name": str(e["table_name"])[:128],
                        "object_type": str(e["object_type"])[:32],
                        "summary": str(e["summary"])[:2000],
                        "vector": v,
                    }
                    for e, v in zip(entries, vectors, strict=True)
                ]
                self._milvus.upsert(collection_name=self.collection_name, data=rows)
                try:
                    self._milvus.flush(self.collection_name)
                except Exception:
                    pass
            except Exception as exc:
                log_event("storage.milvus_upsert_failed", level="WARNING", error=str(exc))

        with self._lock:
            by_id = {d["entry_id"]: (d, i) for i, d in enumerate(self._docs)}
            existing_vecs = self._vectors.tolist() if self._vectors is not None else []
            for e, v in zip(entries, vectors, strict=True):
                meta = {
                    "entry_id": e["entry_id"],
                    "source_name": e["source_name"],
                    "table_name": e["table_name"],
                    "object_type": e["object_type"],
                    "summary": e["summary"],
                }
                if e["entry_id"] in by_id:
                    idx = by_id[e["entry_id"]][1]
                    self._docs[idx] = meta
                    existing_vecs[idx] = v
                else:
                    self._docs.append(meta)
                    existing_vecs.append(v)
            self._vectors = np.array(existing_vecs, dtype=np.float32) if existing_vecs else None
            self._save_local(existing_vecs)
        return len(entries)

    def search(self, query: str, top_k: int = 6) -> list[dict[str, Any]]:
        if not query.strip():
            return []
        q_vec = self.embedder.embed([query])[0]

        if self._milvus is not None:
            try:
                res = self._milvus.search(
                    collection_name=self.collection_name,
                    data=[q_vec],
                    limit=top_k,
                    output_fields=["entry_id", "source_name", "table_name", "object_type", "summary"],
                )
                hits = []
                for hit in (res[0] if res else []):
                    ent = hit.get("entity") or {}
                    hits.append(
                        {
                            "entry_id": ent.get("entry_id") or hit.get("id"),
                            "source_name": ent.get("source_name", ""),
                            "table_name": ent.get("table_name", ""),
                            "object_type": ent.get("object_type", ""),
                            "summary": ent.get("summary", ""),
                            "score": round(float(hit.get("distance", 0.0)), 4),
                        }
                    )
                if hits:
                    return hits
            except Exception as exc:
                log_event("storage.milvus_search_failed", level="WARNING", error=str(exc))

        with self._lock:
            if not self._docs or self._vectors is None or len(self._docs) == 0:
                return []
            q = np.array(q_vec, dtype=np.float32)
            norms = np.linalg.norm(self._vectors, axis=1) * (np.linalg.norm(q) or 1.0)
            norms = np.where(norms == 0, 1.0, norms)
            scores = (self._vectors @ q) / norms
            top_idx = np.argsort(scores)[::-1][:top_k]
            return [
                {
                    **self._docs[int(i)],
                    "score": round(float(scores[int(i)]), 4),
                }
                for i in top_idx
            ]

    def _save_local(self, vecs: list[list[float]]) -> None:
        self._local_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"docs": self._docs, "vectors": vecs}
        self._local_path.write_text(json.dumps(payload), encoding="utf-8")

    def _load_local(self) -> None:
        if not self._local_path.exists():
            return
        try:
            payload = json.loads(self._local_path.read_text(encoding="utf-8"))
            self._docs = payload.get("docs", [])
            raw_vecs = payload.get("vectors", [])
            if raw_vecs:
                arr = np.array(raw_vecs, dtype=np.float32)
                if arr.shape[1] == self.dim:
                    self._vectors = arr
                else:
                    self._docs = []
        except Exception:
            self._docs = []
            self._vectors = None

    def health(self) -> dict[str, Any]:
        local_count = len(self._docs)
        count = local_count
        if self._milvus is not None:
            try:
                stats = self._milvus.get_collection_stats(self.collection_name)
                count = max(local_count, int(stats.get("row_count", local_count)))
            except Exception:
                pass
        return {
            "mode": self.mode,
            "collection": self.collection_name,
            "indexed_entries": count,
            "embedding_provider": self.embedder.last_provider_used,
            "dimension": self.dim,
        }

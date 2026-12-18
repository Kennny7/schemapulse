"""Application runtime container wiring all SchemaPulse subsystems."""

from __future__ import annotations

from dataclasses import dataclass

from schemapulse.config import Settings, get_settings
from schemapulse.core.catalog_graph import CatalogService
from schemapulse.core.health_monitor import HealthMonitor
from schemapulse.core.migration_manager import MigrationManager
from schemapulse.core.profiler import SchemaProfiler
from schemapulse.core.sandbox import SafeSQLSandbox
from schemapulse.core.tenant_manager import TenantManager
from schemapulse.ingestion.maritime_loader import seed_demo_data
from schemapulse.llm.adapter import DynamicLLMAdapter
from schemapulse.logging_setup import configure_logging, log_event
from schemapulse.storage.cache import SchemaCache
from schemapulse.storage.database import DatabaseManager
from schemapulse.storage.embeddings import EmbeddingService
from schemapulse.storage.object_store import ObjectStore
from schemapulse.storage.vector_index import DictionaryVectorIndex
from schemapulse.telemetry import LangfuseTracer


@dataclass
class SchemaPulseRuntime:
    """Holds singleton service instances for API and CLI usage."""

    settings: Settings
    db: DatabaseManager
    embedder: EmbeddingService
    object_store: ObjectStore
    cache: SchemaCache
    vector_index: DictionaryVectorIndex
    llm: DynamicLLMAdapter
    tracer: LangfuseTracer
    profiler: SchemaProfiler
    catalog: CatalogService
    tenants: TenantManager
    health_monitor: HealthMonitor
    migrations: MigrationManager
    sandbox: SafeSQLSandbox


def build_runtime(settings: Settings | None = None, auto_seed: bool = True, probe_llm: bool = True) -> SchemaPulseRuntime:
    cfg = settings or get_settings()
    cfg.ensure_local_dirs()
    configure_logging(
        level=cfg.log_level,
        log_file_path=cfg.log_file_path,
        logstash_http_url=cfg.logstash_http_url,
    )

    db = DatabaseManager(cfg)
    embedder = EmbeddingService(cfg)
    object_store = ObjectStore(cfg)
    cache = SchemaCache(cfg)
    vector_index = DictionaryVectorIndex(cfg, embedder)
    llm = DynamicLLMAdapter(cfg)
    tracer = LangfuseTracer(cfg)
    profiler = SchemaProfiler(db, vector_index)
    catalog = CatalogService(db, profiler, llm, vector_index, object_store, cache, tracer)
    tenants = TenantManager(db, cache)
    health_monitor = HealthMonitor(cfg, db)
    migrations = MigrationManager(cfg, db, object_store)
    sandbox = SafeSQLSandbox(cfg, db)

    if probe_llm:
        llm.probe(force=True)

    if auto_seed:
        seed_demo_data(cfg, db, embedder, object_store, force_download=False)
        if not catalog.list_catalog() or vector_index.health().get("indexed_entries", 0) == 0:
            catalog.run_discovery(use_llm=False)

    log_event(
        "runtime.ready",
        version="0.1.0",
        backend_mode=cfg.schemapulse_backend_mode,
        db_mode=db.mode,
        vector_mode=vector_index.mode,
        cache_mode=cache.mode,
        object_store_mode=object_store.mode,
    )
    return SchemaPulseRuntime(
        settings=cfg,
        db=db,
        embedder=embedder,
        object_store=object_store,
        cache=cache,
        vector_index=vector_index,
        llm=llm,
        tracer=tracer,
        profiler=profiler,
        catalog=catalog,
        tenants=tenants,
        health_monitor=health_monitor,
        migrations=migrations,
        sandbox=sandbox,
    )

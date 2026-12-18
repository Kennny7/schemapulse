-- SchemaPulse PostgreSQL 16 + pgvector + pg_stat_statements bootstrap script
-- Idempotent: safe to run repeatedly on container initialization.

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_stat_statements;

-- Dedicated least-privilege read-only role for introspection and SQL sandbox
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'schemapulse_ro') THEN
        CREATE ROLE schemapulse_ro LOGIN PASSWORD 'schemapulse_ro_pw';
    END IF;
END
$$;

-- Control-plane tables
CREATE TABLE IF NOT EXISTS tenant_registry (
    tenant_id VARCHAR(64) PRIMARY KEY,
    tenant_name VARCHAR(160) NOT NULL,
    isolation_mode VARCHAR(32) NOT NULL DEFAULT 'rls',
    schema_name VARCHAR(64),
    status VARCHAR(32) NOT NULL DEFAULT 'active',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS users (
    user_id VARCHAR(64) PRIMARY KEY,
    email VARCHAR(255) NOT NULL UNIQUE,
    full_name VARCHAR(160) NOT NULL,
    password_hash VARCHAR(255) NOT NULL,
    role VARCHAR(32) NOT NULL DEFAULT 'viewer',
    tenant_id VARCHAR(64) NOT NULL DEFAULT 'acme_maritime',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS schema_catalog_entries (
    entry_id VARCHAR(256) PRIMARY KEY,
    source_name VARCHAR(64) NOT NULL,
    schema_name VARCHAR(64) NOT NULL,
    table_name VARCHAR(128) NOT NULL,
    column_name VARCHAR(128),
    object_type VARCHAR(32) NOT NULL,
    data_type VARCHAR(128),
    is_cryptic BOOLEAN NOT NULL DEFAULT FALSE,
    cryptic_score DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    plain_description TEXT NOT NULL DEFAULT '',
    business_aliases_json TEXT NOT NULL DEFAULT '[]',
    profile_json TEXT NOT NULL DEFAULT '{}',
    sensitive_flag BOOLEAN NOT NULL DEFAULT FALSE,
    tenant_column VARCHAR(128),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS migration_history (
    migration_id VARCHAR(64) PRIMARY KEY,
    title VARCHAR(255) NOT NULL,
    target_table VARCHAR(128) NOT NULL,
    ddl_sql TEXT NOT NULL,
    risk_level VARCHAR(32) NOT NULL,
    plan_json TEXT NOT NULL DEFAULT '{}',
    status VARCHAR(32) NOT NULL,
    executed_by VARCHAR(160) NOT NULL DEFAULT 'system',
    duration_ms DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS sandbox_audit_logs (
    audit_id VARCHAR(64) PRIMARY KEY,
    tenant_id VARCHAR(64) NOT NULL,
    original_sql TEXT NOT NULL,
    rewritten_sql TEXT,
    decision VARCHAR(32) NOT NULL,
    reason TEXT NOT NULL,
    explain_cost DOUBLE PRECISION,
    row_count INTEGER,
    latency_ms DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS tuning_events (
    event_id VARCHAR(64) PRIMARY KEY,
    component VARCHAR(64) NOT NULL,
    parameter_name VARCHAR(128) NOT NULL,
    previous_value TEXT,
    new_value TEXT NOT NULL,
    reason TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Realistic enterprise legacy + modern maritime demo tables
CREATE TABLE IF NOT EXISTS ref_ctry_iso_lkup (
    iso2_cd VARCHAR(8) PRIMARY KEY,
    iso3_cd VARCHAR(8) NOT NULL,
    ctry_nm VARCHAR(160) NOT NULL,
    rgn_nm VARCHAR(128),
    inc_lvl_cd VARCHAR(64),
    cap_city_nm VARCHAR(128),
    lat_num DOUBLE PRECISION,
    lon_num DOUBLE PRECISION
);

CREATE TABLE IF NOT EXISTS lrit_ddp_regular_mst (
    mst_cd VARCHAR(64) PRIMARY KEY,
    prt_nm VARCHAR(200) NOT NULL,
    iso_ctry_id VARCHAR(8) REFERENCES ref_ctry_iso_lkup(iso2_cd),
    rgn_txt VARCHAR(160),
    lat_dec DOUBLE PRECISION,
    lon_dec DOUBLE PRECISION,
    hbr_sz_cd VARCHAR(32),
    ch_dpth_m DOUBLE PRECISION,
    stat_flg VARCHAR(16) NOT NULL DEFAULT 'ACT',
    tenant_id VARCHAR(64) NOT NULL,
    crtd_dt TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS portal_coastal_request (
    req_id VARCHAR(64) PRIMARY KEY,
    tenant_id VARCHAR(64) NOT NULL,
    vessel_imo VARCHAR(32) NOT NULL,
    vessel_nm VARCHAR(160) NOT NULL,
    dest_mst_cd VARCHAR(64) NOT NULL REFERENCES lrit_ddp_regular_mst(mst_cd),
    req_status_cd VARCHAR(32) NOT NULL,
    cargo_mt DOUBLE PRECISION NOT NULL,
    priority_lvl VARCHAR(16) NOT NULL DEFAULT 'STD',
    clearance_notes TEXT,
    submitted_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    clearance_dt TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS txn_frt_inv_hdr (
    inv_id VARCHAR(64) PRIMARY KEY,
    tenant_id VARCHAR(64) NOT NULL,
    req_id VARCHAR(64) NOT NULL REFERENCES portal_coastal_request(req_id),
    inv_amt_usd DOUBLE PRECISION NOT NULL,
    pay_stat_cd VARCHAR(32) NOT NULL,
    due_dt DATE,
    settled_dt DATE,
    tax_ref_no VARCHAR(64)
);

-- AI Workload tables (embeddings + chat/thinking traces protected by RLS)
CREATE TABLE IF NOT EXISTS ai_doc_embeddings (
    doc_id VARCHAR(128) PRIMARY KEY,
    tenant_id VARCHAR(64) NOT NULL,
    source_table VARCHAR(128) NOT NULL,
    content TEXT NOT NULL,
    metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    embedding vector(768) NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS ai_chat_traces (
    trace_id VARCHAR(64) PRIMARY KEY,
    tenant_id VARCHAR(64) NOT NULL,
    user_query TEXT NOT NULL,
    generated_sql TEXT,
    thinking_trace TEXT,
    grounding_status VARCHAR(32) NOT NULL DEFAULT 'grounded',
    latency_ms DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Indexes including pgvector HNSW index for health monitoring and ef_search tuning
CREATE INDEX IF NOT EXISTS idx_lrit_tenant_ctry ON lrit_ddp_regular_mst (tenant_id, iso_ctry_id);
CREATE INDEX IF NOT EXISTS idx_coastal_tenant_status ON portal_coastal_request (tenant_id, req_status_cd);
CREATE INDEX IF NOT EXISTS idx_coastal_dest ON portal_coastal_request (dest_mst_cd);
CREATE INDEX IF NOT EXISTS idx_inv_tenant_status ON txn_frt_inv_hdr (tenant_id, pay_stat_cd);
CREATE INDEX IF NOT EXISTS idx_ai_traces_tenant ON ai_chat_traces (tenant_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_ai_doc_embeddings_hnsw
    ON ai_doc_embeddings USING hnsw (embedding vector_cosine_ops)
    WITH (m = 16, ef_construction = 64);

-- Multi-tenant Row-Level Security (RLS) policies on AI and business tables
ALTER TABLE portal_coastal_request ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation_coastal ON portal_coastal_request;
CREATE POLICY tenant_isolation_coastal ON portal_coastal_request
    USING (
        current_setting('app.current_tenant', true) IS NULL
        OR current_setting('app.current_tenant', true) = ''
        OR current_setting('app.current_tenant', true) = 'ALL'
        OR tenant_id = current_setting('app.current_tenant', true)
    );

ALTER TABLE txn_frt_inv_hdr ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation_inv ON txn_frt_inv_hdr;
CREATE POLICY tenant_isolation_inv ON txn_frt_inv_hdr
    USING (
        current_setting('app.current_tenant', true) IS NULL
        OR current_setting('app.current_tenant', true) = ''
        OR current_setting('app.current_tenant', true) = 'ALL'
        OR tenant_id = current_setting('app.current_tenant', true)
    );

ALTER TABLE ai_chat_traces ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation_traces ON ai_chat_traces;
CREATE POLICY tenant_isolation_traces ON ai_chat_traces
    USING (
        current_setting('app.current_tenant', true) IS NULL
        OR current_setting('app.current_tenant', true) = ''
        OR current_setting('app.current_tenant', true) = 'ALL'
        OR tenant_id = current_setting('app.current_tenant', true)
    );

ALTER TABLE ai_doc_embeddings ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation_embeddings ON ai_doc_embeddings;
CREATE POLICY tenant_isolation_embeddings ON ai_doc_embeddings
    USING (
        current_setting('app.current_tenant', true) IS NULL
        OR current_setting('app.current_tenant', true) = ''
        OR current_setting('app.current_tenant', true) = 'ALL'
        OR tenant_id = current_setting('app.current_tenant', true)
    );

-- Grant strictly read-only privileges to schemapulse_ro (no access to users.password_hash)
GRANT USAGE ON SCHEMA public TO schemapulse_ro;
GRANT SELECT ON ref_ctry_iso_lkup, lrit_ddp_regular_mst, portal_coastal_request,
    txn_frt_inv_hdr, ai_doc_embeddings, ai_chat_traces, tenant_registry,
    schema_catalog_entries, migration_history, sandbox_audit_logs, tuning_events
    TO schemapulse_ro;

-- SchemaPulse YugabyteDB distributed SQL target schema (YSQL)
-- Provides a second production database engine for cross-DB schema introspection.

CREATE TABLE IF NOT EXISTS regional_fleet_manifest (
    manifest_id VARCHAR(64) PRIMARY KEY,
    tenant_id VARCHAR(64) NOT NULL,
    imo_code VARCHAR(32) NOT NULL,
    origin_prt_cd VARCHAR(64) NOT NULL,
    dest_prt_cd VARCHAR(64) NOT NULL,
    eta_utc TIMESTAMPTZ,
    voyage_stat_cd VARCHAR(32) NOT NULL DEFAULT 'ENROUTE'
);

CREATE TABLE IF NOT EXISTS legacy_berth_alloc_hst (
    alloc_seq_id VARCHAR(64) PRIMARY KEY,
    tenant_id VARCHAR(64) NOT NULL,
    prt_cd VARCHAR(64) NOT NULL,
    berth_no VARCHAR(32) NOT NULL,
    util_pct DOUBLE PRECISION NOT NULL,
    rec_ts TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

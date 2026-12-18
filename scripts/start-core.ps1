# Starts the SchemaPulse core Docker stack (PostgreSQL+pgvector, PgBouncer, YugabyteDB, Redis, MinIO, etcd, Milvus, API, Angular UI)
$ErrorActionPreference = "Stop"

Write-Host "Checking Docker daemon..."
docker version --format "{{.Server.Version}}" | Out-Null
if ($LASTEXITCODE -ne 0) {
    Write-Error "Docker Desktop is not running. Start Docker Desktop first, then re-run this script."
}

if (-not (Test-Path ".env")) {
    Copy-Item ".env.example" ".env"
    Write-Host "Created .env from .env.example."
}

Write-Host "Starting SchemaPulse core stack (ports 24200, 25432, 25435, 26379, 26432, 28000, 29000, 29530)..."
docker compose up -d --build

Write-Host ""
Write-Host "SchemaPulse core stack started:"
Write-Host "  Web Console (Angular):  http://localhost:24200"
Write-Host "  API Swagger Docs:       http://localhost:28000/docs"
Write-Host "  Prometheus Metrics:     http://localhost:28000/metrics"
Write-Host "  MinIO Console:          http://localhost:29001"
Write-Host "  YugabyteDB Master UI:   http://localhost:27000"
Write-Host "  Milvus Health:          http://localhost:29091/healthz"

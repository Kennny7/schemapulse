# Starts the full SchemaPulse CPU stack: Core + Prometheus + Langfuse + ELK (Elasticsearch, Logstash, Kibana)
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

$env:DOCKER_LOGSTASH_URL = "http://logstash:5000"
Write-Host "Starting SchemaPulse full stack (core + monitoring + langfuse + elk)..."
docker compose --profile full up -d --build

Write-Host ""
Write-Host "SchemaPulse full stack started:"
Write-Host "  Web Console (Angular):  http://localhost:24200"
Write-Host "  API Swagger Docs:       http://localhost:28000/docs"
Write-Host "  Prometheus UI:          http://localhost:29090"
Write-Host "  Langfuse Tracing UI:    http://localhost:23000"
Write-Host "  Kibana Log Explorer:    http://localhost:25601"
Write-Host "  MinIO Console:          http://localhost:29001"
Write-Host "  YugabyteDB Master UI:   http://localhost:27000"

# Stops all running SchemaPulse containers cleanly (preserves named data volumes)
$ErrorActionPreference = "Stop"

docker compose --profile full --profile gpu down
Write-Host "SchemaPulse containers stopped. Named data volumes were preserved."

# Deployment and Scaling Guide

## 1. Docker Compose Profiles

| Profile | Command | Services Started | Approximate RAM |
|---|---|---|---|
| `core` (default) | `.\scripts\start-core.ps1` or `docker compose up -d --build` | PostgreSQL+pgvector, PgBouncer, YugabyteDB, Redis, MinIO, etcd, Milvus, SchemaPulse API, Angular UI | ~4 to 6 GB |
| `monitoring` | `docker compose --profile monitoring up -d` | Adds Prometheus (`:29090`) | +150 MB |
| `langfuse` | `docker compose --profile langfuse up -d` | Adds Langfuse DB + Langfuse v2 (`:23000`) | +600 MB |
| `elk` | `docker compose --profile elk up -d` | Adds Elasticsearch (`:29200`), Logstash (`:25000`), Kibana (`:25601`) | +1.5 to 2 GB |
| `full` | `.\scripts\start-full.ps1` | Core + monitoring + langfuse + elk | ~7 to 9 GB |
| `gpu` | `docker compose --profile gpu up -d` | Adds self-hosted vLLM (`:28088`, requires NVIDIA Container Toolkit) | GPU VRAM |

## 2. Port Separation Table

Before assigning ports, all listening host ports and sibling service ports were checked:
- Local Postgres: `5432`, `5433`, `5434`
- `smart-committer`: `8000`
- Local Ollama: `11434`
- VeriLoop (Service #3): `13000`, `14200`, `15000`, `15044`, `15435`, `15601`, `16379`, `17000`, `18000`, `19000`–`19002`, `19091`, `19200`, `19530`
- SchemaPulse (Service #2): `23000`, `24200`, `25000`, `25044`, `25432`, `25435`, `25601`, `26379`, `26432`, `27000`, `28000`, `28088`, `29000`–`29002`, `29090`, `29091`, `29200`, `29530`

## 3. Horizontal Scaling Path

- **Stateless API Tier:** `schemapulse-api` stores catalog state in PostgreSQL/YugabyteDB, contracts in Redis, vectors in Milvus, and snapshots in MinIO. Run multiple replicas behind Nginx, Envoy, or Kubernetes Ingress.
- **Connection Pooling:** Point AI read workloads through PgBouncer (`:26432`, `POOL_MODE=transaction`) to multiplex hundreds of agent clients over 20 Postgres server connections.
- **Distributed SQL:** Move hot tenant tables to YugabyteDB (`:25435`) with multi-node RF=3 clusters in production.
- **GPU Inference:** Enable `--profile gpu` to host `vllm/vllm-openai` and set `LLM_BASE_URL=http://vllm:8000/v1` with `LLM_TOKEN_MODE=unlimited` so SchemaPulse dynamically probes `max_model_len`.

## 4. Environment Configuration Keys for Dynamic LLM Endpoints

```dotenv
LLM_BASE_URL=http://10.210.8.154:8080/v1
LLM_MODEL=Gemma-4-26B-A4B
LLM_FALLBACK_BASE_URL=http://127.0.0.1:11434/v1
LLM_FALLBACK_MODEL=qwen2.5:7b
LLM_TOKEN_MODE=unlimited
LLM_MAX_TOKENS=0
LLM_CONTEXT_WINDOW=0
CHUNK_SIZE=0
CHUNK_OVERLAP=0
```

Setting `0` for `LLM_MAX_TOKENS`, `LLM_CONTEXT_WINDOW`, `CHUNK_SIZE`, and `CHUNK_OVERLAP` tells the Dynamic LLM Adapter to probe the endpoint automatically and tune those parameters itself.

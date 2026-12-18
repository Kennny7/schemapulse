# Beginner User Guide (Step-by-Step)

This guide assumes you have **never used Python, `uv`, FastAPI, or Docker before**. Every command is written out in full exactly as you must type or paste it into **Windows PowerShell**. We never skip prefixes like `uv run`.

---

## 1. Open the Project Folder in PowerShell

1. Press the Windows key, type **PowerShell**, and open **Windows PowerShell**.
2. Paste this command and press Enter:

```powershell
cd "C:\Users\ACER\Desktop\Self-Projects\SchemaPulse"
```

Every command in the rest of this guide runs from inside this folder.

---

## 2. Check That Required Tools Are Installed

Run each command below one line at a time:

```powershell
uv --version
docker --version
node --version
```

- If `uv --version` fails, install `uv` by running:

```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

- Close and reopen PowerShell after installing `uv` so Windows refreshes your `PATH`.

---

## 3. Fastest Way to Run SchemaPulse (No Docker Required)

Local mode uses a lightweight built-in SQLite database and local file storage so you can run the full demo in under one minute.

### Step 3.1: Install Python Dependencies

```powershell
uv sync --dev
```

This creates a private `.venv` folder inside `SchemaPulse` and downloads exact locked packages from `uv.lock`.

### Step 3.2: Create Your Environment File (if missing)

```powershell
if (-not (Test-Path ".env")) { Copy-Item ".env.example" ".env" }
```

### Step 3.3: Download Real Public Maritime and Country Data

```powershell
uv run schemapulse seed --force-download
```

This downloads real public records from the **World Bank Countries API** and the **World Port Index (NGA Publication 150)**, saves a copy in `data/seed/`, and loads them into cryptic legacy table names (`lrit_ddp_regular_mst`, `portal_coastal_request`, `txn_frt_inv_hdr`, `ref_ctry_iso_lkup`).

### Step 3.4: Run Automated Schema Discovery

```powershell
uv run schemapulse discover
```

If you want to run discovery instantly without calling an LLM server, run:

```powershell
uv run schemapulse discover --no-llm
```

### Step 3.5: Start the API Server

```powershell
uv run schemapulse serve
```

Leave that PowerShell window open. Open a web browser and visit:

- Interactive API Explorer: `http://127.0.0.1:28000/docs`
- Health check: `http://127.0.0.1:28000/health`
- Readiness summary: `http://127.0.0.1:28000/ready`
- Prometheus metrics: `http://127.0.0.1:28000/metrics`

To stop the server later, click inside that PowerShell window and press `Ctrl+C`.

---

## 4. Full Command-Line Reference (Complete Copy-Paste Commands)

Open a **second** PowerShell window inside `C:\Users\ACER\Desktop\Self-Projects\SchemaPulse`:

### Check the Version

```powershell
uv run schemapulse version
```

### Check Dynamic LLM Auto-Detection and Fallback Logs

```powershell
uv run schemapulse llm-status
```

This probes the primary LLM endpoint (`http://10.210.8.154:8080/v1`). When that server is offline, it automatically switches to your local Ollama server (`http://127.0.0.1:11434/v1` with `qwen2.5:7b`), reads its context window, sets `max_tokens` to `unlimited` (no artificial cap), adjusts chunking sizes, and prints every single change it made.

### Preview the `/schema/context` Contract Sent to VeriLoop (Service #3)

```powershell
uv run schemapulse context "pending coastal requests for high income countries" --tenant acme_maritime --top-k 4
```

### Test a Safe SQL Query in the Sandbox

```powershell
uv run schemapulse sandbox "SELECT req_id, vessel_nm, req_status_cd FROM portal_coastal_request" --tenant acme_maritime
```

### Test a Blocked Destructive SQL Query

```powershell
uv run schemapulse sandbox "DROP TABLE lrit_ddp_regular_mst" --tenant acme_maritime
```

### Validate and Explain a Query Without Running It

```powershell
uv run schemapulse sandbox "SELECT COUNT(*) FROM portal_coastal_request" --tenant acme_maritime --explain-only
```

---

## 5. Run the Angular Web Console Locally (Optional Without Docker)

Open a **second** PowerShell window inside the `frontend` folder:

```powershell
cd "C:\Users\ACER\Desktop\Self-Projects\SchemaPulse\frontend"
npm install
npm start
```

Open `http://localhost:4200` in your browser. Requests to `/api/*` automatically proxy to `http://127.0.0.1:28000`.

To unlock Admin buttons (Run Discovery, Apply Tenant Policy, Apply Index Tuning, Execute DDL, Re-Probe LLM), click **Auth Console** in the sidebar and sign in with:

- **Email:** `admin@schemapulse.local`
- **Password:** `SchemaPulseAdmin!2026`

---

## 6. Run the Full Production-Grade Docker Stack

Make sure **Docker Desktop** is open and running first.

### Option A: Core Stack (PostgreSQL+pgvector, PgBouncer, YugabyteDB, Redis, MinIO, etcd, Milvus, API, Angular UI)

```powershell
cd "C:\Users\ACER\Desktop\Self-Projects\SchemaPulse"
.\scripts\start-core.ps1
```

Wait 60 to 120 seconds on the first run for images to download and databases to finish initializing, then open:

- Angular Web Console: `http://localhost:24200`
- Swagger API Docs: `http://localhost:28000/docs`
- MinIO Object Storage UI: `http://localhost:29001` (`minioadmin` / `minioadmin123`)
- YugabyteDB Master UI: `http://localhost:27000`

### Option B: Full Stack (Adds Prometheus, Langfuse, and ELK)

```powershell
cd "C:\Users\ACER\Desktop\Self-Projects\SchemaPulse"
.\scripts\start-full.ps1
```

Additional URLs when running the full stack:

- Prometheus Metrics UI: `http://localhost:29090`
- Langfuse LLM Trace UI: `http://localhost:23000`
- Kibana Log Explorer: `http://localhost:25601`

### Stop All Containers Safely (Keeps Your Data)

```powershell
cd "C:\Users\ACER\Desktop\Self-Projects\SchemaPulse"
.\scripts\stop-stack.ps1
```

---

## 7. Run Automated Checks and Tests

```powershell
uv run ruff check src tests scripts
uv run pytest -v
```

---

## 8. Common Problems and Quick Fixes

- **Error: `schemapulse` is not recognized:** Always put `uv run` in front of the command (`uv run schemapulse serve`, not `schemapulse serve`).
- **Error: Docker pipe not found:** Start **Docker Desktop** from the Windows Start Menu and wait until the status says running before running `.\scripts\start-core.ps1`.
- **Error: Primary LLM offline (`10.210.8.154`):** This is normal when the LAN server is turned off. SchemaPulse automatically falls back to local Ollama (`qwen2.5:7b`) or deterministic glossary heuristics if Ollama is also stopped. Run `uv run schemapulse llm-status` to inspect what was selected.
- **Port conflict with VeriLoop:** SchemaPulse uses `2xxxx` ports (`28000`, `24200`, `25432`, etc.) while VeriLoop uses `1xxxx` ports (`18000`, `14200`, `15435`, etc.), so both services can run at the same time on the same machine.

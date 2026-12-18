"""Command-line interface for SchemaPulse (`uv run schemapulse ...`)."""

from __future__ import annotations

import json

import typer
import uvicorn
from rich.console import Console
from rich.table import Table

from schemapulse import __version__
from schemapulse.config import get_settings
from schemapulse.ingestion.maritime_loader import seed_demo_data
from schemapulse.runtime import build_runtime

app = typer.Typer(
    name="schemapulse",
    help="SchemaPulse AI Database Control Plane & Schema Introspection Service CLI.",
    no_args_is_help=True,
)
console = Console()


@app.command()
def version() -> None:
    """Print the SchemaPulse version."""
    console.print(f"schemapulse v{__version__}")


@app.command()
def seed(
    force_download: bool = typer.Option(False, "--force-download", help="Re-download real public datasets online."),
) -> None:
    """Download real World Bank + World Port Index datasets and seed the database."""
    rt = build_runtime(auto_seed=False, probe_llm=False)
    stats = seed_demo_data(rt.settings, rt.db, rt.embedder, rt.object_store, force_download=force_download)
    console.print_json(json.dumps(stats, indent=2))


@app.command()
def discover(
    no_llm: bool = typer.Option(False, "--no-llm", help="Skip LLM enrichment and use glossary heuristics only."),
) -> None:
    """Run the LangGraph schema profiling and semantic cataloging pipeline."""
    rt = build_runtime(auto_seed=True, probe_llm=not no_llm)
    summary = rt.catalog.run_discovery(use_llm=not no_llm)
    console.print_json(json.dumps(summary, indent=2))


@app.command()
def context(
    question: str = typer.Argument(..., help="Natural-language question to resolve against the catalog."),
    tenant_id: str = typer.Option("acme_maritime", "--tenant", help="Tenant identifier for isolation contract."),
    top_k: int = typer.Option(4, "--top-k", help="Maximum primary tables to include."),
) -> None:
    """Print the /schema/context contract that Service #3 (VeriLoop) consumes."""
    rt = build_runtime(auto_seed=True, probe_llm=False)
    payload = rt.catalog.get_schema_context(question=question, tenant_id=tenant_id, top_k=top_k)
    console.print_json(json.dumps(payload, indent=2))


@app.command()
def sandbox(
    sql: str = typer.Argument(..., help="SQL query to validate, rewrite, EXPLAIN-check, and run safely."),
    tenant_id: str = typer.Option("acme_maritime", "--tenant", help="Tenant scope injected via AST."),
    explain_only: bool = typer.Option(False, "--explain-only", help="Validate and EXPLAIN without running query."),
) -> None:
    """Execute or validate a SQL query inside the sqlglot read-only sandbox."""
    rt = build_runtime(auto_seed=True, probe_llm=False)
    res = rt.sandbox.execute(sql=sql, tenant_id=tenant_id, explain_only=explain_only)
    console.print_json(json.dumps(res, indent=2, default=str))


@app.command("llm-status")
def llm_status() -> None:
    """Probe primary and fallback LLM endpoints and display dynamic tuning decisions."""
    rt = build_runtime(auto_seed=False, probe_llm=True)
    prof = rt.llm.profile
    table = Table(title="SchemaPulse Dynamic LLM Profile")
    table.add_column("Setting")
    table.add_column("Value")
    table.add_row("Status", prof.status)
    table.add_row("Active Endpoint", prof.active_base_url or "none")
    table.add_row("Active Model", prof.active_model or "none")
    table.add_row("Detected Backend", prof.detected_backend)
    table.add_row("Context Window", str(prof.context_window))
    table.add_row("Token Mode", prof.token_mode)
    table.add_row("Effective Max Tokens", "unlimited" if prof.effective_max_tokens is None else str(prof.effective_max_tokens))
    table.add_row("Chunk Size / Overlap", f"{prof.chunk_size} / {prof.chunk_overlap}")
    console.print(table)
    if prof.adaptations:
        console.print("\nLogged adaptation changes:")
        for a in prof.adaptations:
            console.print(f"- {a.parameter}: {a.previous_value} -> {a.new_value} ({a.reason})")


@app.command()
def serve(
    host: str = typer.Option(None, "--host", help="Bind address (defaults to SCHEMAPULSE_HOST)."),
    port: int = typer.Option(None, "--port", help="Bind port (defaults to SCHEMAPULSE_PORT, 28000)."),
    reload: bool = typer.Option(False, "--reload", help="Enable auto-reload for development."),
) -> None:
    """Start the SchemaPulse FastAPI control-plane HTTP server."""
    cfg = get_settings()
    bind_host = host or cfg.schemapulse_host
    bind_port = port or cfg.schemapulse_port
    console.print(f"Starting SchemaPulse v{__version__} at http://{bind_host}:{bind_port}")
    uvicorn.run("schemapulse.api.app:app", host=bind_host, port=bind_port, reload=reload)


if __name__ == "__main__":
    app()

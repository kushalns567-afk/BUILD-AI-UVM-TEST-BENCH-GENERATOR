"""Rich CLI entrypoint for AI UVM Testbench Generator."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Optional

import click
import uvicorn
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from .config import discover_toolchain
from .models import AIProviderConfig, GenerationRequest
from .rtl_analyzer import analyze_rtl
from .self_healer import run_uvm_generation_pipeline

console = Console()


@click.group()
def main() -> None:
    """AI UVM Testbench Generator — RTL Analyzer, IEEE 1800.2 UVM Synthesizer & Live Simulator."""


@main.command()
def tools() -> None:
    """Inspect discovered EDA, UVM, linting, and Python simulation tools."""
    tc = discover_toolchain()
    table = Table(title="UVM AI Generator Toolchain Status")
    table.add_column("Tool", style="cyan", no_wrap=True)
    table.add_column("Status", style="green")
    table.add_column("Location / Note")

    for key, val in tc.status_dict().items():
        if val is True:
            table.add_row(key, "READY", "Installed Python package")
        elif val:
            table.add_row(key, "READY", str(val))
        else:
            table.add_row(key, "[yellow]NOT FOUND[/yellow]", "-")
    console.print(table)


@main.command()
@click.argument("rtl_file", type=click.Path(exists=True, path_type=Path))
@click.option("--top", default=None, help="Top module name override.")
def analyze(rtl_file: Path, top: Optional[str]) -> None:
    """Analyze a Verilog/SystemVerilog RTL file using pyslang + Yosys."""
    rtl_code = rtl_file.read_text(encoding="utf-8")
    res = analyze_rtl(rtl_code, filename=rtl_file.name, top_module=top, with_yosys=True)

    console.print(
        Panel.fit(
            f"[bold cyan]{res.module_name}[/bold cyan] | Protocol: [green]{res.protocol.protocol}[/green] "
            f"({int(res.protocol.confidence * 100)}%)\n{res.protocol.rationale}",
            title="RTL Analysis",
        )
    )
    table = Table(title="Ports")
    table.add_column("Name")
    table.add_column("Direction")
    table.add_column("Width", justify="right")
    table.add_column("Role")
    for p in res.ports:
        table.add_row(p.name, p.direction, str(p.width), p.role)
    console.print(table)


@main.command()
@click.argument("rtl_file", type=click.Path(exists=True, path_type=Path))
@click.option("--prompt", default="", help="Verification goals / scenario guidance.")
@click.option("--transactions", default=64, type=int, help="Number of randomized transactions.")
@click.option("--no-sim", is_flag=True, help="Skip live iverilog + pyuvm simulation.")
@click.option("--provider", default="auto", type=click.Choice(["auto", "gemini", "openai", "ollama", "offline_smart"]))
@click.option("--model", default="", help="Optional LLM model override.")
@click.option("--out-dir", type=Path, default=None, help="Copy generated suite to destination folder.")
def generate(
    rtl_file: Path,
    prompt: str,
    transactions: int,
    no_sim: bool,
    provider: str,
    model: str,
    out_dir: Optional[Path],
) -> None:
    """Generate, validate (UVM 1.2), and simulate a complete UVM testbench for an RTL file."""
    rtl_code = rtl_file.read_text(encoding="utf-8")
    req = GenerationRequest(
        rtl_code=rtl_code,
        filename=rtl_file.name,
        user_prompt=prompt,
        num_transactions=transactions,
        run_simulation=not no_sim,
        ai_config=AIProviderConfig(provider=provider, model=model),  # type: ignore[arg-type]
    )
    res = run_uvm_generation_pipeline(req)

    if out_dir and res.output_dir:
        out_dir.mkdir(parents=True, exist_ok=True)
        src_dir = Path(res.output_dir)
        for item in src_dir.iterdir():
            if item.name in ("sim_build", "__pycache__"):
                continue
            dest = out_dir / item.name
            if item.is_file():
                shutil.copy2(item, dest)

    cov = res.simulation.coverage
    console.print(
        Panel.fit(
            f"Run ID: [bold]{res.run_id}[/bold]\n"
            f"Engine: {res.engine_used}\n"
            f"SV UVM 1.2 Compile: {'[green]PASS[/green]' if res.validation.sv_compile_passed else '[red]FAIL[/red]'} ({res.validation.summary})\n"
            f"Live pyuvm Sim: {'[green]PASS[/green]' if res.simulation.passed else ('[red]FAIL[/red]' if res.simulation.executed else 'SKIPPED')} "
            f"(checked={res.simulation.transactions_checked}, errors={res.simulation.scoreboard_errors})\n"
            f"Toggle Coverage: {cov.toggle_coverage_pct if cov else 0.0}% | Functional Coverage: {cov.functional_coverage_pct if cov else 0.0}%\n"
            f"Output Dir: {out_dir or res.output_dir}",
            title=f"UVM AI Generation — {res.analysis.module_name}",
        )
    )


@main.command()
@click.option("--host", default="127.0.0.1", help="Bind host address.")
@click.option("--port", default=8000, type=int, help="HTTP port.")
def serve(host: str, port: int) -> None:
    """Launch the AI UVM Testbench Generator Web Studio."""
    console.print(f"[bold green]Starting AI UVM Studio at http://{host}:{port}[/bold green]")
    uvicorn.run("uvm_ai_gen.server:app", host=host, port=port, reload=False)


if __name__ == "__main__":
    main()

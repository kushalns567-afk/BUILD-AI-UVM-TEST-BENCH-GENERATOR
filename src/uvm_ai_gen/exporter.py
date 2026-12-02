"""Markdown verification report and ZIP archive exporter."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

from .models import (
    RTLAnalysis,
    SelfHealAttempt,
    SimulationResult,
    ValidationResult,
    VerificationPlan,
)


def build_verification_report_md(
    run_id: str,
    engine_used: str,
    analysis: RTLAnalysis,
    plan: VerificationPlan,
    validation: ValidationResult,
    simulation: SimulationResult,
    heal_history: list[SelfHealAttempt],
) -> str:
    """Render a clean markdown verification summary report."""
    cov = simulation.coverage
    toggle_pct = cov.toggle_coverage_pct if cov else 0.0
    func_pct = cov.functional_coverage_pct if cov else 0.0
    asrt_pass = cov.assertion_pass_count if cov else 0
    asrt_fail = cov.assertion_fail_count if cov else 0

    ports_rows = "\n".join(
        f"| `{p.name}` | {p.direction} | {p.width} | {p.role} |"
        for p in analysis.ports
    )
    scenarios_rows = "\n".join(
        f"| `{s.name}` | {s.category} | {s.num_transactions} | {s.description} |"
        for s in plan.scenarios
    )
    heal_rows = "\n".join(
        f"| {h.iteration} | {h.stage} | {'PASS' if h.success else 'REPAIR'} | {h.actions_taken} |"
        for h in heal_history
    )

    return f"""# UVM Verification Report — `{analysis.module_name}`

- **Run ID:** `{run_id}`
- **Synthesizer Engine:** `{engine_used}`
- **Detected Protocol:** `{analysis.protocol.protocol}` ({int(analysis.protocol.confidence * 100)}% confidence)
- **SV UVM 1.2 Compile (`pyslang`):** {'PASSED' if validation.sv_compile_passed else 'FAILED'} ({validation.summary})
- **Live Simulation (`{simulation.simulator}`):** {'PASSED' if simulation.passed else ('FAILED' if simulation.executed else 'SKIPPED')}
- **Transactions Checked:** {simulation.transactions_checked} (Errors: {simulation.scoreboard_errors})
- **Toggle Coverage:** {toggle_pct:.2f}%
- **Functional Coverage:** {func_pct:.2f}%
- **Assertions:** {asrt_pass} passed, {asrt_fail} failed

## Architecture Notes
{plan.architecture_notes}

**Scoreboard Strategy:** {plan.scoreboard_strategy}

## Extracted DUT Ports
| Signal | Direction | Width | Classified Role |
|---|---|---|---|
{ports_rows}

## Verification Scenarios
| Sequence | Category | Transactions | Description |
|---|---|---|---|
{scenarios_rows}

## Self-Healing Loop Log
| Iteration | Stage | Outcome | Action |
|---|---|---|---|
{heal_rows}
"""


def create_zip_bundle(run_dir: Path) -> bytes:
    """Package a generated run directory into an in-memory ZIP archive (excluding sim_build)."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for file_path in sorted(run_dir.rglob("*")):
            if not file_path.is_file():
                continue
            rel = file_path.relative_to(run_dir)
            if "sim_build" in rel.parts or "__pycache__" in rel.parts:
                continue
            zf.write(file_path, arcname=str(rel))
    return buf.getvalue()

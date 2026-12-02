"""Closed-loop AI UVM generation, compilation, simulation, and self-healing pipeline."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from .ai_engine import repair_files_with_ai, synthesize_uvm_testbench
from .config import RUNS_DIR, ToolchainPaths, discover_toolchain
from .exporter import build_verification_report_md
from .models import (
    GeneratedFile,
    GenerationRequest,
    GenerationResponse,
    SelfHealAttempt,
    SimulationResult,
)
from .rtl_analyzer import analyze_rtl
from .simulator import run_simulation
from .validator import validate_sv_uvm


def run_uvm_generation_pipeline(
    request: GenerationRequest,
    toolchain: Optional[ToolchainPaths] = None,
) -> GenerationResponse:
    """Execute end-to-end RTL analysis, UVM synthesis, validation, simulation, and self-healing."""
    tc = toolchain or discover_toolchain()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    run_id = f"{stamp}_{uuid.uuid4().hex[:6]}"

    analysis = analyze_rtl(
        rtl_code=request.rtl_code,
        filename=request.filename,
        top_module=request.top_module,
        with_yosys=True,
    )

    engine_used, plan, files = synthesize_uvm_testbench(
        rtl_code=request.rtl_code,
        analysis=analysis,
        user_prompt=request.user_prompt,
        num_transactions=request.num_transactions,
        ai_config=request.ai_config,
    )

    heal_history: list[SelfHealAttempt] = []
    max_iters = request.max_heal_iterations if request.enable_self_heal else 1

    validation = validate_sv_uvm(request.rtl_code, analysis.module_name, files, toolchain=tc)
    simulation = SimulationResult(executed=False, passed=False)
    output_dir: Path = RUNS_DIR / run_id

    for iteration in range(1, max_iters + 1):
        if not validation.sv_compile_passed:
            errs = [
                f"{d.file}:{d.line}: {d.message}"
                for d in validation.diagnostics
                if d.severity == "error"
            ]
            heal_history.append(
                SelfHealAttempt(
                    iteration=iteration,
                    stage="sv_uvm_compile",
                    success=False,
                    errors_found=errs[:10],
                    actions_taken="Initiating self-heal repair for SV UVM compile diagnostics.",
                )
            )
            if iteration < max_iters:
                files, action_msg = repair_files_with_ai(
                    request.rtl_code, analysis, files, errs, ai_config=request.ai_config
                )
                heal_history[-1].actions_taken = action_msg
                validation = validate_sv_uvm(request.rtl_code, analysis.module_name, files, toolchain=tc)
                continue
            break

        heal_history.append(
            SelfHealAttempt(
                iteration=iteration,
                stage="sv_uvm_compile",
                success=True,
                errors_found=[],
                actions_taken="Accellera UVM 1.2 + pyslang compilation passed with 0 errors.",
            )
        )

        if request.run_simulation:
            simulation, output_dir = run_simulation(
                run_id=run_id,
                rtl_code=request.rtl_code,
                analysis=analysis,
                files=files,
                toolchain=tc,
            )
            if simulation.executed and not simulation.passed and iteration < max_iters:
                sim_errs = [
                    line.strip()
                    for line in simulation.stdout_log.splitlines()
                    if any(tok in line for tok in ("ERROR", "Error", "Traceback", "AssertionError", "ValueError"))
                ][-10:]
                files, action_msg = repair_files_with_ai(
                    request.rtl_code, analysis, files, sim_errs, ai_config=request.ai_config
                )
                heal_history.append(
                    SelfHealAttempt(
                        iteration=iteration,
                        stage="pyuvm_simulation",
                        success=False,
                        errors_found=sim_errs,
                        actions_taken=action_msg,
                    )
                )
                validation = validate_sv_uvm(request.rtl_code, analysis.module_name, files, toolchain=tc)
                continue

            heal_history.append(
                SelfHealAttempt(
                    iteration=iteration,
                    stage="pyuvm_simulation",
                    success=simulation.passed,
                    errors_found=[] if simulation.passed else [f"Scoreboard errors: {simulation.scoreboard_errors}"],
                    actions_taken=(
                        f"Simulated {simulation.transactions_checked} transactions via {simulation.simulator}."
                        if simulation.passed
                        else "Simulation completed with failures."
                    ),
                )
            )
        break

    # Persist all files + VERIFICATION_REPORT.md
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / f"{analysis.module_name}.sv").write_text(request.rtl_code, encoding="utf-8")
    for f in files:
        target = output_dir / f.path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(f.content, encoding="utf-8")

    report_md = build_verification_report_md(
        run_id=run_id,
        engine_used=engine_used,
        analysis=analysis,
        plan=plan,
        validation=validation,
        simulation=simulation,
        heal_history=heal_history,
    )
    report_file = GeneratedFile(
        path="VERIFICATION_REPORT.md",
        language="markdown",
        category="report",
        description="Automated verification sign-off summary report",
        content=report_md,
    )
    (output_dir / report_file.path).write_text(report_md, encoding="utf-8")
    files_with_report = [*files, report_file]

    return GenerationResponse(
        run_id=run_id,
        engine_used=engine_used,
        analysis=analysis,
        plan=plan,
        files=files_with_report,
        validation=validation,
        simulation=simulation,
        heal_history=heal_history,
        output_dir=str(output_dir),
    )

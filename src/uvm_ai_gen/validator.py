"""SystemVerilog UVM 1.2 compiler validation (pyslang) and Verible linting/formatting."""

from __future__ import annotations

import re
import subprocess
import tempfile
from pathlib import Path
from typing import Optional

import pyslang

from .config import ToolchainPaths, discover_toolchain
from .models import DiagnosticItem, GeneratedFile, ValidationResult


def validate_sv_uvm(
    rtl_code: str,
    module_name: str,
    files: list[GeneratedFile],
    toolchain: Optional[ToolchainPaths] = None,
) -> ValidationResult:
    """Compile DUT + generated UVM testbench against Accellera UVM 1.2 using pyslang, plus Verible lint."""
    tc = toolchain or discover_toolchain()
    diagnostics: list[DiagnosticItem] = []

    with tempfile.TemporaryDirectory() as tmp:
        work_dir = Path(tmp)
        dut_path = work_dir / f"{module_name}.sv"
        dut_path.write_text(rtl_code, encoding="utf-8")

        sv_paths: list[Path] = [dut_path]
        for f in files:
            p = work_dir / f.path
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(f.content, encoding="utf-8")
            if f.language == "systemverilog":
                sv_paths.append(p)

        # Stage 1: Full SystemVerilog + UVM 1.2 elaboration via pyslang
        sm = pyslang.SourceManager()
        sm.addUserDirectories(str(work_dir))
        uvm_checked = False
        pp = pyslang.parsing.PreprocessorOptions()
        pp.predefines = ["UVM_NO_DPI"]
        if tc.uvm_src_dir and (tc.uvm_src_dir / "uvm_pkg.sv").is_file():
            sm.addUserDirectories(str(tc.uvm_src_dir))
            uvm_checked = True
        co = pyslang.ast.CompilationOptions()
        co.defaultTimeScale = pyslang.TimeScale.fromString("1ns/1ps")
        bag = pyslang.Bag([pp, co])

        comp = pyslang.ast.Compilation(bag)
        if uvm_checked and tc.uvm_src_dir:
            uvm_tree = pyslang.syntax.SyntaxTree.fromFile(
                str(tc.uvm_src_dir / "uvm_pkg.sv"), sm, bag
            )
            comp.addSyntaxTree(uvm_tree)

        # Add DUT, interface, SVA, package, and tb_top in dependency order
        ordered_names = [
            f"{module_name}.sv",
            f"{module_name}_if.sv",
            f"{module_name}_sva.sv",
            f"{module_name}_tb_pkg.sv",
            "tb_top.sv",
        ]
        added: set[str] = set()
        for name in ordered_names:
            candidate = work_dir / name
            if candidate.is_file():
                tree = pyslang.syntax.SyntaxTree.fromFile(str(candidate), sm, bag)
                comp.addSyntaxTree(tree)
                added.add(name)

        # Parse any remaining standalone SV files not included by pkg
        for p in sv_paths:
            if p.name not in added and p.name in ("tb_top.sv",):
                tree = pyslang.syntax.SyntaxTree.fromFile(str(p), sm, bag)
                comp.addSyntaxTree(tree)

        all_diags = comp.getAllDiagnostics()
        # Filter out internal vendor uvm-1.2 warnings unless they are errors
        user_diags = []
        error_count = 0
        for d in all_diags:
            if d.isError():
                error_count += 1
                user_diags.append(d)
            else:
                loc_str = pyslang.DiagnosticEngine.reportAll(sm, [d])
                if "uvm-1.2-master" not in loc_str:
                    user_diags.append(d)

        if user_diags:
            user_diags.sort(key=lambda d: 0 if d.isError() else 1)
            report_text = pyslang.DiagnosticEngine.reportAll(sm, user_diags[:40])
            for line in report_text.splitlines():
                m = re.match(r"^(.*?):(\d+):(?:\d+:)?\s*(error|warning|note):\s*(.*)$", line.strip())
                if m:
                    sev = "error" if m.group(3) == "error" else ("warning" if m.group(3) == "warning" else "info")
                    diagnostics.append(
                        DiagnosticItem(
                            tool="pyslang",
                            severity=sev,  # type: ignore[arg-type]
                            file=Path(m.group(1)).name,
                            line=int(m.group(2)),
                            message=m.group(4),
                        )
                    )

        # Stage 2: Optional Verible Lint on generated DUT + SV files (non-blocking warnings)
        lint_warnings = 0
        if tc.verible_lint and tc.verible_lint.is_file():
            lint_targets = [
                str(work_dir / name)
                for name in (f"{module_name}.sv", f"{module_name}_if.sv", f"{module_name}_sva.sv", "tb_top.sv")
                if (work_dir / name).is_file()
            ]
            if lint_targets:
                try:
                    proc = subprocess.run(
                        [str(tc.verible_lint), "--rules=-line-length,-explicit-parameter-storage-type", *lint_targets],
                        capture_output=True,
                        text=True,
                        timeout=15,
                        check=False,
                    )
                    for line in (proc.stdout + "\n" + proc.stderr).splitlines():
                        line = line.strip()
                        if not line:
                            continue
                        m = re.match(r"^(.*?):(\d+):(?:\d+:)?\s*(.*)$", line)
                        if m:
                            lint_warnings += 1
                            diagnostics.append(
                                DiagnosticItem(
                                    tool="verible-lint",
                                    severity="warning",
                                    file=Path(m.group(1)).name,
                                    line=int(m.group(2)),
                                    message=m.group(3),
                                )
                            )
                except Exception:
                    pass

        compile_ok = error_count == 0
        summary = (
            f"pyslang UVM 1.2 check {'PASSED (0 errors)' if compile_ok else f'FAILED ({error_count} errors)'}"
            + (f", {lint_warnings} Verible lint warnings" if tc.verible_lint else "")
        )
        return ValidationResult(
            sv_compile_passed=compile_ok,
            uvm_checked=uvm_checked,
            lint_warnings=lint_warnings,
            diagnostics=diagnostics,
            summary=summary,
        )


def format_sv_code(code: str, toolchain: Optional[ToolchainPaths] = None) -> str:
    """Format SystemVerilog code with verible-verilog-format when available."""
    tc = toolchain or discover_toolchain()
    if not tc.verible_format or not tc.verible_format.is_file():
        return code
    try:
        proc = subprocess.run(
            [str(tc.verible_format), "-"],
            input=code,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout
    except Exception:
        pass
    return code

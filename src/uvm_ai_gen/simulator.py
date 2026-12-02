"""Live pyuvm + Icarus Verilog simulation runner, VCD parser, and coverage extractor."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Optional

from vcdvcd import VCDVCD

from .config import RUNS_DIR, ToolchainPaths, build_sim_env, discover_toolchain
from .models import (
    CoverageReport,
    GeneratedFile,
    RTLAnalysis,
    SignalWave,
    SimulationResult,
    WaveformData,
)


def _convert_fst_to_vcd(fst_path: Path, vcd_path: Path, tc: ToolchainPaths) -> bool:
    """Convert cocotb/iverilog FST waveform to VCD using fst2vcd."""
    if not fst_path.is_file() or not tc.fst2vcd or not tc.fst2vcd.is_file():
        return False
    proc = subprocess.run(
        [str(tc.fst2vcd), "-f", str(fst_path), "-o", str(vcd_path)],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    return proc.returncode == 0 and vcd_path.is_file()


def parse_vcd_waveform_and_toggles(
    vcd_path: Path,
    analysis: RTLAnalysis,
    max_changes_per_signal: int = 400,
) -> tuple[WaveformData, dict[str, dict[str, object]], float]:
    """Parse VCD file to extract waveform traces and bit-level toggle coverage."""
    vcd = VCDVCD(str(vcd_path), store_tvs=True)
    port_names = {p.name for p in analysis.ports}
    port_widths = {p.name: p.width for p in analysis.ports}

    signals_out: list[SignalWave] = []
    seen_short: set[str] = set()
    toggle_map: dict[str, dict[str, object]] = {}
    total_bits_expected = 0
    toggled_bits = 0
    max_time = 0

    # Prefer top-level DUT port signals
    for sig_name in vcd.signals:
        short = sig_name.split(".")[-1]
        short_clean = re.sub(r"\[.*\]$", "", short)
        if short_clean not in port_names or short_clean in seen_short:
            continue
        seen_short.add(short_clean)

        sig_obj = vcd[sig_name]
        tv = list(sig_obj.tv or [])
        if tv:
            max_time = max(max_time, int(tv[-1][0]))

        width = int(getattr(sig_obj, "size", None) or port_widths.get(short_clean, 1) or 1)
        changes = [(int(t), str(v)) for t, v in tv[:max_changes_per_signal]]
        signals_out.append(SignalWave(name=short_clean, width=width, changes=changes))

        # Compute bit-level 0->1 and 1->0 toggle coverage
        seen_zero = [False] * width
        seen_one = [False] * width
        for _, raw_val in tv:
            bits = raw_val.lower().replace("x", "").replace("z", "")
            if not bits:
                continue
            padded = raw_val.lower().zfill(width)[-width:]
            for idx, ch in enumerate(padded):
                if ch == "0":
                    seen_zero[idx] = True
                elif ch == "1":
                    seen_one[idx] = True

        both_count = sum(1 for z, o in zip(seen_zero, seen_one) if z and o)
        total_bits_expected += width
        toggled_bits += both_count
        toggle_map[short_clean] = {
            "width": width,
            "toggled_bits": both_count,
            "pct": round(100.0 * both_count / width, 1) if width else 100.0,
        }

    # Sort signals in port declaration order
    order_index = {p.name: i for i, p in enumerate(analysis.ports)}
    signals_out.sort(key=lambda s: order_index.get(s.name, 999))

    toggle_pct = round(100.0 * toggled_bits / total_bits_expected, 2) if total_bits_expected else 0.0
    waveform = WaveformData(
        timescale=str(getattr(vcd, "timescale", {}).get("timescale", "1ns") if isinstance(getattr(vcd, "timescale", None), dict) else "1ns"),
        end_time=max_time,
        signals=signals_out,
    )
    return waveform, toggle_map, toggle_pct


def run_simulation(
    run_id: str,
    rtl_code: str,
    analysis: RTLAnalysis,
    files: list[GeneratedFile],
    toolchain: Optional[ToolchainPaths] = None,
    timeout_sec: int = 60,
) -> tuple[SimulationResult, Path]:
    """Write artifacts to disk and execute pyuvm + Icarus Verilog simulation."""
    tc = toolchain or discover_toolchain()
    run_dir = RUNS_DIR / run_id
    run_dir.mkdir(parents=True, exist_ok=True)

    mod = analysis.module_name
    (run_dir / f"{mod}.sv").write_text(rtl_code, encoding="utf-8")
    for f in files:
        target = run_dir / f.path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(f.content, encoding="utf-8")

    if not tc.iverilog or not tc.vvp:
        return (
            SimulationResult(
                executed=False,
                passed=False,
                stdout_log="Icarus Verilog (iverilog/vvp) was not found on PATH or standard directories.",
            ),
            run_dir,
        )

    env = build_sim_env(tc)
    proc = subprocess.run(
        [sys.executable, "run_pyuvm.py"],
        cwd=str(run_dir),
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout_sec,
        check=False,
    )
    combined_log = (proc.stdout + "\n" + proc.stderr).strip()

    # Extract metrics from pyuvm output
    sb_match = re.search(r"\[UVM_SCOREBOARD\]\s+checked=(\d+)\s+errors=(\d+)", combined_log)
    checked = int(sb_match.group(1)) if sb_match else 0
    errors = int(sb_match.group(2)) if sb_match else (0 if proc.returncode == 0 else 1)

    asrt_match = re.search(r"\[UVM_ASSERTION\]\s+passed=(\d+)\s+failed=(\d+)", combined_log)
    asrt_pass = int(asrt_match.group(1)) if asrt_match else 0
    asrt_fail = int(asrt_match.group(2)) if asrt_match else 0

    cov_pct = 0.0
    bins_list: list[dict[str, object]] = []
    cov_match = re.search(r"\[UVM_COVERAGE\]\s+functional_pct=([\d.]+)\s+bins=(\{.*\})", combined_log)
    if cov_match:
        cov_pct = float(cov_match.group(1))
        try:
            bins_dict = json.loads(cov_match.group(2))
            for sig, bmap in bins_dict.items():
                bins_list.append({"signal": sig, "bins": bmap})
        except Exception:
            pass

    sim_time_ns = 0.0
    time_match = re.search(r"TESTS=\d+\s+PASS=\d+\s+FAIL=\d+\s+SKIP=\d+\s+([\d.]+)", combined_log)
    if time_match:
        sim_time_ns = float(time_match.group(1))

    passed = (
        proc.returncode == 0
        and "PASS=1" in combined_log
        and "FAIL=0" in combined_log
        and errors == 0
    )

    # Convert FST -> VCD if needed and parse waveform + toggle coverage
    vcd_path: Optional[Path] = None
    for candidate in (run_dir / "sim_build" / f"{mod}.vcd", run_dir / f"{mod}.vcd"):
        if candidate.is_file():
            vcd_path = candidate
            break
    if vcd_path is None:
        fst_candidates = list((run_dir / "sim_build").glob("*.fst"))
        if fst_candidates:
            target_vcd = run_dir / "sim_build" / f"{mod}.vcd"
            if _convert_fst_to_vcd(fst_candidates[0], target_vcd, tc):
                vcd_path = target_vcd

    waveform: Optional[WaveformData] = None
    toggle_map: dict[str, dict[str, object]] = {}
    toggle_pct = 0.0
    if vcd_path and vcd_path.is_file():
        try:
            waveform, toggle_map, toggle_pct = parse_vcd_waveform_and_toggles(vcd_path, analysis)
        except Exception:
            pass

    coverage = CoverageReport(
        toggle_coverage_pct=toggle_pct,
        functional_coverage_pct=cov_pct,
        assertion_pass_count=asrt_pass,
        assertion_fail_count=asrt_fail,
        signal_toggles=toggle_map,
        functional_bins=bins_list,
    )

    return (
        SimulationResult(
            executed=True,
            passed=passed,
            simulator="Icarus Verilog 12 + pyuvm 5.0 (cocotb 2.1)",
            transactions_sent=checked,
            transactions_checked=checked,
            scoreboard_errors=errors,
            sim_time_ns=sim_time_ns,
            stdout_log=combined_log,
            vcd_path=str(vcd_path) if vcd_path else None,
            waveform=waveform,
            coverage=coverage,
        ),
        run_dir,
    )

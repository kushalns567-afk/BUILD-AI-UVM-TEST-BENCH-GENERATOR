"""RTL AST analysis using pyslang and optional Yosys structural statistics."""

from __future__ import annotations

import json
import re
from typing import Any, Optional

import pyslang

from .models import (
    ClockSpec,
    FSMInfo,
    ParamSpec,
    PortSpec,
    ProtocolHint,
    ResetSpec,
    RTLAnalysis,
)


def _classify_port_role(name: str, direction: str, width: int) -> str:
    """Heuristically classify a port's functional role from its name and direction."""
    low = name.lower()
    if direction == "input":
        if re.search(r"(^|_)(clk|pclk|aclk|sclk|clock)(_|$)", low):
            return "clock"
        if re.search(r"(^|_)(rst|rstn|rst_n|reset|resetn|reset_n|presetn|aresetn)(_|$)", low):
            return "reset"
        if re.search(r"(wr_en|wen|we|write|pwrite)", low):
            return "write_enable"
        if re.search(r"(rd_en|ren|re|read)", low):
            return "read_enable"
        if re.search(r"(addr|paddr|awaddr|araddr|offset)", low):
            return "addr"
        if re.search(r"(valid|psel|penable|tx_start|start|req|en|enable)", low):
            return "valid"
        if re.search(r"(ready|pready|ack|gnt)", low):
            return "ready"
        if re.search(r"(din|wdata|pwdata|tx_data|data_in|in_data|^a$|^b$|operand)", low) or width >= 4:
            return "data_in"
        return "control"

    if direction == "output":
        if re.search(r"(irq|intr|interrupt|err|pslverr|overflow|underflow)", low):
            return "interrupt"
        if re.search(r"(ready|pready|ack|grant|gnt)", low):
            return "ready"
        if re.search(r"(valid|full|empty|busy|done|zero|carry|gnt_valid)", low):
            return "status"
        if re.search(r"(dout|rdata|prdata|result|sum|tx_serial|data_out|out_data|q|count)", low) or width >= 2:
            return "data_out"
        return "status"

    return "generic"


def _extract_msb_lsb(type_str: str, width: int) -> tuple[int, int]:
    """Parse [MSB:LSB] from a SystemVerilog type string."""
    match = re.search(r"\[(\d+):(\d+)\]", type_str)
    if match:
        return int(match.group(1)), int(match.group(2))
    return (width - 1, 0) if width > 1 else (0, 0)


def _detect_clocks_and_resets(
    rtl_code: str, ports: list[PortSpec]
) -> tuple[list[ClockSpec], list[ResetSpec]]:
    """Detect clock and reset signals from procedural sensitivity lists and port names."""
    clocks: list[ClockSpec] = []
    resets: list[ResetSpec] = []
    seen_clk: set[str] = set()
    seen_rst: set[str] = set()

    port_map = {p.name: p for p in ports}

    # Inspect sensitivity lists in RTL, e.g., always_ff @(posedge clk or negedge rst_n)
    sens_pattern = re.compile(r"@\s*\(([^)]+)\)")
    for sens_match in sens_pattern.finditer(rtl_code):
        clauses = [c.strip() for c in re.split(r"\bor\b|,", sens_match.group(1))]
        for idx, clause in enumerate(clauses):
            m = re.match(r"(posedge|negedge)\s+([A-Za-z_]\w*)", clause)
            if not m:
                continue
            edge, sig = m.group(1), m.group(2)
            if sig not in port_map or port_map[sig].direction != "input":
                continue
            role = port_map[sig].role
            if idx == 0 and (role == "clock" or "clk" in sig.lower()):
                if sig not in seen_clk:
                    clocks.append(ClockSpec(signal=sig, edge=edge))  # type: ignore[arg-type]
                    seen_clk.add(sig)
            elif role == "reset" or "rst" in sig.lower() or "reset" in sig.lower():
                if sig not in seen_rst:
                    resets.append(
                        ResetSpec(
                            signal=sig,
                            active_low=(edge == "negedge" or sig.lower().endswith("n")),
                            synchronous=False,
                        )
                    )
                    seen_rst.add(sig)

    # Fallback to port roles
    for port in ports:
        if port.role == "clock" and port.name not in seen_clk:
            clocks.append(ClockSpec(signal=port.name, edge="posedge"))
            seen_clk.add(port.name)
        elif port.role == "reset" and port.name not in seen_rst:
            low = port.name.lower()
            active_low = low.endswith("_n") or low.endswith("n") or "resetn" in low
            # Check if synchronous reset appears inside always_ff without sensitivity list reset
            sync_rst = bool(
                re.search(rf"if\s*\(\s*!?\s*{re.escape(port.name)}\s*\)", rtl_code)
            )
            resets.append(
                ResetSpec(
                    signal=port.name,
                    active_low=active_low,
                    synchronous=sync_rst,
                )
            )
            seen_rst.add(port.name)

    return clocks, resets


def _detect_fsms(rtl_code: str, body: Any) -> list[FSMInfo]:
    """Detect enum-based or localparam ST_* finite state machines."""
    fsms: list[FSMInfo] = []
    enum_members: list[str] = []
    type_aliases: list[str] = []

    for member in body:
        kind_name = str(member.kind)
        if kind_name == "SymbolKind.TransparentMember":
            enum_members.append(member.name)
        elif kind_name == "SymbolKind.TypeAlias":
            type_aliases.append(member.name)

    if enum_members:
        fsms.append(
            FSMInfo(
                state_var="state",
                enum_type=type_aliases[0] if type_aliases else None,
                states=enum_members,
            )
        )

    # Also detect localparam ST_* / STATE_* constants
    st_constants = re.findall(
        r"localparam\b[^;]*\b((?:ST|STATE|S)_[A-Z0-9_]+)\s*=",
        rtl_code,
    )
    if st_constants and not fsms:
        fsms.append(FSMInfo(state_var="state", enum_type=None, states=st_constants))

    return fsms


def _classify_protocol(
    module_name: str,
    ports: list[PortSpec],
    clocks: list[ClockSpec],
) -> ProtocolHint:
    """Classify the DUT protocol or hardware pattern for tailored UVM synthesis."""
    names = {p.name.lower(): p.name for p in ports}
    mod_low = module_name.lower()

    def find_any(*patterns: str) -> Optional[str]:
        for pat in patterns:
            for low, orig in names.items():
                if re.search(pat, low):
                    return orig
        return None

    # 1. APB Slave / Master
    if {"psel", "penable", "pwrite", "paddr"}.issubset(names.keys()):
        return ProtocolHint(
            protocol="apb",
            confidence=0.98,
            rationale="Detected AMBA APB handshake and bus signals (psel, penable, pwrite, paddr).",
            signal_mapping={
                k: names[k]
                for k in ("pclk", "presetn", "psel", "penable", "pwrite", "paddr", "pwdata", "prdata", "pready", "pslverr")
                if k in names
            },
        )

    # 2. AXI4-Lite
    if any("awvalid" in n for n in names) and any("wvalid" in n for n in names):
        return ProtocolHint(
            protocol="axi_lite",
            confidence=0.95,
            rationale="Detected AXI4-Lite channel handshake signals (awvalid/wvalid).",
            signal_mapping={k: v for k, v in names.items() if "axi" in k or k.startswith(("aw", "w", "b", "ar", "r"))},
        )

    # 3. FIFO
    wr = find_any(r"^wr_en$", r"^wen$", r"^push$", r"^wr$")
    rd = find_any(r"^rd_en$", r"^ren$", r"^pop$", r"^rd$")
    if wr and rd and (find_any(r"^full$") or find_any(r"^empty$")):
        mapping = {"wr_en": wr, "rd_en": rd}
        for key, pat in (
            ("din", r"^(din|wdata|data_in)$"),
            ("dout", r"^(dout|rdata|data_out)$"),
            ("full", r"^full$"),
            ("empty", r"^empty$"),
            ("count", r"^count$"),
        ):
            hit = find_any(pat)
            if hit:
                mapping[key] = hit
        return ProtocolHint(
            protocol="fifo",
            confidence=0.97,
            rationale="Detected synchronous FIFO write/read enables and full/empty status flags.",
            signal_mapping=mapping,
        )

    # 4. UART TX/RX
    if find_any(r"tx_serial|rxd|txd|uart") and find_any(r"tx_start|tx_data|rx_data|tx_busy"):
        mapping = {}
        for key, pat in (
            ("tx_start", r"tx_start|start"),
            ("tx_data", r"tx_data|data_in|din"),
            ("tx_serial", r"tx_serial|txd|serial_out"),
            ("tx_busy", r"tx_busy|busy"),
            ("tx_done", r"tx_done|done"),
        ):
            hit = find_any(pat)
            if hit:
                mapping[key] = hit
        return ProtocolHint(
            protocol="uart",
            confidence=0.93,
            rationale="Detected UART serial interface signals (tx_start, tx_data, tx_serial).",
            signal_mapping=mapping,
        )

    # 5. Arbiter
    if find_any(r"^req$") and find_any(r"^grant$|^gnt$"):
        mapping = {
            "req": find_any(r"^req$") or "req",
            "grant": find_any(r"^grant$|^gnt$") or "grant",
        }
        gnt_v = find_any(r"gnt_valid|grant_valid|valid")
        if gnt_v:
            mapping["gnt_valid"] = gnt_v
        return ProtocolHint(
            protocol="arbiter",
            confidence=0.95,
            rationale="Detected request/grant bus arbiter interface.",
            signal_mapping=mapping,
        )

    # 6. ALU
    if (find_any(r"^op$|^opcode$|^alu_op$") and find_any(r"^a$") and find_any(r"^b$")) or "alu" in mod_low:
        mapping = {}
        for key, pat in (
            ("valid_in", r"valid_in|en|start"),
            ("op", r"^op$|^opcode$|^alu_op$"),
            ("a", r"^a$|^op_a$|^in_a$"),
            ("b", r"^b$|^op_b$|^in_b$"),
            ("result", r"^result$|^out$|^y$|^alu_out$"),
            ("carry", r"^carry$|^cout$"),
            ("zero", r"^zero$|^z$"),
            ("valid_out", r"valid_out|done"),
        ):
            hit = find_any(pat)
            if hit:
                mapping[key] = hit
        return ProtocolHint(
            protocol="alu",
            confidence=0.92,
            rationale="Detected arithmetic logic unit operand/opcode/result interface.",
            signal_mapping=mapping,
        )

    # 7. Valid/Ready streaming
    if find_any(r"valid") and find_any(r"ready"):
        return ProtocolHint(
            protocol="valid_ready",
            confidence=0.85,
            rationale="Detected valid/ready streaming handshake signals.",
            signal_mapping={
                k: v
                for k, v in (
                    ("valid", find_any(r"valid")),
                    ("ready", find_any(r"ready")),
                )
                if v
            },
        )

    if not clocks:
        return ProtocolHint(
            protocol="combinational",
            confidence=0.88,
            rationale="No clock signal detected; classified as combinational DUT.",
            signal_mapping={},
        )

    return ProtocolHint(
        protocol="generic_sync",
        confidence=0.75,
        rationale="Classified as generic clocked sequential RTL module.",
        signal_mapping={},
    )


def _run_yosys_stats(rtl_code: str, module_name: str) -> dict[str, Any]:
    """Optionally gather cell/FF counts via yowasp-yosys without failing analysis."""
    try:
        import subprocess
        import sys
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            rtl_file = tmp_path / f"{module_name}.sv"
            rtl_file.write_text(rtl_code, encoding="utf-8")
            stat_json = tmp_path / "stat.json"
            script = (
                f"read_verilog -sv {rtl_file.as_posix()}; "
                f"prep -top {module_name}; "
                f"tee -q -o {stat_json.as_posix()} stat -json"
            )
            proc = subprocess.run(
                [sys.executable, "-m", "yowasp_yosys", "-q", "-p", script],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            if proc.returncode == 0 and stat_json.is_file():
                raw = json.loads(stat_json.read_text(encoding="utf-8"))
                mod_stats = raw.get("modules", {}).get(f"\\{module_name}", {})
                return {
                    "num_wires": mod_stats.get("num_wires", 0),
                    "num_cells": mod_stats.get("num_cells", 0),
                    "cells_by_type": mod_stats.get("num_cells_by_type", {}),
                }
    except Exception:
        pass
    return {}


def analyze_rtl(
    rtl_code: str,
    filename: str = "dut.sv",
    top_module: Optional[str] = None,
    with_yosys: bool = True,
) -> RTLAnalysis:
    """Parse SystemVerilog/Verilog RTL with pyslang and extract full verification metadata."""
    sm = pyslang.SourceManager()
    tree = pyslang.syntax.SyntaxTree.fromText(rtl_code, sm, filename)
    comp = pyslang.ast.Compilation()
    comp.addSyntaxTree(tree)

    diags = comp.getAllDiagnostics()
    diag_text = pyslang.DiagnosticEngine.reportAll(sm, diags)
    diag_lines = [line.strip() for line in diag_text.splitlines() if line.strip()]

    root = comp.getRoot()
    instances = list(root.topInstances)
    if not instances:
        raise ValueError(
            "No Verilog/SystemVerilog module found in input RTL. "
            + (f"Diagnostics: {diag_text}" if diag_text else "")
        )

    inst = instances[0]
    if top_module:
        for candidate in instances:
            if candidate.name == top_module:
                inst = candidate
                break

    parameters: list[ParamSpec] = []
    ports: list[PortSpec] = []
    internal_signals: list[str] = []

    for member in inst.body:
        kind_str = str(member.kind)
        if kind_str == "SymbolKind.Parameter":
            val_str = ""
            try:
                val_str = str(member.value)
            except Exception:
                val_str = "0"
            parameters.append(
                ParamSpec(
                    name=member.name,
                    default_value=val_str,
                    type_str=str(member.type),
                )
            )
        elif kind_str in ("SymbolKind.Net", "SymbolKind.Variable"):
            internal_signals.append(member.name)

    for port in inst.body.portList:
        dir_str = str(port.direction)
        if "InOut" in dir_str:
            direction = "inout"
        elif "Out" in dir_str:
            direction = "output"
        else:
            direction = "input"

        type_str = str(port.type)
        width = int(getattr(port.type, "bitWidth", 1) or 1)
        is_signed = bool(getattr(port.type, "isSigned", False))
        msb, lsb = _extract_msb_lsb(type_str, width)
        role = _classify_port_role(port.name, direction, width)

        ports.append(
            PortSpec(
                name=port.name,
                direction=direction,  # type: ignore[arg-type]
                width=width,
                msb=msb,
                lsb=lsb,
                is_signed=is_signed,
                type_str=type_str,
                role=role,  # type: ignore[arg-type]
            )
        )

    port_names = {p.name for p in ports}
    internal_signals = [s for s in internal_signals if s not in port_names]

    clocks, resets = _detect_clocks_and_resets(rtl_code, ports)
    fsms = _detect_fsms(rtl_code, inst.body)
    protocol = _classify_protocol(inst.name, ports, clocks)
    yosys_summary = _run_yosys_stats(rtl_code, inst.name) if with_yosys else {}

    source_lang = "verilog" if filename.lower().endswith(".v") else "systemverilog"
    return RTLAnalysis(
        module_name=inst.name,
        source_language=source_lang,
        parameters=parameters,
        ports=ports,
        clocks=clocks,
        resets=resets,
        fsms=fsms,
        internal_signals=internal_signals,
        protocol=protocol,
        yosys_summary=yosys_summary,
        rtl_diagnostics=diag_lines,
        is_combinational=(len(clocks) == 0),
    )

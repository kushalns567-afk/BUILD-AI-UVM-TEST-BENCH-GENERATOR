"""End-to-end verification tests for AI UVM Testbench Generator."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from uvm_ai_gen.config import EXAMPLES_DIR, discover_toolchain
from uvm_ai_gen.models import GenerationRequest
from uvm_ai_gen.rtl_analyzer import analyze_rtl
from uvm_ai_gen.self_healer import run_uvm_generation_pipeline
from uvm_ai_gen.server import app


def test_toolchain_discovered() -> None:
    tc = discover_toolchain()
    assert tc.uvm_src_dir is not None and (tc.uvm_src_dir / "uvm_pkg.sv").is_file()
    assert tc.iverilog is not None and tc.iverilog.is_file()
    assert tc.vvp is not None and tc.vvp.is_file()


@pytest.mark.parametrize(
    ("filename", "expected_proto"),
    [
        ("sync_fifo.sv", "fifo"),
        ("apb_slave.sv", "apb"),
        ("uart_tx.sv", "uart"),
        ("alu_pipelined.sv", "alu"),
        ("round_robin_arbiter.sv", "arbiter"),
    ],
)
def test_rtl_analyzer_protocols(filename: str, expected_proto: str) -> None:
    rtl = (EXAMPLES_DIR / filename).read_text(encoding="utf-8")
    analysis = analyze_rtl(rtl, filename=filename, with_yosys=False)
    assert analysis.module_name == Path(filename).stem
    assert analysis.protocol.protocol == expected_proto
    assert len(analysis.ports) >= 5
    assert len(analysis.clocks) == 1
    assert len(analysis.resets) == 1


@pytest.mark.parametrize(
    "filename",
    [
        "sync_fifo.sv",
        "apb_slave.sv",
        "uart_tx.sv",
        "alu_pipelined.sv",
        "round_robin_arbiter.sv",
    ],
)
def test_full_uvm_pipeline_compile_and_simulate(filename: str) -> None:
    rtl = (EXAMPLES_DIR / filename).read_text(encoding="utf-8")
    resp = run_uvm_generation_pipeline(
        GenerationRequest(
            rtl_code=rtl,
            filename=filename,
            num_transactions=24,
            run_simulation=True,
            enable_self_heal=True,
        )
    )
    assert resp.validation.uvm_checked is True
    assert resp.validation.sv_compile_passed is True, resp.validation.summary
    assert resp.simulation.executed is True
    assert resp.simulation.passed is True, resp.simulation.stdout_log[-800:]
    assert resp.simulation.transactions_checked > 0
    assert resp.simulation.scoreboard_errors == 0
    assert resp.simulation.coverage is not None
    assert resp.simulation.coverage.toggle_coverage_pct > 50.0
    assert resp.simulation.coverage.functional_coverage_pct > 40.0
    assert resp.simulation.waveform is not None
    assert len(resp.simulation.waveform.signals) == len(resp.analysis.ports)


def test_generic_custom_rtl_pipeline() -> None:
    custom_rtl = """`timescale 1ns/1ps
module pulse_counter #(parameter int W = 8) (
    input  logic         clk,
    input  logic         rst_n,
    input  logic         en,
    input  logic         clear,
    output logic [W-1:0] q
);
    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) q <= '0;
        else if (clear) q <= '0;
        else if (en) q <= q + 1'b1;
    end
endmodule
"""
    resp = run_uvm_generation_pipeline(
        GenerationRequest(rtl_code=custom_rtl, filename="pulse_counter.sv", num_transactions=20)
    )
    assert resp.analysis.module_name == "pulse_counter"
    assert resp.validation.sv_compile_passed is True
    assert resp.simulation.passed is True
    assert resp.simulation.transactions_checked >= 20


def test_fastapi_endpoints() -> None:
    client = TestClient(app)
    h = client.get("/api/health")
    assert h.status_code == 200
    assert h.json()["status"] == "ok"

    ex = client.get("/api/examples")
    assert ex.status_code == 200
    examples = ex.json()
    assert len(examples) == 5

    gen = client.post(
        "/api/generate",
        json={
            "rtl_code": examples[0]["rtl_code"],
            "filename": examples[0]["filename"],
            "num_transactions": 16,
            "run_simulation": True,
        },
    )
    assert gen.status_code == 200
    body = gen.json()
    assert body["validation"]["sv_compile_passed"] is True
    assert body["simulation"]["passed"] is True

    z = client.get(f"/api/runs/{body['run_id']}/download")
    assert z.status_code == 200
    assert z.headers["content-type"] == "application/zip"

    vcd = client.get(f"/api/runs/{body['run_id']}/vcd")
    assert vcd.status_code == 200

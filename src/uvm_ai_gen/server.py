"""FastAPI backend server for AI UVM Testbench Generator Studio."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import __version__
from .config import EXAMPLES_DIR, RUNS_DIR, WEB_DIR, discover_toolchain
from .exporter import create_zip_bundle
from .models import GenerationRequest, GenerationResponse, RTLAnalysis
from .rtl_analyzer import analyze_rtl
from .self_healer import run_uvm_generation_pipeline
from .validator import format_sv_code

app = FastAPI(
    title="AI UVM Testbench Generator Studio",
    version=__version__,
    description="AI-driven IEEE 1800.2 UVM 1.2 & pyuvm testbench generator, validator, simulator, and self-healing studio.",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class AnalyzeRequest(BaseModel):
    rtl_code: str
    filename: str = "dut.sv"
    top_module: Optional[str] = None
    with_yosys: bool = True


class FormatRequest(BaseModel):
    code: str


EXAMPLE_METADATA = {
    "sync_fifo.sv": {
        "title": "Synchronous FIFO",
        "protocol": "FIFO",
        "prompt": "Verify full/empty backpressure, simultaneous read/write ordering, pointer wrap-around, and zero data loss.",
    },
    "apb_slave.sv": {
        "title": "AMBA APB3 Slave",
        "protocol": "APB3",
        "prompt": "Verify Setup/Access phase protocol, register write/readback across 0x00-0x0C, and PSLVERR on invalid addresses.",
    },
    "uart_tx.sv": {
        "title": "UART Transmitter",
        "protocol": "UART",
        "prompt": "Verify start bit, 8 LSB-first serial data bits, stop bit framing, and tx_busy/tx_done FSM transitions.",
    },
    "alu_pipelined.sv": {
        "title": "Pipelined 8-bit ALU",
        "protocol": "ALU",
        "prompt": "Sweep all 8 opcodes with carry, borrow, zero flag, and shift edge cases.",
    },
    "round_robin_arbiter.sv": {
        "title": "Round-Robin Arbiter",
        "protocol": "Arbiter",
        "prompt": "Verify one-hot0 grant mutual exclusion, no unrequested grants, and fair pointer rotation under contention.",
    },
}


@app.get("/api/health")
def health() -> dict[str, object]:
    tc = discover_toolchain()
    return {
        "status": "ok",
        "version": __version__,
        "toolchain": tc.status_dict(),
        "env_keys": {
            "gemini": bool(os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")),
            "openai": bool(os.environ.get("OPENAI_API_KEY")),
        },
    }


@app.get("/api/examples")
def list_examples() -> list[dict[str, str]]:
    if not EXAMPLES_DIR.is_dir():
        return []
    items = []
    for f in sorted(EXAMPLES_DIR.glob("*.sv")):
        meta = EXAMPLE_METADATA.get(
            f.name,
            {"title": f.stem, "protocol": "RTL", "prompt": "Full UVM functional verification."},
        )
        items.append(
            {
                "filename": f.name,
                "title": meta["title"],
                "protocol": meta["protocol"],
                "prompt": meta["prompt"],
                "rtl_code": f.read_text(encoding="utf-8"),
            }
        )
    return items


@app.post("/api/analyze", response_model=RTLAnalysis)
def api_analyze(req: AnalyzeRequest) -> RTLAnalysis:
    try:
        return analyze_rtl(
            rtl_code=req.rtl_code,
            filename=req.filename,
            top_module=req.top_module,
            with_yosys=req.with_yosys,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/generate", response_model=GenerationResponse)
def api_generate(req: GenerationRequest) -> GenerationResponse:
    try:
        return run_uvm_generation_pipeline(req)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Pipeline failed: {exc}") from exc


@app.post("/api/format")
def api_format(req: FormatRequest) -> dict[str, str]:
    return {"formatted": format_sv_code(req.code)}


@app.get("/api/runs/{run_id}/download")
def download_run_zip(run_id: str) -> Response:
    if not run_id.replace("_", "").isalnum():
        raise HTTPException(status_code=400, detail="Invalid run_id")
    run_dir = RUNS_DIR / run_id
    if not run_dir.is_dir():
        raise HTTPException(status_code=404, detail="Run not found")
    payload = create_zip_bundle(run_dir)
    return Response(
        content=payload,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="uvm_tb_{run_id}.zip"'},
    )


@app.get("/api/runs/{run_id}/vcd")
def download_run_vcd(run_id: str) -> FileResponse:
    if not run_id.replace("_", "").isalnum():
        raise HTTPException(status_code=400, detail="Invalid run_id")
    run_dir = RUNS_DIR / run_id
    vcds = list(run_dir.rglob("*.vcd"))
    if not vcds:
        raise HTTPException(status_code=404, detail="VCD waveform not found for this run")
    return FileResponse(
        path=vcds[0],
        media_type="application/octet-stream",
        filename=vcds[0].name,
    )


if WEB_DIR.is_dir():
    app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True), name="web")

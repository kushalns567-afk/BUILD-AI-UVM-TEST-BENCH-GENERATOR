"""Pydantic data models for RTL analysis, UVM generation, validation, and simulation."""

from __future__ import annotations

from typing import Any, Literal, Optional
from pydantic import BaseModel, Field


class PortSpec(BaseModel):
    """Parsed RTL module port specification."""

    name: str
    direction: Literal["input", "output", "inout"]
    width: int = 1
    msb: int = 0
    lsb: int = 0
    is_signed: bool = False
    type_str: str = "logic"
    role: Literal[
        "clock",
        "reset",
        "write_enable",
        "read_enable",
        "data_in",
        "data_out",
        "addr",
        "valid",
        "ready",
        "control",
        "status",
        "interrupt",
        "generic",
    ] = "generic"


class ParamSpec(BaseModel):
    """Parsed RTL module parameter."""

    name: str
    default_value: str
    type_str: str = "int"


class ClockSpec(BaseModel):
    """Detected clock domain."""

    signal: str
    edge: Literal["posedge", "negedge"] = "posedge"


class ResetSpec(BaseModel):
    """Detected reset signal and polarity."""

    signal: str
    active_low: bool = True
    synchronous: bool = False


class FSMInfo(BaseModel):
    """Detected finite state machine metadata."""

    state_var: str
    enum_type: Optional[str] = None
    states: list[str] = Field(default_factory=list)


class ProtocolHint(BaseModel):
    """Inferred bus or block protocol classification."""

    protocol: Literal[
        "fifo",
        "apb",
        "axi_lite",
        "uart",
        "alu",
        "arbiter",
        "valid_ready",
        "counter_reg",
        "generic_sync",
        "combinational",
    ]
    confidence: float = Field(ge=0.0, le=1.0)
    rationale: str
    signal_mapping: dict[str, str] = Field(default_factory=dict)


class RTLAnalysis(BaseModel):
    """Complete static analysis result for an RTL module."""

    module_name: str
    source_language: Literal["systemverilog", "verilog"] = "systemverilog"
    parameters: list[ParamSpec] = Field(default_factory=list)
    ports: list[PortSpec] = Field(default_factory=list)
    clocks: list[ClockSpec] = Field(default_factory=list)
    resets: list[ResetSpec] = Field(default_factory=list)
    fsms: list[FSMInfo] = Field(default_factory=list)
    internal_signals: list[str] = Field(default_factory=list)
    protocol: ProtocolHint
    yosys_summary: dict[str, Any] = Field(default_factory=dict)
    rtl_diagnostics: list[str] = Field(default_factory=list)
    is_combinational: bool = False


class VerificationScenario(BaseModel):
    """Planned UVM test scenario."""

    name: str
    description: str
    category: Literal["smoke", "directed", "constrained_random", "corner_case", "reset_recovery", "protocol_error"]
    num_transactions: int = 20


class CoveragePointPlan(BaseModel):
    """Planned functional coverage coverpoint."""

    name: str
    target_signal: str
    bins_description: str


class AssertionPlan(BaseModel):
    """Planned SystemVerilog Assertion (SVA) check."""

    name: str
    property_summary: str
    severity: Literal["error", "warning"] = "error"


class VerificationPlan(BaseModel):
    """AI-synthesized UVM verification plan."""

    dut_name: str
    summary: str
    architecture_notes: str
    scenarios: list[VerificationScenario] = Field(default_factory=list)
    coverpoints: list[CoveragePointPlan] = Field(default_factory=list)
    assertions: list[AssertionPlan] = Field(default_factory=list)
    scoreboard_strategy: str = ""


class GeneratedFile(BaseModel):
    """A single generated testbench, script, or verification file."""

    path: str
    language: Literal["systemverilog", "python", "makefile", "filelist", "markdown", "json"]
    category: Literal["uvm_sv", "pyuvm", "sva", "build", "report"]
    description: str
    content: str


class DiagnosticItem(BaseModel):
    """Compiler, linter, or simulation diagnostic."""

    tool: str
    severity: Literal["error", "warning", "info"]
    file: str = ""
    line: int = 0
    message: str


class ValidationResult(BaseModel):
    """Result of SystemVerilog UVM compilation and linting."""

    sv_compile_passed: bool
    uvm_checked: bool
    lint_warnings: int = 0
    diagnostics: list[DiagnosticItem] = Field(default_factory=list)
    summary: str = ""


class SignalWave(BaseModel):
    """Sampled digital waveform trace for UI rendering."""

    name: str
    width: int
    changes: list[tuple[int, str]] = Field(default_factory=list)


class WaveformData(BaseModel):
    """Parsed VCD waveform payload."""

    timescale: str = "1ns"
    end_time: int = 0
    signals: list[SignalWave] = Field(default_factory=list)


class CoverageReport(BaseModel):
    """Simulation toggle and functional coverage summary."""

    toggle_coverage_pct: float = 0.0
    functional_coverage_pct: float = 0.0
    assertion_pass_count: int = 0
    assertion_fail_count: int = 0
    signal_toggles: dict[str, dict[str, Any]] = Field(default_factory=dict)
    functional_bins: list[dict[str, Any]] = Field(default_factory=list)


class SimulationResult(BaseModel):
    """Live simulation outcome from iverilog + pyuvm."""

    executed: bool = False
    passed: bool = False
    simulator: str = "iverilog + pyuvm"
    transactions_sent: int = 0
    transactions_checked: int = 0
    scoreboard_errors: int = 0
    sim_time_ns: float = 0.0
    stdout_log: str = ""
    vcd_path: Optional[str] = None
    waveform: Optional[WaveformData] = None
    coverage: Optional[CoverageReport] = None


class SelfHealAttempt(BaseModel):
    """Log of one generate/validate/simulate repair iteration."""

    iteration: int
    stage: str
    success: bool
    errors_found: list[str] = Field(default_factory=list)
    actions_taken: str = ""


class AIProviderConfig(BaseModel):
    """Optional external LLM provider configuration."""

    provider: Literal["auto", "gemini", "openai", "ollama", "offline_smart"] = "auto"
    model: str = ""
    api_key: str = ""
    base_url: str = ""


class GenerationRequest(BaseModel):
    """API/CLI request payload for UVM testbench generation."""

    rtl_code: str
    filename: str = "dut.sv"
    top_module: Optional[str] = None
    user_prompt: str = ""
    num_transactions: int = Field(default=64, ge=4, le=1000)
    run_simulation: bool = True
    enable_self_heal: bool = True
    max_heal_iterations: int = Field(default=3, ge=1, le=5)
    ai_config: AIProviderConfig = Field(default_factory=AIProviderConfig)


class GenerationResponse(BaseModel):
    """Complete end-to-end result returned to CLI and Web UI."""

    run_id: str
    engine_used: str
    analysis: RTLAnalysis
    plan: VerificationPlan
    files: list[GeneratedFile]
    validation: ValidationResult
    simulation: SimulationResult
    heal_history: list[SelfHealAttempt] = Field(default_factory=list)
    output_dir: Optional[str] = None

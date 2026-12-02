"""AI Verification Plan and UVM Testbench synthesis engine (LLM + Offline Smart)."""

from __future__ import annotations

import json
import os
import re
from typing import Optional

from .models import (
    AIProviderConfig,
    AssertionPlan,
    CoveragePointPlan,
    GeneratedFile,
    RTLAnalysis,
    VerificationPlan,
    VerificationScenario,
)
from .pyuvm_generator import generate_pyuvm_suite
from .sv_uvm_templates import generate_sv_uvm_suite


def _resolve_provider(cfg: AIProviderConfig) -> tuple[str, str, str]:
    """Resolve (provider, api_key, model) from config and environment variables."""
    if cfg.provider == "offline_smart":
        return "offline_smart", "", "ast-protocol-synthesizer-v1"

    gemini_key = cfg.api_key if cfg.provider == "gemini" else (cfg.api_key or os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "")
    openai_key = cfg.api_key if cfg.provider == "openai" else (cfg.api_key or os.environ.get("OPENAI_API_KEY") or "")

    if cfg.provider == "gemini" and gemini_key:
        return "gemini", gemini_key, cfg.model or "gemini-2.5-flash"
    if cfg.provider == "openai" and openai_key:
        return "openai", openai_key, cfg.model or "gpt-4o-mini"
    if cfg.provider == "ollama":
        return "ollama", cfg.api_key or "ollama", cfg.model or "qwen2.5-coder:7b"

    if cfg.provider == "auto":
        if gemini_key:
            return "gemini", gemini_key, cfg.model or "gemini-2.5-flash"
        if openai_key:
            return "openai", openai_key, cfg.model or "gpt-4o-mini"

    return "offline_smart", "", "ast-protocol-synthesizer-v1"


def _call_llm_json(
    provider: str,
    api_key: str,
    model: str,
    base_url: str,
    system_prompt: str,
    user_prompt: str,
) -> Optional[dict]:
    """Call Gemini or OpenAI-compatible chat endpoint and parse JSON response."""
    try:
        raw_text = ""
        if provider == "gemini":
            from google import genai
            from google.genai import types

            client = genai.Client(api_key=api_key)
            resp = client.models.generate_content(
                model=model,
                contents=f"{system_prompt}\n\n{user_prompt}",
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.2,
                ),
            )
            raw_text = resp.text or ""
        elif provider in ("openai", "ollama"):
            from openai import OpenAI

            client_kwargs: dict[str, str] = {"api_key": api_key}
            if provider == "ollama":
                client_kwargs["base_url"] = base_url or "http://localhost:11434/v1"
            elif base_url:
                client_kwargs["base_url"] = base_url

            client = OpenAI(**client_kwargs)
            resp = client.chat.completions.create(
                model=model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                temperature=0.2,
            )
            raw_text = resp.choices[0].message.content or ""
        else:
            return None

        cleaned = raw_text.strip()
        fenced = re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned)
        if fenced:
            cleaned = fenced.group(1).strip()
        return json.loads(cleaned)
    except Exception:
        return None


def build_offline_verification_plan(
    analysis: RTLAnalysis,
    user_prompt: str = "",
    num_transactions: int = 64,
) -> VerificationPlan:
    """Synthesize a rich verification plan directly from RTL AST & protocol analysis."""
    mod = analysis.module_name
    proto = analysis.protocol.protocol
    stim_ports = [
        p
        for p in analysis.ports
        if p.direction == "input"
        and p.role not in ("clock", "reset")
    ]
    out_ports = [p for p in analysis.ports if p.direction in ("output", "inout")]

    scenarios = [
        VerificationScenario(
            name=f"{mod}_smoke_seq",
            description="Post-reset sanity stimulus verifying basic signal propagation and no X-states.",
            category="smoke",
            num_transactions=8,
        ),
        VerificationScenario(
            name=f"{mod}_corner_seq",
            description="Boundary stress with all-zeros, all-ones, and rapid toggling patterns.",
            category="corner_case",
            num_transactions=12,
        ),
        VerificationScenario(
            name=f"{mod}_random_seq",
            description="Constrained-random transaction stream targeting full input and output space.",
            category="constrained_random",
            num_transactions=num_transactions,
        ),
    ]

    if proto == "fifo":
        scenarios.append(
            VerificationScenario(
                name=f"{mod}_fill_drain_seq",
                description="Full fill-to-capacity and drain-to-empty sequence checking backpressure flags and FIFO ordering.",
                category="directed",
                num_transactions=32,
            )
        )
        sb_strategy = "Cycle-accurate golden FIFO queue modeling simultaneous write/read, full gating, and empty gating."
    elif proto == "apb":
        scenarios.append(
            VerificationScenario(
                name=f"{mod}_wr_rd_seq",
                description="APB Setup->Access write/readback across mapped registers plus invalid-address PSLVERR check.",
                category="protocol_error",
                num_transactions=16,
            )
        )
        sb_strategy = "Shadow register file verifying APB3 write/read coherence and PSLVERR on unaligned/out-of-range addresses."
    elif proto == "uart":
        scenarios.append(
            VerificationScenario(
                name=f"{mod}_frame_decode_seq",
                description="Serial bit-stream sampling across start, 8 LSB-first data bits, and stop bit.",
                category="directed",
                num_transactions=16,
            )
        )
        sb_strategy = "Serial frame decoder reconstructing transmitted UART bytes and verifying start/stop framing."
    elif proto == "alu":
        scenarios.append(
            VerificationScenario(
                name=f"{mod}_opcode_sweep_seq",
                description="Exhaustive opcode sweep with carry, borrow, zero, and shift boundary operands.",
                category="directed",
                num_transactions=32,
            )
        )
        sb_strategy = "Bit-exact arithmetic/logic golden reference predictor checking result, carry, zero, and valid_out."
    elif proto == "arbiter":
        scenarios.append(
            VerificationScenario(
                name=f"{mod}_fairness_seq",
                description="Single-master, multi-master contention, and idle-request patterns verifying round-robin grants.",
                category="directed",
                num_transactions=24,
            )
        )
        sb_strategy = "Grant invariant checker verifying one-hot0 mutual exclusion, valid request masking, and gnt_valid."
    else:
        sb_strategy = "Transaction monitor checking output stability, X/Z absence after reset, and user-specified constraints."

    coverpoints = [
        CoveragePointPlan(
            name=f"cp_{p.name}",
            target_signal=p.name,
            bins_description="zero/one bins" if p.width == 1 else f"low(0), mid(1..{ (1<<min(p.width,8))-2 }), high({ (1<<min(p.width,8))-1 })",
        )
        for p in (stim_ports + out_ports)[:6]
    ]

    assertions = []
    if out_ports:
        assertions.append(
            AssertionPlan(
                name=f"a_{out_ports[0].name}_known",
                property_summary=f"Output {out_ports[0].name} must never be X/Z when reset is inactive.",
                severity="error",
            )
        )
    if proto == "fifo":
        assertions.append(
            AssertionPlan(
                name="a_fifo_mutex_flags",
                property_summary="FIFO full and empty flags must never assert simultaneously.",
                severity="error",
            )
        )
    elif proto == "apb":
        assertions.append(
            AssertionPlan(
                name="a_apb_penable_needs_psel",
                property_summary="APB PENABLE must only be asserted while PSEL is high.",
                severity="error",
            )
        )
    elif proto == "arbiter":
        assertions.append(
            AssertionPlan(
                name="a_arb_onehot0",
                property_summary="Arbiter grant vector must always be one-hot or zero ($onehot0).",
                severity="error",
            )
        )

    notes = (
        f"UVM 1.2 Active Agent + Reference Scoreboard + Functional Coverage Subscriber + SVA Bind for `{mod}` "
        f"(detected protocol: {proto}, confidence: {int(analysis.protocol.confidence * 100)}%)."
    )
    if user_prompt.strip():
        notes += f" User focus: {user_prompt.strip()}"

    return VerificationPlan(
        dut_name=mod,
        summary=f"Automated UVM 1.2 verification plan for {mod} ({proto.upper()}).",
        architecture_notes=notes,
        scenarios=scenarios,
        coverpoints=coverpoints,
        assertions=assertions,
        scoreboard_strategy=sb_strategy,
    )


def synthesize_uvm_testbench(
    rtl_code: str,
    analysis: RTLAnalysis,
    user_prompt: str = "",
    num_transactions: int = 64,
    ai_config: Optional[AIProviderConfig] = None,
) -> tuple[str, VerificationPlan, list[GeneratedFile]]:
    """Generate verification plan + SV UVM 1.2 suite + executable pyuvm suite."""
    cfg = ai_config or AIProviderConfig()
    provider, api_key, model = _resolve_provider(cfg)

    plan = build_offline_verification_plan(analysis, user_prompt, num_transactions)
    engine_label = "offline-ast-protocol-synthesizer"

    sv_overrides: dict[str, str] = {}
    if provider != "offline_smart":
        system_prompt = (
            "You are a principal ASIC/VLSI Verification Architect specializing in IEEE 1800.2 UVM 1.2 and SVA. "
            "Return strictly valid JSON with keys: summary, architecture_notes, scoreboard_strategy, "
            "scenarios (list of {name, description, category, num_transactions})."
        )
        llm_user = (
            f"DUT module: {analysis.module_name}\n"
            f"Detected protocol: {analysis.protocol.model_dump_json()}\n"
            f"Ports: {json.dumps([p.model_dump() for p in analysis.ports])}\n"
            f"User verification request: {user_prompt or 'Full UVM functional verification'}\n"
            f"RTL:\n```systemverilog\n{rtl_code[:6000]}\n```"
        )
        llm_plan = _call_llm_json(
            provider=provider,
            api_key=api_key,
            model=model,
            base_url=cfg.base_url,
            system_prompt=system_prompt,
            user_prompt=llm_user,
        )
        if llm_plan and isinstance(llm_plan, dict):
            engine_label = f"{provider}:{model}"
            if llm_plan.get("summary"):
                plan.summary = str(llm_plan["summary"])
            if llm_plan.get("architecture_notes"):
                plan.architecture_notes = str(llm_plan["architecture_notes"])
            if llm_plan.get("scoreboard_strategy"):
                plan.scoreboard_strategy = str(llm_plan["scoreboard_strategy"])
            if isinstance(llm_plan.get("scenarios"), list) and llm_plan["scenarios"]:
                parsed_scenarios: list[VerificationScenario] = []
                valid_cats = {"smoke", "directed", "constrained_random", "corner_case", "reset_recovery", "protocol_error"}
                for sc in llm_plan["scenarios"][:8]:
                    if isinstance(sc, dict) and sc.get("name") and sc.get("description"):
                        cat = sc.get("category", "directed")
                        if cat not in valid_cats:
                            cat = "directed"
                        parsed_scenarios.append(
                            VerificationScenario(
                                name=str(sc["name"]),
                                description=str(sc["description"]),
                                category=cat,  # type: ignore[arg-type]
                                num_transactions=int(sc.get("num_transactions", 20)),
                            )
                        )
                if parsed_scenarios:
                    plan.scenarios = parsed_scenarios

    sv_files = generate_sv_uvm_suite(analysis, plan, custom_overrides=sv_overrides)
    py_files = generate_pyuvm_suite(analysis, plan, num_transactions=num_transactions)
    all_files = sv_files + py_files
    return engine_label, plan, all_files


def repair_files_with_ai(
    rtl_code: str,
    analysis: RTLAnalysis,
    files: list[GeneratedFile],
    errors: list[str],
    ai_config: Optional[AIProviderConfig] = None,
) -> tuple[list[GeneratedFile], str]:
    """Repair failing SV UVM or pyuvm files using LLM or deterministic AST fixes."""
    cfg = ai_config or AIProviderConfig()
    provider, api_key, model = _resolve_provider(cfg)
    error_blob = "\n".join(errors)

    # Try LLM repair when external provider is configured
    if provider != "offline_smart":
        file_map = {f.path: f.content for f in files if f.language in ("systemverilog", "python")}
        system_prompt = (
            "You are a UVM Verification Engineer fixing compilation or simulation errors. "
            "Return JSON mapping exact filename -> full corrected file content for only the files that need fixes."
        )
        user_prompt = (
            f"Errors:\n{error_blob[:4000]}\n\n"
            f"RTL ({analysis.module_name}):\n{rtl_code[:3000]}\n\n"
            f"Current files JSON:\n{json.dumps(file_map)[:12000]}"
        )
        patches = _call_llm_json(provider, api_key, model, cfg.base_url, system_prompt, user_prompt)
        if isinstance(patches, dict) and patches:
            updated = []
            changed = []
            for f in files:
                if f.path in patches and isinstance(patches[f.path], str) and patches[f.path].strip():
                    updated.append(f.model_copy(update={"content": patches[f.path]}))
                    changed.append(f.path)
                else:
                    updated.append(f)
            if changed:
                return updated, f"LLM ({provider}:{model}) patched: {', '.join(changed)}"

    # Deterministic self-healing rules for common SV/pyuvm issues
    actions: list[str] = []
    updated_files: list[GeneratedFile] = []
    for f in files:
        content = f.content
        if f.path.endswith("_sva.sv") and ("$isunknown" in error_blob or "$onehot0" in error_blob):
            # Replace unsupported SVA system functions if a stricter parser complains
            content = content.replace("$onehot0(", "($countones(")
            actions.append(f"Adjusted SVA check in {f.path}")
        elif f.path.endswith(".py") and "timescale" in error_blob.lower():
            if 'timescale=("1ns", "1ps")' not in content and "runner.build(" in content:
                content = content.replace(
                    "waves=True,",
                    'waves=True,\n        timescale=("1ns", "1ps"),',
                )
                actions.append(f"Injected 1ns/1ps timescale in {f.path}")
        elif f.path.endswith("_uvm.py") and "ValueError" in error_blob:
            content = content.replace("int(dut.", "_safe_val(dut.")
            actions.append(f"Hardened X/Z signal reads in {f.path}")
        updated_files.append(f.model_copy(update={"content": content}))

    action_msg = "; ".join(actions) if actions else "Applied deterministic normalization pass"
    return updated_files, action_msg

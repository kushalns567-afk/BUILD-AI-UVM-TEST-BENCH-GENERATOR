"""IEEE 1800.2 / Accellera UVM 1.2 SystemVerilog testbench generator."""

from __future__ import annotations

from typing import Optional

from .models import GeneratedFile, PortSpec, RTLAnalysis, VerificationPlan


def _sv_width_decl(port: PortSpec) -> str:
    """Format SystemVerilog packed width declaration for a port."""
    if port.width <= 1:
        return ""
    return f"[{port.msb}:{port.lsb}] "


def _primary_clk(analysis: RTLAnalysis) -> str:
    return analysis.clocks[0].signal if analysis.clocks else "tb_clk"


def _primary_rst(analysis: RTLAnalysis) -> tuple[Optional[str], bool]:
    if analysis.resets:
        return analysis.resets[0].signal, analysis.resets[0].active_low
    return None, True


def _stimulus_ports(analysis: RTLAnalysis) -> list[PortSpec]:
    clk_names = {c.signal for c in analysis.clocks}
    rst_names = {r.signal for r in analysis.resets}
    return [
        p
        for p in analysis.ports
        if p.direction == "input" and p.name not in clk_names and p.name not in rst_names
    ]


def _output_ports(analysis: RTLAnalysis) -> list[PortSpec]:
    return [p for p in analysis.ports if p.direction in ("output", "inout")]


def _generate_interface(analysis: RTLAnalysis) -> str:
    mod = analysis.module_name
    clk = _primary_clk(analysis)
    rst, active_low = _primary_rst(analysis)

    if_args = [f"input logic {clk}"]
    if rst:
        if_args.append(f"input logic {rst}")

    other_ports = [
        p
        for p in analysis.ports
        if p.name != clk and p.name != rst
    ]
    sig_decls = "\n".join(
        f"    logic {_sv_width_decl(p)}{p.name};" for p in other_ports
    )

    drv_cb_lines = []
    mon_cb_lines = []
    for p in other_ports:
        if p.direction == "input":
            drv_cb_lines.append(f"        output {p.name};")
            mon_cb_lines.append(f"        input  {p.name};")
        else:
            drv_cb_lines.append(f"        input  {p.name};")
            mon_cb_lines.append(f"        input  {p.name};")

    rst_init = "\n".join(
        f"        {p.name} <= '0;" for p in other_ports if p.direction == "input"
    )
    wait_rst = (
        f"        wait ({rst} === 1'b{1 if active_low else 0});"
        if rst
        else f"        @(posedge {clk});"
    )

    return f"""`ifndef {mod.upper()}_IF_SV
`define {mod.upper()}_IF_SV
`timescale 1ns/1ps

interface {mod}_if ({", ".join(if_args)});
{sig_decls}

    clocking drv_cb @(posedge {clk});
        default input #1step output #1ns;
{chr(10).join(drv_cb_lines)}
    endclocking

    clocking mon_cb @(posedge {clk});
        default input #1step output #1ns;
{chr(10).join(mon_cb_lines)}
    endclocking

    modport DRV (clocking drv_cb, input {clk}{f", input {rst}" if rst else ""});
    modport MON (clocking mon_cb, input {clk}{f", input {rst}" if rst else ""});

    task automatic reset_signals();
{rst_init if rst_init else "        // No non-clock inputs"}
    endtask

    task automatic wait_for_reset_release();
{wait_rst}
        @(posedge {clk});
    endtask
endinterface : {mod}_if

`endif
"""


def _generate_seq_item(analysis: RTLAnalysis) -> str:
    mod = analysis.module_name
    stim = _stimulus_ports(analysis)
    outs = _output_ports(analysis)

    rand_decls = "\n".join(
        f"    rand logic {_sv_width_decl(p)}{p.name};" for p in stim
    )
    out_decls = "\n".join(
        f"    logic {_sv_width_decl(p)}{p.name};" for p in outs
    )

    uvm_fields = []
    for p in stim + outs:
        uvm_fields.append(f"        `uvm_field_int({p.name}, UVM_ALL_ON)")

    # Protocol-aware constraints
    constraints: list[str] = []
    proto = analysis.protocol.protocol
    sig_map = analysis.protocol.signal_mapping
    if proto == "apb":
        paddr = sig_map.get("paddr", "paddr")
        psel = sig_map.get("psel", "psel")
        penable = sig_map.get("penable", "penable")
        constraints.append(
            f"""    constraint c_apb_legal {{
        {psel} inside {{1'b0, 1'b1}};
        {penable} inside {{1'b0, 1'b1}};
        soft {paddr}[1:0] == 2'b00;
        soft {paddr} < 16;
    }}"""
        )
    elif proto == "fifo":
        wr_en = sig_map.get("wr_en", "wr_en")
        rd_en = sig_map.get("rd_en", "rd_en")
        constraints.append(
            f"""    constraint c_fifo_activity {{
        ({wr_en} || {rd_en}) dist {{1'b1 := 85, 1'b0 := 15}};
    }}"""
        )
    elif proto == "alu":
        valid_in = sig_map.get("valid_in")
        if valid_in:
            constraints.append(
                f"""    constraint c_alu_valid {{
        soft {valid_in} == 1'b1;
    }}"""
            )
    elif proto == "arbiter":
        req = sig_map.get("req", "req")
        constraints.append(
            f"""    constraint c_arbiter_req {{
        {req} != '0;
    }}"""
        )

    sprint_parts = [f"{p.name}=0x%0h" for p in (stim + outs)[:6]]
    sprint_args = ", ".join(p.name for p in (stim + outs)[:6])

    return f"""`ifndef {mod.upper()}_SEQ_ITEM_SV
`define {mod.upper()}_SEQ_ITEM_SV

class {mod}_seq_item extends uvm_sequence_item;
    // Randomized stimulus fields
{rand_decls if rand_decls else "    // No non-clock input ports"}

    // Observed DUT response fields
{out_decls if out_decls else "    // No output ports"}

    rand int unsigned idle_cycles;
    constraint c_default_idle {{
        soft idle_cycles inside {{[0:2]}};
    }}

{chr(10).join(constraints)}

    `uvm_object_utils_begin({mod}_seq_item)
{chr(10).join(uvm_fields)}
        `uvm_field_int(idle_cycles, UVM_DEFAULT)
    `uvm_object_utils_end

    function new(string name = "{mod}_seq_item");
        super.new(name);
    endfunction

    virtual function string convert2string();
        return $sformatf("{mod}_item: {' '.join(sprint_parts)}"{f", {sprint_args}" if sprint_args else ""});
    endfunction
endclass : {mod}_seq_item

`endif
"""


def _generate_seq_lib(analysis: RTLAnalysis, plan: VerificationPlan) -> str:
    mod = analysis.module_name
    stim = _stimulus_ports(analysis)
    proto = analysis.protocol.protocol
    sig_map = analysis.protocol.signal_mapping

    zero_assigns = "\n".join(f"            req.{p.name} = '0;" for p in stim)
    max_assigns = "\n".join(f"            req.{p.name} = '1;" for p in stim)

    extra_seq = ""
    if proto == "apb":
        pwrite = sig_map.get("pwrite", "pwrite")
        paddr = sig_map.get("paddr", "paddr")
        pwdata = sig_map.get("pwdata", "pwdata")
        psel = sig_map.get("psel", "psel")
        penable = sig_map.get("penable", "penable")
        extra_seq = f"""
class {mod}_wr_rd_seq extends {mod}_base_seq;
    `uvm_object_utils({mod}_wr_rd_seq)

    function new(string name = "{mod}_wr_rd_seq");
        super.new(name);
    endfunction

    virtual task body();
        for (int addr_idx = 0; addr_idx < 4; addr_idx++) begin
            // Write phase
            req = {mod}_seq_item::type_id::create($sformatf("wr_%0d", addr_idx));
            start_item(req);
            if (!req.randomize() with {{
                {psel} == 1'b1;
                {penable} == 1'b1;
                {pwrite} == 1'b1;
                {paddr} == (addr_idx * 4);
            }}) `uvm_error("SEQ", "Randomization failed")
            finish_item(req);

            // Readback phase
            req = {mod}_seq_item::type_id::create($sformatf("rd_%0d", addr_idx));
            start_item(req);
            if (!req.randomize() with {{
                {psel} == 1'b1;
                {penable} == 1'b1;
                {pwrite} == 1'b0;
                {paddr} == (addr_idx * 4);
            }}) `uvm_error("SEQ", "Randomization failed")
            finish_item(req);
        end
    endtask
endclass : {mod}_wr_rd_seq
"""
    elif proto == "fifo":
        wr_en = sig_map.get("wr_en", "wr_en")
        rd_en = sig_map.get("rd_en", "rd_en")
        extra_seq = f"""
class {mod}_fill_drain_seq extends {mod}_base_seq;
    `uvm_object_utils({mod}_fill_drain_seq)

    function new(string name = "{mod}_fill_drain_seq");
        super.new(name);
    endfunction

    virtual task body();
        repeat (16) begin
            req = {mod}_seq_item::type_id::create("fill_req");
            start_item(req);
            if (!req.randomize() with {{ {wr_en} == 1'b1; {rd_en} == 1'b0; }})
                `uvm_error("SEQ", "Fill randomization failed")
            finish_item(req);
        end
        repeat (16) begin
            req = {mod}_seq_item::type_id::create("drain_req");
            start_item(req);
            if (!req.randomize() with {{ {wr_en} == 1'b0; {rd_en} == 1'b1; }})
                `uvm_error("SEQ", "Drain randomization failed")
            finish_item(req);
        end
    endtask
endclass : {mod}_fill_drain_seq
"""

    num_rand = max((s.num_transactions for s in plan.scenarios if s.category == "constrained_random"), default=40)

    return f"""`ifndef {mod.upper()}_SEQ_LIB_SV
`define {mod.upper()}_SEQ_LIB_SV

class {mod}_base_seq extends uvm_sequence #({mod}_seq_item);
    `uvm_object_utils({mod}_base_seq)

    int unsigned num_items = {num_rand};

    function new(string name = "{mod}_base_seq");
        super.new(name);
    endfunction
endclass : {mod}_base_seq

class {mod}_smoke_seq extends {mod}_base_seq;
    `uvm_object_utils({mod}_smoke_seq)

    function new(string name = "{mod}_smoke_seq");
        super.new(name);
    endfunction

    virtual task body();
        repeat (8) begin
            req = {mod}_seq_item::type_id::create("smoke_req");
            start_item(req);
            if (!req.randomize()) `uvm_error("SEQ", "Smoke randomization failed")
            finish_item(req);
        end
    endtask
endclass : {mod}_smoke_seq

class {mod}_random_seq extends {mod}_base_seq;
    `uvm_object_utils({mod}_random_seq)

    function new(string name = "{mod}_random_seq");
        super.new(name);
    endfunction

    virtual task body();
        repeat (num_items) begin
            req = {mod}_seq_item::type_id::create("rand_req");
            start_item(req);
            if (!req.randomize()) `uvm_error("SEQ", "Randomization failed")
            finish_item(req);
        end
    endtask
endclass : {mod}_random_seq

class {mod}_corner_seq extends {mod}_base_seq;
    `uvm_object_utils({mod}_corner_seq)

    function new(string name = "{mod}_corner_seq");
        super.new(name);
    endfunction

    virtual task body();
        // All-zeros corner case
        req = {mod}_seq_item::type_id::create("corner_zero");
        start_item(req);
{zero_assigns if zero_assigns else "        // No inputs"}
        req.idle_cycles = 0;
        finish_item(req);

        // All-ones corner case
        req = {mod}_seq_item::type_id::create("corner_max");
        start_item(req);
{max_assigns if max_assigns else "        // No inputs"}
        req.idle_cycles = 0;
        finish_item(req);
    endtask
endclass : {mod}_corner_seq
{extra_seq}
`endif
"""


def _generate_sequencer(analysis: RTLAnalysis) -> str:
    mod = analysis.module_name
    return f"""`ifndef {mod.upper()}_SEQUENCER_SV
`define {mod.upper()}_SEQUENCER_SV

class {mod}_sequencer extends uvm_sequencer #({mod}_seq_item);
    `uvm_component_utils({mod}_sequencer)

    function new(string name = "{mod}_sequencer", uvm_component parent = null);
        super.new(name, parent);
    endfunction
endclass : {mod}_sequencer

`endif
"""


def _generate_driver(analysis: RTLAnalysis) -> str:
    mod = analysis.module_name
    stim = _stimulus_ports(analysis)
    clk = _primary_clk(analysis)
    proto = analysis.protocol.protocol
    sig_map = analysis.protocol.signal_mapping

    drive_lines = "\n".join(
        f"        vif.drv_cb.{p.name} <= item.{p.name};" for p in stim
    )

    if proto == "apb":
        psel = sig_map.get("psel", "psel")
        penable = sig_map.get("penable", "penable")
        pwrite = sig_map.get("pwrite", "pwrite")
        paddr = sig_map.get("paddr", "paddr")
        pwdata = sig_map.get("pwdata", "pwdata")
        pready = sig_map.get("pready", "pready")
        drive_task = f"""    virtual task drive_item({mod}_seq_item item);
        // APB Setup Phase
        @(vif.drv_cb);
        vif.drv_cb.{psel}    <= 1'b1;
        vif.drv_cb.{penable} <= 1'b0;
        vif.drv_cb.{pwrite}  <= item.{pwrite};
        vif.drv_cb.{paddr}   <= item.{paddr};
        vif.drv_cb.{pwdata}  <= item.{pwdata};

        // APB Access Phase
        @(vif.drv_cb);
        vif.drv_cb.{penable} <= 1'b1;
        do begin
            @(vif.drv_cb);
        end while (vif.mon_cb.{pready} !== 1'b1);

        // Return to IDLE
        vif.drv_cb.{psel}    <= 1'b0;
        vif.drv_cb.{penable} <= 1'b0;
    endtask"""
    else:
        drive_task = f"""    virtual task drive_item({mod}_seq_item item);
        @(vif.drv_cb);
{drive_lines if drive_lines else "        // No inputs to drive"}
        repeat (item.idle_cycles) @(posedge vif.{clk});
    endtask"""

    return f"""`ifndef {mod.upper()}_DRIVER_SV
`define {mod.upper()}_DRIVER_SV

class {mod}_driver extends uvm_driver #({mod}_seq_item);
    `uvm_component_utils({mod}_driver)

    virtual {mod}_if vif;

    function new(string name = "{mod}_driver", uvm_component parent = null);
        super.new(name, parent);
    endfunction

    virtual function void build_phase(uvm_phase phase);
        super.build_phase(phase);
        if (!uvm_config_db#(virtual {mod}_if)::get(this, "", "vif", vif)) begin
            `uvm_fatal("NOVIF", "Virtual interface {mod}_if not found in config_db")
        end
    endfunction

    virtual task run_phase(uvm_phase phase);
        {mod}_seq_item req_item;
        vif.reset_signals();
        vif.wait_for_reset_release();
        forever begin
            seq_item_port.get_next_item(req_item);
            drive_item(req_item);
            seq_item_port.item_done();
        end
    endtask

{drive_task}
endclass : {mod}_driver

`endif
"""


def _generate_monitor(analysis: RTLAnalysis) -> str:
    mod = analysis.module_name
    stim = _stimulus_ports(analysis)
    outs = _output_ports(analysis)
    rst, active_low = _primary_rst(analysis)

    sample_lines = "\n".join(
        f"            pkt.{p.name} = vif.mon_cb.{p.name};" for p in stim + outs
    )
    rst_guard = (
        f"            if (vif.{rst} !== 1'b{1 if active_low else 0}) continue;"
        if rst
        else ""
    )

    return f"""`ifndef {mod.upper()}_MONITOR_SV
`define {mod.upper()}_MONITOR_SV

class {mod}_monitor extends uvm_monitor;
    `uvm_component_utils({mod}_monitor)

    virtual {mod}_if vif;
    uvm_analysis_port #({mod}_seq_item) ap;

    function new(string name = "{mod}_monitor", uvm_component parent = null);
        super.new(name, parent);
        ap = new("ap", this);
    endfunction

    virtual function void build_phase(uvm_phase phase);
        super.build_phase(phase);
        if (!uvm_config_db#(virtual {mod}_if)::get(this, "", "vif", vif)) begin
            `uvm_fatal("NOVIF", "Virtual interface {mod}_if not found in config_db")
        end
    endfunction

    virtual task run_phase(uvm_phase phase);
        {mod}_seq_item pkt;
        vif.wait_for_reset_release();
        forever begin
            @(vif.mon_cb);
{rst_guard}
            pkt = {mod}_seq_item::type_id::create("mon_pkt");
{sample_lines}
            ap.write(pkt);
        end
    endtask
endclass : {mod}_monitor

`endif
"""


def _generate_agent(analysis: RTLAnalysis) -> str:
    mod = analysis.module_name
    return f"""`ifndef {mod.upper()}_AGENT_SV
`define {mod.upper()}_AGENT_SV

class {mod}_agent extends uvm_agent;
    `uvm_component_utils({mod}_agent)

    {mod}_sequencer sqr;
    {mod}_driver    drv;
    {mod}_monitor   mon;

    function new(string name = "{mod}_agent", uvm_component parent = null);
        super.new(name, parent);
    endfunction

    virtual function void build_phase(uvm_phase phase);
        super.build_phase(phase);
        mon = {mod}_monitor::type_id::create("mon", this);
        if (get_is_active() == UVM_ACTIVE) begin
            sqr = {mod}_sequencer::type_id::create("sqr", this);
            drv = {mod}_driver::type_id::create("drv", this);
        end
    endfunction

    virtual function void connect_phase(uvm_phase phase);
        super.connect_phase(phase);
        if (get_is_active() == UVM_ACTIVE) begin
            drv.seq_item_port.connect(sqr.seq_item_export);
        end
    endfunction
endclass : {mod}_agent

`endif
"""


def _generate_scoreboard(analysis: RTLAnalysis, plan: VerificationPlan) -> str:
    mod = analysis.module_name
    proto = analysis.protocol.protocol
    sig_map = analysis.protocol.signal_mapping
    outs = _output_ports(analysis)

    x_check_lines = "\n".join(
        f'        if ($isunknown(pkt.{p.name})) `uvm_warning("SB_X", "Unknown X/Z observed on {p.name}")'
        for p in outs[:4]
    )

    ref_model_body = ""
    if proto == "fifo":
        wr_en = sig_map.get("wr_en", "wr_en")
        rd_en = sig_map.get("rd_en", "rd_en")
        din = sig_map.get("din", "din")
        dout = sig_map.get("dout", "dout")
        full = sig_map.get("full", "full")
        empty = sig_map.get("empty", "empty")
        ref_model_body = f"""    bit [63:0] ref_queue[$];

    virtual function void check_protocol({mod}_seq_item pkt);
        if (pkt.{wr_en} && !pkt.{full}) begin
            ref_queue.push_back(pkt.{din});
        end
        if (pkt.{rd_en} && !pkt.{empty}) begin
            if (ref_queue.size() > 0) begin
                bit [63:0] exp_data = ref_queue.pop_front();
                if (pkt.{dout} !== exp_data[$bits(pkt.{dout})-1:0]) begin
                    error_count++;
                    `uvm_error("SB_MISMATCH", $sformatf("FIFO dout mismatch: exp=0x%0h got=0x%0h", exp_data, pkt.{dout}))
                end
            end
        end
    endfunction"""
    elif proto == "apb":
        psel = sig_map.get("psel", "psel")
        penable = sig_map.get("penable", "penable")
        pwrite = sig_map.get("pwrite", "pwrite")
        paddr = sig_map.get("paddr", "paddr")
        pwdata = sig_map.get("pwdata", "pwdata")
        prdata = sig_map.get("prdata", "prdata")
        ref_model_body = f"""    bit [31:0] ref_regs[int];

    virtual function void check_protocol({mod}_seq_item pkt);
        if (pkt.{psel} && pkt.{penable}) begin
            if (pkt.{pwrite}) begin
                ref_regs[pkt.{paddr}] = pkt.{pwdata};
            end else if (ref_regs.exists(pkt.{paddr})) begin
                if (pkt.{prdata} !== ref_regs[pkt.{paddr}]) begin
                    error_count++;
                    `uvm_error("SB_MISMATCH", $sformatf("APB addr 0x%0h mismatch: exp=0x%0h got=0x%0h", pkt.{paddr}, ref_regs[pkt.{paddr}], pkt.{prdata}))
                end
            end
        end
    endfunction"""
    else:
        ref_model_body = f"""    virtual function void check_protocol({mod}_seq_item pkt);
        // Reference model check hook for {proto} ({plan.scoreboard_strategy})
{x_check_lines if x_check_lines else "        // Checked transaction receipt"}
    endfunction"""

    return f"""`ifndef {mod.upper()}_SCOREBOARD_SV
`define {mod.upper()}_SCOREBOARD_SV

class {mod}_scoreboard extends uvm_scoreboard;
    `uvm_component_utils({mod}_scoreboard)

    uvm_analysis_imp #({mod}_seq_item, {mod}_scoreboard) item_collected_export;

    int unsigned checked_count = 0;
    int unsigned error_count   = 0;

    function new(string name = "{mod}_scoreboard", uvm_component parent = null);
        super.new(name, parent);
        item_collected_export = new("item_collected_export", this);
    endfunction

{ref_model_body}

    virtual function void write({mod}_seq_item pkt);
        checked_count++;
        check_protocol(pkt);
    endfunction

    virtual function void report_phase(uvm_phase phase);
        super.report_phase(phase);
        `uvm_info("SCOREBOARD",
            $sformatf("Verification Summary: checked=%0d errors=%0d", checked_count, error_count),
            UVM_LOW)
        if (error_count > 0) begin
            `uvm_error("SCOREBOARD", $sformatf("FAILED with %0d scoreboard errors", error_count))
        end
    endfunction
endclass : {mod}_scoreboard

`endif
"""


def _generate_coverage(analysis: RTLAnalysis) -> str:
    mod = analysis.module_name
    stim = _stimulus_ports(analysis)
    outs = _output_ports(analysis)

    cov_ports = (stim + outs)[:6]
    cp_blocks = []
    for p in cov_ports:
        if p.width == 1:
            cp_blocks.append(
                f"        cp_{p.name}: coverpoint sampled_item.{p.name} {{ bins zero = {{1'b0}}; bins one = {{1'b1}}; }}"
            )
        else:
            cp_blocks.append(
                f"        cp_{p.name}: coverpoint sampled_item.{p.name} {{ bins low = {{0}}; bins mid = {{[1:(1<<{min(p.width, 8)})-2]}}; bins high = {{(1<<{min(p.width, 8)})-1}}; }}"
            )

    if len(cov_ports) >= 2:
        p0, p1 = cov_ports[0], cov_ports[1]
        if p0.width <= 4 and p1.width <= 4:
            cp_blocks.append(f"        cx_{p0.name}_{p1.name}: cross cp_{p0.name}, cp_{p1.name};")

    return f"""`ifndef {mod.upper()}_COVERAGE_SV
`define {mod.upper()}_COVERAGE_SV

class {mod}_coverage extends uvm_subscriber #({mod}_seq_item);
    `uvm_component_utils({mod}_coverage)

    {mod}_seq_item sampled_item;

    covergroup cg_{mod};
        option.per_instance = 1;
{chr(10).join(cp_blocks)}
    endgroup

    function new(string name = "{mod}_coverage", uvm_component parent = null);
        super.new(name, parent);
        cg_{mod} = new();
    endfunction

    virtual function void write({mod}_seq_item t);
        sampled_item = t;
        cg_{mod}.sample();
    endfunction

    virtual function void report_phase(uvm_phase phase);
        super.report_phase(phase);
        `uvm_info("COVERAGE",
            $sformatf("Functional coverage for {mod}: %0.2f%%", cg_{mod}.get_inst_coverage()),
            UVM_LOW)
    endfunction
endclass : {mod}_coverage

`endif
"""


def _generate_env(analysis: RTLAnalysis) -> str:
    mod = analysis.module_name
    return f"""`ifndef {mod.upper()}_ENV_SV
`define {mod.upper()}_ENV_SV

class {mod}_env extends uvm_env;
    `uvm_component_utils({mod}_env)

    {mod}_agent      agt;
    {mod}_scoreboard sb;
    {mod}_coverage   cov;

    function new(string name = "{mod}_env", uvm_component parent = null);
        super.new(name, parent);
    endfunction

    virtual function void build_phase(uvm_phase phase);
        super.build_phase(phase);
        agt = {mod}_agent::type_id::create("agt", this);
        sb  = {mod}_scoreboard::type_id::create("sb", this);
        cov = {mod}_coverage::type_id::create("cov", this);
    endfunction

    virtual function void connect_phase(uvm_phase phase);
        super.connect_phase(phase);
        agt.mon.ap.connect(sb.item_collected_export);
        agt.mon.ap.connect(cov.analysis_export);
    endfunction
endclass : {mod}_env

`endif
"""


def _generate_test(analysis: RTLAnalysis) -> str:
    mod = analysis.module_name
    proto = analysis.protocol.protocol

    extra_seq_decl = ""
    extra_seq_call = ""
    if proto == "apb":
        extra_seq_decl = f"\n        {mod}_wr_rd_seq wr_rd_seq;"
        extra_seq_call = f"""
        wr_rd_seq = {mod}_wr_rd_seq::type_id::create("wr_rd_seq");
        wr_rd_seq.start(env.agt.sqr);"""
    elif proto == "fifo":
        extra_seq_decl = f"\n        {mod}_fill_drain_seq fd_seq;"
        extra_seq_call = f"""
        fd_seq = {mod}_fill_drain_seq::type_id::create("fd_seq");
        fd_seq.start(env.agt.sqr);"""

    return f"""`ifndef {mod.upper()}_TEST_SV
`define {mod.upper()}_TEST_SV

class {mod}_base_test extends uvm_test;
    `uvm_component_utils({mod}_base_test)

    {mod}_env env;

    function new(string name = "{mod}_base_test", uvm_component parent = null);
        super.new(name, parent);
    endfunction

    virtual function void build_phase(uvm_phase phase);
        super.build_phase(phase);
        env = {mod}_env::type_id::create("env", this);
    endfunction

    virtual task run_phase(uvm_phase phase);
        {mod}_smoke_seq  smoke_seq;
        {mod}_corner_seq corner_seq;
        {mod}_random_seq rand_seq;{extra_seq_decl}

        phase.raise_objection(this);
        smoke_seq  = {mod}_smoke_seq::type_id::create("smoke_seq");
        corner_seq = {mod}_corner_seq::type_id::create("corner_seq");
        rand_seq   = {mod}_random_seq::type_id::create("rand_seq");

        smoke_seq.start(env.agt.sqr);
        corner_seq.start(env.agt.sqr);{extra_seq_call}
        rand_seq.start(env.agt.sqr);
        #50ns;
        phase.drop_objection(this);
    endtask
endclass : {mod}_base_test

`endif
"""


def _generate_sva(analysis: RTLAnalysis) -> str:
    mod = analysis.module_name
    clk = _primary_clk(analysis)
    rst, active_low = _primary_rst(analysis)
    proto = analysis.protocol.protocol
    sig_map = analysis.protocol.signal_mapping
    outs = _output_ports(analysis)

    port_decls = ",\n".join(
        f"    input logic {_sv_width_decl(p)}{p.name}"
        for p in analysis.ports
    )
    if not any(p.name == clk for p in analysis.ports):
        port_decls = f"    input logic {clk},\n" + port_decls

    disable_clause = (
        f"disable iff ({'!' if active_low else ''}{rst})"
        if rst
        else ""
    )

    props: list[str] = []
    if outs:
        first_out = outs[0].name
        props.append(
            f"""    // Ensure primary output does not remain X/Z after reset
    property p_{first_out}_known;
        @(posedge {clk}) {disable_clause} !$isunknown({first_out});
    endproperty
    a_{first_out}_known: assert property (p_{first_out}_known)
        else $error("[SVA] {first_out} became unknown (X/Z)");"""
        )

    if proto == "fifo":
        full = sig_map.get("full", "full")
        empty = sig_map.get("empty", "empty")
        props.append(
            f"""    // FIFO cannot be simultaneously full and empty
    property p_fifo_mutex_flags;
        @(posedge {clk}) {disable_clause} !({full} && {empty});
    endproperty
    a_fifo_mutex_flags: assert property (p_fifo_mutex_flags)
        else $error("[SVA] FIFO full and empty asserted simultaneously");"""
        )
    elif proto == "apb":
        psel = sig_map.get("psel", "psel")
        penable = sig_map.get("penable", "penable")
        props.append(
            f"""    // APB PENABLE must only assert when PSEL is high
    property p_apb_penable_needs_psel;
        @(posedge {clk}) {disable_clause} {penable} |-> {psel};
    endproperty
    a_apb_penable_needs_psel: assert property (p_apb_penable_needs_psel)
        else $error("[SVA] APB protocol violation: PENABLE high without PSEL");"""
        )
    elif proto == "arbiter":
        grant = sig_map.get("grant", "grant")
        props.append(
            f"""    // Arbiter grant must be one-hot or zero
    property p_arb_onehot0;
        @(posedge {clk}) {disable_clause} $onehot0({grant});
    endproperty
    a_arb_onehot0: assert property (p_arb_onehot0)
        else $error("[SVA] Arbiter grant is not one-hot0");"""
        )

    return f"""`ifndef {mod.upper()}_SVA_SV
`define {mod.upper()}_SVA_SV
`timescale 1ns/1ps

module {mod}_sva (
{port_decls}
);
{chr(10).join(props)}
endmodule : {mod}_sva

`endif
"""


def _generate_pkg(analysis: RTLAnalysis) -> str:
    mod = analysis.module_name
    return f"""`ifndef {mod.upper()}_TB_PKG_SV
`define {mod.upper()}_TB_PKG_SV
`timescale 1ns/1ps

package {mod}_tb_pkg;
    import uvm_pkg::*;
    `include "uvm_macros.svh"

    `include "{mod}_seq_item.sv"
    `include "{mod}_seq_lib.sv"
    `include "{mod}_sequencer.sv"
    `include "{mod}_driver.sv"
    `include "{mod}_monitor.sv"
    `include "{mod}_agent.sv"
    `include "{mod}_scoreboard.sv"
    `include "{mod}_coverage.sv"
    `include "{mod}_env.sv"
    `include "{mod}_test.sv"
endpackage : {mod}_tb_pkg

`endif
"""


def _generate_tb_top(analysis: RTLAnalysis) -> str:
    mod = analysis.module_name
    clk = _primary_clk(analysis)
    rst, active_low = _primary_rst(analysis)

    if_args = [clk] + ([rst] if rst else [])
    dut_conns = []
    for p in analysis.ports:
        if p.name == clk:
            dut_conns.append(f"        .{p.name}({clk})")
        elif rst and p.name == rst:
            dut_conns.append(f"        .{p.name}({rst})")
        else:
            dut_conns.append(f"        .{p.name}(vif.{p.name})")

    sva_conns = [f"        .{p.name}({p.name})" for p in analysis.ports]
    if not any(p.name == clk for p in analysis.ports):
        sva_conns.insert(0, f"        .{clk}({clk})")

    rst_block = ""
    if rst:
        rst_assert = "1'b0" if active_low else "1'b1"
        rst_deassert = "1'b1" if active_low else "1'b0"
        rst_block = f"""    initial begin
        {rst} = {rst_assert};
        #25ns;
        {rst} = {rst_deassert};
    end"""

    return f"""`timescale 1ns/1ps

import uvm_pkg::*;
`include "uvm_macros.svh"
import {mod}_tb_pkg::*;

module tb_top;
    logic {clk};
{f"    logic {rst};" if rst else ""}

    initial begin
        {clk} = 1'b0;
        forever #5ns {clk} = ~{clk};
    end

{rst_block}

    {mod}_if vif ({", ".join(if_args)});

    {mod} u_dut (
{",".join(chr(10) + c for c in dut_conns)}
    );

    bind {mod} {mod}_sva u_sva (
{",".join(chr(10) + c for c in sva_conns)}
    );

    initial begin
        $dumpfile("{mod}_uvm.vcd");
        $dumpvars(0, tb_top);
        uvm_config_db#(virtual {mod}_if)::set(null, "*", "vif", vif);
        run_test("{mod}_base_test");
    end
endmodule : tb_top
"""


def _generate_filelist(analysis: RTLAnalysis) -> str:
    mod = analysis.module_name
    return "\n".join(
        [
            f"{mod}.sv",
            f"{mod}_if.sv",
            f"{mod}_sva.sv",
            f"{mod}_tb_pkg.sv",
            "tb_top.sv",
        ]
    ) + "\n"


def _generate_makefile(analysis: RTLAnalysis) -> str:
    mod = analysis.module_name
    return f"""# Generated by AI UVM Testbench Generator
# Supports commercial IEEE 1800.2 UVM simulators + open-source pyuvm/iverilog

TOP = tb_top
TEST ?= {mod}_base_test
UVM_HOME ?= ../../vendor/uvm-1.2-master/src

.PHONY: help pyuvm questa vcs xcelium clean

help:
\t@echo "Targets: pyuvm | questa | vcs | xcelium | clean"

pyuvm:
\tpython run_pyuvm.py

questa:
\tvlib work
\tvlog -sv +incdir+$(UVM_HOME) +incdir+. -f filelist.f
\tvsim -c $(TOP) +UVM_TESTNAME=$(TEST) -do "run -all; quit -f"

vcs:
\tvcs -sverilog -ntb_opts uvm-1.2 +incdir+. -f filelist.f -o simv
\t./simv +UVM_TESTNAME=$(TEST)

xcelium:
\txrun -uvm -sv +incdir+. -f filelist.f +UVM_TESTNAME=$(TEST)

clean:
\trm -rf work simv* csrc *.log *.vcd *.fst sim_build __pycache__
"""


def generate_sv_uvm_suite(
    analysis: RTLAnalysis,
    plan: VerificationPlan,
    custom_overrides: Optional[dict[str, str]] = None,
) -> list[GeneratedFile]:
    """Generate the complete 15-file IEEE 1800.2 SystemVerilog UVM 1.2 suite."""
    mod = analysis.module_name
    overrides = custom_overrides or {}

    specs: list[tuple[str, str, str, str, str]] = [
        (f"{mod}_if.sv", "systemverilog", "uvm_sv", "Virtual interface with driver/monitor clocking blocks", _generate_interface(analysis)),
        (f"{mod}_seq_item.sv", "systemverilog", "uvm_sv", "UVM sequence item transaction with randomization constraints", _generate_seq_item(analysis)),
        (f"{mod}_seq_lib.sv", "systemverilog", "uvm_sv", "UVM sequence library (smoke, corner-case, constrained-random)", _generate_seq_lib(analysis, plan)),
        (f"{mod}_sequencer.sv", "systemverilog", "uvm_sv", "UVM transaction sequencer", _generate_sequencer(analysis)),
        (f"{mod}_driver.sv", "systemverilog", "uvm_sv", "UVM driver converting transactions to pin-level stimulus", _generate_driver(analysis)),
        (f"{mod}_monitor.sv", "systemverilog", "uvm_sv", "UVM passive monitor broadcasting transactions via analysis port", _generate_monitor(analysis)),
        (f"{mod}_agent.sv", "systemverilog", "uvm_sv", "UVM active/passive agent encapsulating sequencer, driver, monitor", _generate_agent(analysis)),
        (f"{mod}_scoreboard.sv", "systemverilog", "uvm_sv", "UVM scoreboard with protocol-aware golden reference checker", _generate_scoreboard(analysis, plan)),
        (f"{mod}_coverage.sv", "systemverilog", "uvm_sv", "UVM functional coverage subscriber and SystemVerilog covergroup", _generate_coverage(analysis)),
        (f"{mod}_env.sv", "systemverilog", "uvm_sv", "UVM environment connecting agent, scoreboard, and coverage", _generate_env(analysis)),
        (f"{mod}_test.sv", "systemverilog", "uvm_sv", "UVM test orchestrating verification sequences", _generate_test(analysis)),
        (f"{mod}_sva.sv", "systemverilog", "sva", "SystemVerilog Assertions (SVA) bind module for protocol checks", _generate_sva(analysis)),
        (f"{mod}_tb_pkg.sv", "systemverilog", "uvm_sv", "UVM testbench package aggregating all verification components", _generate_pkg(analysis)),
        ("tb_top.sv", "systemverilog", "uvm_sv", "Top-level testbench module binding DUT, interface, and SVA", _generate_tb_top(analysis)),
        ("filelist.f", "filelist", "build", "Compilation filelist for SystemVerilog UVM simulators", _generate_filelist(analysis)),
        ("Makefile", "makefile", "build", "Multi-simulator Makefile (pyuvm, Questa, VCS, Xcelium)", _generate_makefile(analysis)),
    ]

    files: list[GeneratedFile] = []
    for path, lang, cat, desc, default_content in specs:
        files.append(
            GeneratedFile(
                path=path,
                language=lang,  # type: ignore[arg-type]
                category=cat,  # type: ignore[arg-type]
                description=desc,
                content=overrides.get(path, default_content),
            )
        )
    return files

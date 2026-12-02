"""Executable Python UVM 1.2 (pyuvm + cocotb + iverilog) testbench generator."""

from __future__ import annotations

from typing import Optional

from .models import GeneratedFile, PortSpec, RTLAnalysis, VerificationPlan


def _primary_clk(analysis: RTLAnalysis) -> Optional[str]:
    return analysis.clocks[0].signal if analysis.clocks else None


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


def _safe_int_expr(sig: str) -> str:
    return f"int(dut.{sig}.value)"


def _generate_pyuvm_test(analysis: RTLAnalysis, plan: VerificationPlan, num_transactions: int) -> str:
    mod = analysis.module_name
    proto = analysis.protocol.protocol
    sig_map = analysis.protocol.signal_mapping
    clk = _primary_clk(analysis)
    rst, active_low = _primary_rst(analysis)
    stim = _stimulus_ports(analysis)
    outs = _output_ports(analysis)
    params = {p.name: p.default_value for p in analysis.parameters}

    stim_fields_init = ", ".join(f"{p.name}=0" for p in stim)
    stim_self_assign = "\n        ".join(f"self.{p.name} = {p.name}" for p in stim)
    out_self_assign = "\n        ".join(f"self.{p.name} = 0" for p in outs)
    stim_rand_assign = "\n        ".join(
        f"self.{p.name} = random.randint(0, {(1 << min(p.width, 32)) - 1})" for p in stim
    )
    drive_zero = "\n    ".join(f"dut.{p.name}.value = 0" for p in stim)
    drive_item_lines = "\n        ".join(f"self.dut.{p.name}.value = item.{p.name}" for p in stim)

    sample_pre_inputs = "\n            ".join(
        f"pkt.{p.name} = _safe_val(self.dut.{p.name}.value)" for p in stim
    )
    sample_post_outputs = "\n            ".join(
        f"pkt.{p.name} = _safe_val(self.dut.{p.name}.value)" for p in outs
    )

    cov_ports = (stim + outs)[:6]
    cov_init = "\n        ".join(
        f'self.bins["{p.name}"] = {{"zero": 0, "one": 0}}'
        if p.width == 1
        else f'self.bins["{p.name}"] = {{"low": 0, "mid": 0, "high": 0}}'
        for p in cov_ports
    )
    cov_update_lines: list[str] = []
    for p in cov_ports:
        if p.width == 1:
            cov_update_lines.append(
                f'        if pkt.{p.name} == 0: self.bins["{p.name}"]["zero"] += 1\n'
                f'        else: self.bins["{p.name}"]["one"] += 1'
            )
        else:
            max_v = (1 << min(p.width, 32)) - 1
            cov_update_lines.append(
                f'        if pkt.{p.name} == 0: self.bins["{p.name}"]["low"] += 1\n'
                f'        elif pkt.{p.name} == {max_v}: self.bins["{p.name}"]["high"] += 1\n'
                f'        else: self.bins["{p.name}"]["mid"] += 1'
            )

    # Protocol-specific driver, monitor, scoreboard, and sequence specializations
    if proto == "fifo":
        wr_en = sig_map.get("wr_en", "wr_en")
        rd_en = sig_map.get("rd_en", "rd_en")
        din = sig_map.get("din", "din")
        dout = sig_map.get("dout", "dout")
        full = sig_map.get("full", "full")
        empty = sig_map.get("empty", "empty")
        din_port = next((p for p in stim if p.name == din), stim[0] if stim else None)
        din_mask = (1 << (din_port.width if din_port else 8)) - 1
        depth_val = params.get("DEPTH", "16")

        seq_body = f"""        # Phase 1: Fill FIFO to verify full flag and sequential writes
        for i in range(int({depth_val}) + 2):
            item = {mod}SeqItem("fill_item")
            item.{wr_en} = 1
            item.{rd_en} = 0
            item.{din} = (i * 17 + 5) & {din_mask}
            await self.start_item(item)
            await self.finish_item(item)

        # Phase 2: Drain FIFO to verify empty flag and ordering
        for _ in range(int({depth_val}) + 2):
            item = {mod}SeqItem("drain_item")
            item.{wr_en} = 0
            item.{rd_en} = 1
            item.{din} = 0
            await self.start_item(item)
            await self.finish_item(item)

        # Phase 3: Constrained-random simultaneous read/write traffic
        for _ in range(self.num_items):
            item = {mod}SeqItem("rand_item")
            item.randomize()
            await self.start_item(item)
            await self.finish_item(item)"""

        driver_body = f"""    async def drive_item(self, item):
        await FallingEdge(self.dut.{clk})
        {drive_item_lines}
        await RisingEdge(self.dut.{clk})"""

        monitor_body = f"""    async def run_phase(self):
        while True:
            await RisingEdge(self.dut.{clk})
            if not _reset_inactive(self.dut):
                continue
            pkt = {mod}SeqItem("mon_pkt")
            {sample_pre_inputs}
            pre_full = _safe_val(self.dut.{full}.value)
            pre_empty = _safe_val(self.dut.{empty}.value)
            pkt._pre_full = pre_full
            pkt._pre_empty = pre_empty
            await ReadOnly()
            {sample_post_outputs}
            self.ap.write(pkt)"""

        scoreboard_class = f"""class {mod}Scoreboard(uvm_scoreboard):
    def build_phase(self):
        self.fifo = uvm_tlm_analysis_fifo("fifo", self)
        self.checked = 0
        self.errors = 0
        self.assertions_passed = 0
        self.assertions_failed = 0
        self.ref_queue = []
        self.depth = int({depth_val})

    def check_phase(self):
        while self.fifo.can_get():
            _, pkt = self.fifo.try_get()
            self.checked += 1
            # SVA-equivalent invariant: full and empty must be mutually exclusive
            if pkt.{full} == 1 and pkt.{empty} == 1:
                self.assertions_failed += 1
                self.errors += 1
                self.logger.error("FIFO invariant violated: full and empty both 1")
            else:
                self.assertions_passed += 1

            do_wr = bool(pkt.{wr_en}) and not bool(getattr(pkt, "_pre_full", 0))
            do_rd = bool(pkt.{rd_en}) and not bool(getattr(pkt, "_pre_empty", 1))
            if do_wr and do_rd:
                self.ref_queue.append(pkt.{din})
                exp = self.ref_queue.pop(0)
                if pkt.{dout} != exp:
                    self.errors += 1
                    self.logger.error(f"FIFO simultaneous R/W mismatch: exp={{exp:#x}} got={{pkt.{dout}:#x}}")
            elif do_wr:
                self.ref_queue.append(pkt.{din})
            elif do_rd:
                exp = self.ref_queue.pop(0)
                if pkt.{dout} != exp:
                    self.errors += 1
                    self.logger.error(f"FIFO read mismatch: exp={{exp:#x}} got={{pkt.{dout}:#x}}")
"""

    elif proto == "apb":
        psel = sig_map.get("psel", "psel")
        penable = sig_map.get("penable", "penable")
        pwrite = sig_map.get("pwrite", "pwrite")
        paddr = sig_map.get("paddr", "paddr")
        pwdata = sig_map.get("pwdata", "pwdata")
        prdata = sig_map.get("prdata", "prdata")
        pready = sig_map.get("pready", "pready")
        pslverr = sig_map.get("pslverr", "pslverr")

        seq_body = f"""        # Phase 1: Directed write-then-read across all 4 registers
        for idx in range(4):
            wr = {mod}SeqItem(f"wr_{{idx}}")
            wr.{psel} = 1
            wr.{penable} = 1
            wr.{pwrite} = 1
            wr.{paddr} = idx * 4
            wr.{pwdata} = (0xA500_0000 + idx * 0x1111) & 0xFFFFFFFF
            await self.start_item(wr)
            await self.finish_item(wr)

            rd = {mod}SeqItem(f"rd_{{idx}}")
            rd.{psel} = 1
            rd.{penable} = 1
            rd.{pwrite} = 0
            rd.{paddr} = idx * 4
            rd.{pwdata} = 0
            await self.start_item(rd)
            await self.finish_item(rd)

        # Phase 2: Invalid address error-response check
        err_item = {mod}SeqItem("err_addr")
        err_item.{psel} = 1
        err_item.{penable} = 1
        err_item.{pwrite} = 0
        err_item.{paddr} = 0x24
        err_item.{pwdata} = 0
        await self.start_item(err_item)
        await self.finish_item(err_item)

        # Phase 3: Constrained-random APB accesses
        for _ in range(self.num_items):
            item = {mod}SeqItem("rand_apb")
            item.randomize()
            item.{psel} = 1
            item.{penable} = 1
            item.{paddr} = random.choice([0x00, 0x04, 0x08, 0x0C])
            await self.start_item(item)
            await self.finish_item(item)"""

        driver_body = f"""    async def drive_item(self, item):
        # APB Setup phase
        await FallingEdge(self.dut.{clk})
        self.dut.{psel}.value = 1
        self.dut.{penable}.value = 0
        self.dut.{pwrite}.value = item.{pwrite}
        self.dut.{paddr}.value = item.{paddr}
        self.dut.{pwdata}.value = item.{pwdata}
        await RisingEdge(self.dut.{clk})

        # APB Access phase
        await FallingEdge(self.dut.{clk})
        self.dut.{penable}.value = 1
        await RisingEdge(self.dut.{clk})
        while _safe_val(self.dut.{pready}.value) != 1:
            await RisingEdge(self.dut.{clk})

        # Return to IDLE
        await FallingEdge(self.dut.{clk})
        self.dut.{psel}.value = 0
        self.dut.{penable}.value = 0"""

        apb_sample_pre = "\n                ".join(
            f"pkt.{p.name} = _safe_val(self.dut.{p.name}.value)" for p in stim
        )
        apb_sample_post = "\n                ".join(
            f"pkt.{p.name} = _safe_val(self.dut.{p.name}.value)" for p in outs
        )
        monitor_body = f"""    async def run_phase(self):
        while True:
            await RisingEdge(self.dut.{clk})
            if not _reset_inactive(self.dut):
                continue
            psel_v = _safe_val(self.dut.{psel}.value)
            pen_v = _safe_val(self.dut.{penable}.value)
            if psel_v == 1 and pen_v == 1:
                pkt = {mod}SeqItem("mon_apb")
                {apb_sample_pre}
                await ReadOnly()
                {apb_sample_post}
                self.ap.write(pkt)"""

        scoreboard_class = f"""class {mod}Scoreboard(uvm_scoreboard):
    def build_phase(self):
        self.fifo = uvm_tlm_analysis_fifo("fifo", self)
        self.checked = 0
        self.errors = 0
        self.assertions_passed = 0
        self.assertions_failed = 0
        self.ref_regs = {{0x00: 0, 0x04: 0, 0x08: 0, 0x0C: 0}}

    def check_phase(self):
        while self.fifo.can_get():
            _, pkt = self.fifo.try_get()
            self.checked += 1
            valid_addr = (pkt.{paddr} in (0x00, 0x04, 0x08, 0x0C))
            if not valid_addr:
                if pkt.{pslverr} != 1:
                    self.assertions_failed += 1
                    self.errors += 1
                    self.logger.error(f"Expected pslverr=1 for bad addr {{pkt.{paddr}:#x}}")
                else:
                    self.assertions_passed += 1
                continue

            if pkt.{pslverr} != 0:
                self.assertions_failed += 1
                self.errors += 1
                self.logger.error(f"Unexpected pslverr=1 for valid addr {{pkt.{paddr}:#x}}")
            else:
                self.assertions_passed += 1

            if pkt.{pwrite} == 1:
                self.ref_regs[pkt.{paddr}] = pkt.{pwdata}
            else:
                exp = self.ref_regs.get(pkt.{paddr}, 0)
                if pkt.{prdata} != exp:
                    self.errors += 1
                    self.logger.error(f"APB read mismatch at {{pkt.{paddr}:#x}}: exp={{exp:#x}} got={{pkt.{prdata}:#x}}")
"""

    elif proto == "alu":
        valid_in = sig_map.get("valid_in", "valid_in")
        op = sig_map.get("op", "op")
        a_sig = sig_map.get("a", "a")
        b_sig = sig_map.get("b", "b")
        res_sig = sig_map.get("result", "result")
        carry_sig = sig_map.get("carry", "carry")
        zero_sig = sig_map.get("zero", "zero")
        vout_sig = sig_map.get("valid_out", "valid_out")
        w_val = params.get("WIDTH", "8")

        seq_body = f"""        # Phase 1: Directed test across all 8 ALU opcodes + corner operands
        for opcode in range(8):
            for av, bv in [(0, 0), (0xFF, 1), (0xAA, 0x55), (12, 20)]:
                item = {mod}SeqItem(f"dir_op{{opcode}}")
                item.{valid_in} = 1
                item.{op} = opcode
                item.{a_sig} = av & ((1 << int({w_val})) - 1)
                item.{b_sig} = bv & ((1 << int({w_val})) - 1)
                await self.start_item(item)
                await self.finish_item(item)

        # Phase 2: Constrained-random ALU operations
        for _ in range(self.num_items):
            item = {mod}SeqItem("rand_alu")
            item.randomize()
            item.{valid_in} = 1
            await self.start_item(item)
            await self.finish_item(item)"""

        driver_body = f"""    async def drive_item(self, item):
        await FallingEdge(self.dut.{clk})
        {drive_item_lines}
        await RisingEdge(self.dut.{clk})"""

        monitor_body = f"""    async def run_phase(self):
        while True:
            await RisingEdge(self.dut.{clk})
            if not _reset_inactive(self.dut):
                continue
            pkt = {mod}SeqItem("mon_alu")
            {sample_pre_inputs}
            await ReadOnly()
            {sample_post_outputs}
            self.ap.write(pkt)"""

        scoreboard_class = f"""class {mod}Scoreboard(uvm_scoreboard):
    def build_phase(self):
        self.fifo = uvm_tlm_analysis_fifo("fifo", self)
        self.checked = 0
        self.errors = 0
        self.assertions_passed = 0
        self.assertions_failed = 0
        self.width = int({w_val})
        self.mask = (1 << self.width) - 1

    def check_phase(self):
        while self.fifo.can_get():
            _, pkt = self.fifo.try_get()
            self.checked += 1
            if pkt.{vout_sig} != pkt.{valid_in}:
                self.assertions_failed += 1
                self.errors += 1
                self.logger.error(f"valid_out mismatch: exp={{pkt.{valid_in}}} got={{pkt.{vout_sig}}}")
            else:
                self.assertions_passed += 1

            if pkt.{valid_in} == 0:
                continue

            a, b, op = pkt.{a_sig}, pkt.{b_sig}, pkt.{op}
            if op == 0:
                exp_res = (a + b) & self.mask
                exp_carry = 1 if (a + b) > self.mask else 0
            elif op == 1:
                exp_res = (a - b) & self.mask
                exp_carry = 1 if a < b else 0
            elif op == 2:
                exp_res, exp_carry = a & b, 0
            elif op == 3:
                exp_res, exp_carry = a | b, 0
            elif op == 4:
                exp_res, exp_carry = a ^ b, 0
            elif op == 5:
                exp_res = (a << 1) & self.mask
                exp_carry = (a >> (self.width - 1)) & 1
            elif op == 6:
                exp_res = (a >> 1) & self.mask
                exp_carry = a & 1
            else:
                exp_res, exp_carry = a, 0
            exp_zero = 1 if exp_res == 0 else 0

            if (pkt.{res_sig}, pkt.{carry_sig}, pkt.{zero_sig}) != (exp_res, exp_carry, exp_zero):
                self.errors += 1
                self.logger.error(
                    f"ALU mismatch op={{op}} a={{a}} b={{b}}: exp=({{exp_res:#x}},{{exp_carry}},{{exp_zero}}) "
                    f"got=({{pkt.{res_sig}:#x}},{{pkt.{carry_sig}}},{{pkt.{zero_sig}}})"
                )
"""

    elif proto == "uart":
        tx_start = sig_map.get("tx_start", "tx_start")
        tx_data = sig_map.get("tx_data", "tx_data")
        tx_serial = sig_map.get("tx_serial", "tx_serial")
        tx_busy = sig_map.get("tx_busy", "tx_busy")
        tx_done = sig_map.get("tx_done", "tx_done")
        clks_per_bit = params.get("CLKS_PER_BIT", "4")

        seq_body = f"""        # Directed + randomized UART byte frames
        for val in [0x00, 0xFF, 0x55, 0xA5, 0x41, 0x7E]:
            item = {mod}SeqItem("dir_uart")
            item.{tx_start} = 1
            item.{tx_data} = val
            await self.start_item(item)
            await self.finish_item(item)

        for _ in range(min(self.num_items, 16)):
            item = {mod}SeqItem("rand_uart")
            item.randomize()
            item.{tx_start} = 1
            await self.start_item(item)
            await self.finish_item(item)"""

        driver_body = f"""    async def drive_item(self, item):
        await FallingEdge(self.dut.{clk})
        self.dut.{tx_start}.value = 1
        self.dut.{tx_data}.value = item.{tx_data}
        await RisingEdge(self.dut.{clk})
        await FallingEdge(self.dut.{clk})
        self.dut.{tx_start}.value = 0
        # Wait until UART frame completes
        for _ in range(int({clks_per_bit}) * 12 + 8):
            await RisingEdge(self.dut.{clk})
            if _safe_val(self.dut.{tx_done}.value) == 1:
                break"""

        monitor_body = f"""    async def run_phase(self):
        cpb = int({clks_per_bit})
        while True:
            await RisingEdge(self.dut.{clk})
            if not _reset_inactive(self.dut):
                continue
            if _safe_val(self.dut.{tx_start}.value) == 1 and _safe_val(self.dut.{tx_busy}.value) == 0:
                expected_byte = _safe_val(self.dut.{tx_data}.value)
                # Wait for start bit
                while _safe_val(self.dut.{tx_serial}.value) == 1:
                    await RisingEdge(self.dut.{clk})
                # Sample start bit + 8 data bits + stop bit
                for _ in range(cpb):
                    await RisingEdge(self.dut.{clk})
                rx_byte = 0
                for bit_i in range(8):
                    await ReadOnly()
                    b = _safe_val(self.dut.{tx_serial}.value)
                    rx_byte |= (b << bit_i)
                    for _ in range(cpb):
                        await RisingEdge(self.dut.{clk})
                await ReadOnly()
                stop_bit = _safe_val(self.dut.{tx_serial}.value)
                pkt = {mod}SeqItem("mon_uart")
                pkt.{tx_start} = 1
                pkt.{tx_data} = expected_byte
                pkt.{tx_serial} = stop_bit
                pkt.{tx_busy} = _safe_val(self.dut.{tx_busy}.value)
                pkt.{tx_done} = _safe_val(self.dut.{tx_done}.value)
                pkt._observed_byte = rx_byte
                self.ap.write(pkt)"""

        scoreboard_class = f"""class {mod}Scoreboard(uvm_scoreboard):
    def build_phase(self):
        self.fifo = uvm_tlm_analysis_fifo("fifo", self)
        self.checked = 0
        self.errors = 0
        self.assertions_passed = 0
        self.assertions_failed = 0

    def check_phase(self):
        while self.fifo.can_get():
            _, pkt = self.fifo.try_get()
            self.checked += 1
            if pkt.{tx_serial} != 1:
                self.assertions_failed += 1
                self.errors += 1
                self.logger.error("UART framing error: stop bit was not 1")
            else:
                self.assertions_passed += 1
            obs = getattr(pkt, "_observed_byte", None)
            if obs is not None and obs != pkt.{tx_data}:
                self.errors += 1
                self.logger.error(f"UART serial decode mismatch: exp={{pkt.{tx_data}:#x}} got={{obs:#x}}")
"""

    elif proto == "arbiter":
        req_sig = sig_map.get("req", "req")
        gnt_sig = sig_map.get("grant", "grant")
        gv_sig = sig_map.get("gnt_valid", "gnt_valid")

        seq_body = f"""        # Directed single-hot, all-hot, and idle requests
        for val in [0x0, 0x1, 0x2, 0x4, 0x8, 0xF, 0xA, 0x5]:
            item = {mod}SeqItem("dir_arb")
            item.{req_sig} = val
            await self.start_item(item)
            await self.finish_item(item)

        for _ in range(self.num_items):
            item = {mod}SeqItem("rand_arb")
            item.randomize()
            await self.start_item(item)
            await self.finish_item(item)"""

        driver_body = f"""    async def drive_item(self, item):
        await FallingEdge(self.dut.{clk})
        {drive_item_lines}
        await RisingEdge(self.dut.{clk})"""

        monitor_body = f"""    async def run_phase(self):
        while True:
            await RisingEdge(self.dut.{clk})
            if not _reset_inactive(self.dut):
                continue
            pkt = {mod}SeqItem("mon_arb")
            {sample_pre_inputs}
            await ReadOnly()
            {sample_post_outputs}
            self.ap.write(pkt)"""

        scoreboard_class = f"""class {mod}Scoreboard(uvm_scoreboard):
    def build_phase(self):
        self.fifo = uvm_tlm_analysis_fifo("fifo", self)
        self.checked = 0
        self.errors = 0
        self.assertions_passed = 0
        self.assertions_failed = 0

    def check_phase(self):
        while self.fifo.can_get():
            _, pkt = self.fifo.try_get()
            self.checked += 1
            g = pkt.{gnt_sig}
            r = pkt.{req_sig}
            # One-hot0 check
            if (g & (g - 1)) != 0:
                self.assertions_failed += 1
                self.errors += 1
                self.logger.error(f"Arbiter grant not one-hot0: grant={{g:#b}}")
            else:
                self.assertions_passed += 1

            # Grant only when requested
            if (g & ~r) != 0:
                self.errors += 1
                self.logger.error(f"Arbiter granted unrequested bit: req={{r:#b}} grant={{g:#b}}")
            if r != 0 and g == 0:
                self.errors += 1
                self.logger.error(f"Arbiter failed to grant non-zero req={{r:#b}}")
            if pkt.{gv_sig} != (1 if g != 0 else 0):
                self.errors += 1
                self.logger.error(f"gnt_valid mismatch: grant={{g:#b}} gnt_valid={{pkt.{gv_sig}}}")
"""

    else:
        # Generic synchronous or combinational DUT
        seq_body = f"""        # Corner cases: all-zeros and all-ones
        for corner_val in (0, -1):
            item = {mod}SeqItem("corner_item")
{chr(10).join(f"            item.{p.name} = (0 if corner_val == 0 else {(1 << min(p.width, 32)) - 1})" for p in stim)}
            await self.start_item(item)
            await self.finish_item(item)

        for _ in range(self.num_items):
            item = {mod}SeqItem("rand_item")
            item.randomize()
            await self.start_item(item)
            await self.finish_item(item)"""

        if clk:
            driver_body = f"""    async def drive_item(self, item):
        await FallingEdge(self.dut.{clk})
        {drive_item_lines if drive_item_lines else "pass"}
        await RisingEdge(self.dut.{clk})"""

            monitor_body = f"""    async def run_phase(self):
        while True:
            await RisingEdge(self.dut.{clk})
            if not _reset_inactive(self.dut):
                continue
            pkt = {mod}SeqItem("mon_pkt")
            {sample_pre_inputs if sample_pre_inputs else "pass"}
            await ReadOnly()
            {sample_post_outputs if sample_post_outputs else "pass"}
            pkt._has_unknown = any(_is_unknown(getattr(self.dut, n).value) for n in {[p.name for p in outs]!r})
            self.ap.write(pkt)"""
        else:
            driver_body = f"""    async def drive_item(self, item):
        {drive_item_lines if drive_item_lines else "pass"}
        await Timer(10, unit="ns")"""

            monitor_body = f"""    async def run_phase(self):
        while True:
            await Timer(10, unit="ns")
            pkt = {mod}SeqItem("mon_pkt")
            {sample_pre_inputs if sample_pre_inputs else "pass"}
            {sample_post_outputs if sample_post_outputs else "pass"}
            pkt._has_unknown = any(_is_unknown(getattr(self.dut, n).value) for n in {[p.name for p in outs]!r})
            self.ap.write(pkt)"""

        scoreboard_class = f"""class {mod}Scoreboard(uvm_scoreboard):
    def build_phase(self):
        self.fifo = uvm_tlm_analysis_fifo("fifo", self)
        self.checked = 0
        self.errors = 0
        self.assertions_passed = 0
        self.assertions_failed = 0

    def check_phase(self):
        while self.fifo.can_get():
            _, pkt = self.fifo.try_get()
            self.checked += 1
            if getattr(pkt, "_has_unknown", False):
                self.assertions_failed += 1
                self.errors += 1
                self.logger.error("Observed X/Z unknown on DUT output")
            else:
                self.assertions_passed += 1
"""

    if rst:
        rst_active_val = 0 if active_low else 1
        rst_idle_val = 1 if active_low else 0
        rst_helper = f"""def _reset_inactive(dut):
    return _safe_val(dut.{rst}.value) == {rst_idle_val}


async def _apply_reset(dut):
    dut.{rst}.value = {rst_active_val}
    {drive_zero if drive_zero else "pass"}
    for _ in range(3):
        await RisingEdge(dut.{clk})
    await FallingEdge(dut.{clk})
    dut.{rst}.value = {rst_idle_val}
    await RisingEdge(dut.{clk})"""
    elif clk:
        rst_helper = f"""def _reset_inactive(dut):
    return True


async def _apply_reset(dut):
    {drive_zero if drive_zero else "pass"}
    await RisingEdge(dut.{clk})"""
    else:
        rst_helper = f"""def _reset_inactive(dut):
    return True


async def _apply_reset(dut):
    {drive_zero if drive_zero else "pass"}
    await Timer(5, unit="ns")"""

    clock_start = (
        f'        cocotb.start_soon(Clock(dut.{clk}, 10, unit="ns").start())'
        if clk
        else "        # Combinational DUT: no clock required"
    )

    return f'''"""Executable pyuvm (UVM 1.2) testbench for {mod} ({proto})."""

import json
import random
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, ReadOnly, RisingEdge, Timer
import pyuvm
from pyuvm import (
    ConfigDB,
    uvm_agent,
    uvm_analysis_port,
    uvm_driver,
    uvm_env,
    uvm_monitor,
    uvm_scoreboard,
    uvm_sequence,
    uvm_sequence_item,
    uvm_sequencer,
    uvm_subscriber,
    uvm_test,
    uvm_tlm_analysis_fifo,
)


def _safe_val(logic_val) -> int:
    try:
        return int(logic_val)
    except ValueError:
        return 0


def _is_unknown(logic_val) -> bool:
    s = str(logic_val).lower()
    return ("x" in s) or ("z" in s)


{rst_helper}


class {mod}SeqItem(uvm_sequence_item):
    def __init__(self, name="{mod}_seq_item", {stim_fields_init}):
        super().__init__(name)
        {stim_self_assign if stim_self_assign else "pass"}
        {out_self_assign if out_self_assign else "pass"}

    def randomize(self):
        {stim_rand_assign if stim_rand_assign else "pass"}


class {mod}MainSequence(uvm_sequence):
    def __init__(self, name="{mod}_main_seq", num_items={num_transactions}):
        super().__init__(name)
        self.num_items = num_items

    async def body(self):
{seq_body}


class {mod}Driver(uvm_driver):
    def build_phase(self):
        self.dut = ConfigDB().get(self, "", "DUT")

    async def run_phase(self):
        while True:
            item = await self.seq_item_port.get_next_item()
            await self.drive_item(item)
            self.seq_item_port.item_done()

{driver_body}


class {mod}Monitor(uvm_monitor):
    def build_phase(self):
        self.dut = ConfigDB().get(self, "", "DUT")
        self.ap = uvm_analysis_port("ap", self)

{monitor_body}


class {mod}Agent(uvm_agent):
    def build_phase(self):
        self.sqr = uvm_sequencer("sqr", self)
        self.drv = {mod}Driver("drv", self)
        self.mon = {mod}Monitor("mon", self)

    def connect_phase(self):
        self.drv.seq_item_port.connect(self.sqr.seq_item_export)


class {mod}Coverage(uvm_subscriber):
    def build_phase(self):
        self.bins = {{}}
        {cov_init if cov_init else "pass"}

    def write(self, pkt):
{chr(10).join(cov_update_lines) if cov_update_lines else "        pass"}

    def functional_pct(self) -> float:
        total = 0
        hit = 0
        for bmap in self.bins.values():
            for cnt in bmap.values():
                total += 1
                if cnt > 0:
                    hit += 1
        return round((100.0 * hit / total), 2) if total else 100.0


{scoreboard_class}


class {mod}Env(uvm_env):
    def build_phase(self):
        self.agt = {mod}Agent("agt", self)
        self.sb = {mod}Scoreboard("sb", self)
        self.cov = {mod}Coverage("cov", self)

    def connect_phase(self):
        self.agt.mon.ap.connect(self.sb.fifo.analysis_export)
        self.agt.mon.ap.connect(self.cov.analysis_export)


@pyuvm.test()
class {mod}BaseTest(uvm_test):
    def build_phase(self):
        ConfigDB().set(None, "*", "DUT", cocotb.top)
        self.env = {mod}Env("env", self)

    async def run_phase(self):
        self.raise_objection()
        dut = cocotb.top
{clock_start}
        await _apply_reset(dut)
        seq = {mod}MainSequence("main_seq", num_items={num_transactions})
        await seq.start(self.env.agt.sqr)
        await Timer(20, unit="ns")
        self.drop_objection()

    def report_phase(self):
        sb = self.env.sb
        cov = self.env.cov
        pct = cov.functional_pct()
        self.logger.info(f"[UVM_SCOREBOARD] checked={{sb.checked}} errors={{sb.errors}}")
        self.logger.info(f"[UVM_ASSERTION] passed={{sb.assertions_passed}} failed={{sb.assertions_failed}}")
        self.logger.info(f"[UVM_COVERAGE] functional_pct={{pct}} bins={{json.dumps(cov.bins)}}")
        assert sb.checked > 0, "Scoreboard observed zero transactions"
        assert sb.errors == 0, f"Scoreboard detected {{sb.errors}} errors"
'''


def _generate_runner_script(analysis: RTLAnalysis) -> str:
    mod = analysis.module_name
    return f'''"""Standalone pyuvm + Icarus Verilog simulation runner for {mod}."""

from pathlib import Path
from cocotb_tools.runner import get_runner


def main() -> None:
    here = Path(__file__).resolve().parent
    runner = get_runner("icarus")
    runner.build(
        sources=[here / "{mod}.sv"],
        hdl_toplevel="{mod}",
        build_dir=here / "sim_build",
        waves=True,
        timescale=("1ns", "1ps"),
        build_args=["-g2012"],
    )
    runner.test(
        hdl_toplevel="{mod}",
        test_module="test_{mod}_uvm",
        build_dir=here / "sim_build",
        test_dir=here,
        waves=True,
    )


if __name__ == "__main__":
    main()
'''


def generate_pyuvm_suite(
    analysis: RTLAnalysis,
    plan: VerificationPlan,
    num_transactions: int = 64,
    custom_test_py: Optional[str] = None,
) -> list[GeneratedFile]:
    """Generate executable pyuvm testbench + runner script."""
    mod = analysis.module_name
    test_code = custom_test_py or _generate_pyuvm_test(analysis, plan, num_transactions)
    runner_code = _generate_runner_script(analysis)
    return [
        GeneratedFile(
            path=f"test_{mod}_uvm.py",
            language="python",
            category="pyuvm",
            description="Executable Python UVM 1.2 (pyuvm + cocotb) testbench with golden scoreboard & coverage",
            content=test_code,
        ),
        GeneratedFile(
            path="run_pyuvm.py",
            language="python",
            category="build",
            description="Standalone simulation runner invoking Icarus Verilog + pyuvm",
            content=runner_code,
        ),
    ]

# AI UVM Testbench Generator Studio

An end-to-end AI-assisted **IEEE 1800.2 SystemVerilog UVM 1.2** & executable **`pyuvm`** testbench generator, compiler-validator, live simulator, and waveform/coverage verification studio.

## Key Capabilities

1. **Deep RTL AST & Structural Analysis (`pyslang` + `yowasp-yosys`)**
   - Extracts module name, parameterized bit-widths, port directions, clock edges, reset polarities (active-low/high, sync/async), FSM states, and Yosys cell statistics.
   - Classifies protocols (`FIFO`, `APB3`, `AXI4-Lite`, `UART`, `ALU`, `Arbiter`, `Valid/Ready`, `Generic Sync`, `Combinational`).

2. **Hybrid AI + Deterministic UVM 1.2 Synthesis**
   - Supports **Google Gemini** (`GEMINI_API_KEY`), **OpenAI** (`OPENAI_API_KEY`), **Ollama** (`localhost:11434`), and a built-in **Offline Smart AST + Protocol Synthesizer**.
   - Generates a complete **16-file IEEE 1800.2 SystemVerilog UVM 1.2 suite** (`_if.sv`, `_seq_item.sv`, `_seq_lib.sv`, `_sequencer.sv`, `_driver.sv`, `_monitor.sv`, `_agent.sv`, `_scoreboard.sv`, `_coverage.sv`, `_env.sv`, `_test.sv`, `_sva.sv` bind assertions, `_tb_pkg.sv`, `tb_top.sv`, `filelist.f`, `Makefile` for Questa/VCS/Xcelium/pyuvm).
   - Generates an **executable Python UVM 1.2 (`pyuvm` + `cocotb`) twin** with cycle-accurate protocol reference scoreboards.

3. **Real Compilation, Linting & Live Simulation + Self-Healing Loop**
   - **Stage 1**: Compiles the DUT and generated SystemVerilog UVM testbench against Accellera **UVM 1.2** (`vendor/uvm-1.2-master/src/uvm_pkg.sv`) via `pyslang`.
   - **Stage 2**: Lints SystemVerilog with **Verible** (`verible-verilog-lint`).
   - **Stage 3**: Runs live simulation with **Icarus Verilog 12 (`iverilog`/`vvp`) + `pyuvm 5.0`**, converts `.fst` to `.vcd` via `fst2vcd`, and parses waveforms + bit-level toggle coverage with `vcdvcd`.
   - **Stage 4**: Iterative self-healing loop repairs diagnostics automatically.

4. **Web Studio & Rich CLI**
   - Interactive Dark-Mode EDA Web Studio with UVM topology SVG diagram, file explorer, simulation/self-heal console, built-in HTML5 Canvas VCD waveform viewer, coverage dashboard, and ZIP/VCD export.

## Installed Tools & Setup

- **Python 3.13** packages: `fastapi`, `uvicorn`, `pyslang`, `cocotb`, `pyuvm`, `vcdvcd`, `yowasp-yosys`, `google-genai`, `openai`, `click`, `rich`, `pytest`, `httpx`
- **Icarus Verilog 12 + GTKWave (`fst2vcd`)**: `C:\iverilog\bin` and `C:\iverilog\gtkwave\bin`
- **Verible**: `%LOCALAPPDATA%\Programs\verible`
- **Accellera UVM 1.2**: `vendor/uvm-1.2-master/src`

## Usage

### Launch Web Studio
```powershell
python -m uvm_ai_gen.cli serve --host 127.0.0.1 --port 8000
```
Then open `http://127.0.0.1:8000`.

### CLI Commands
```powershell
# Inspect installed EDA & UVM tools
python -m uvm_ai_gen.cli tools

# Analyze RTL
python -m uvm_ai_gen.cli analyze examples/sync_fifo.sv

# Generate, UVM-compile, and simulate
python -m uvm_ai_gen.cli generate examples/apb_slave.sv --prompt "Verify APB read/write and PSLVERR" --out-dir ./out_apb
```

### Run Test Suite
```powershell
pytest -v
```

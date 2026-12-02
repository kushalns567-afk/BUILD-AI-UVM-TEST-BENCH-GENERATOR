"""Tool discovery, paths, and runtime configuration for UVM AI Generator."""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Optional


PROJECT_ROOT = Path(__file__).resolve().parents[2]
VENDOR_UVM_SRC = PROJECT_ROOT / "vendor" / "uvm-1.2-master" / "src"
EXAMPLES_DIR = PROJECT_ROOT / "examples"
WEB_DIR = PROJECT_ROOT / "web"
RUNS_DIR = PROJECT_ROOT / "generated_runs"


def _find_exe(name: str, extra_dirs: list[Path]) -> Optional[Path]:
    """Locate an executable on PATH or in known local installation directories."""
    found = shutil.which(name)
    if found:
        return Path(found)
    exe_name = f"{name}.exe" if os.name == "nt" and not name.endswith(".exe") else name
    for directory in extra_dirs:
        if directory.exists():
            candidate = directory / exe_name
            if candidate.is_file():
                return candidate
            for match in directory.rglob(exe_name):
                if match.is_file():
                    return match
    return None


@dataclass(frozen=True)
class ToolchainPaths:
    """Resolved paths to EDA, linting, and UVM tools."""

    iverilog: Optional[Path]
    vvp: Optional[Path]
    fst2vcd: Optional[Path]
    verible_lint: Optional[Path]
    verible_format: Optional[Path]
    uvm_src_dir: Optional[Path]

    def status_dict(self) -> dict[str, object]:
        """Return a JSON-serializable summary of available tools."""
        return {
            "iverilog": str(self.iverilog) if self.iverilog else None,
            "vvp": str(self.vvp) if self.vvp else None,
            "fst2vcd": str(self.fst2vcd) if self.fst2vcd else None,
            "verible_lint": str(self.verible_lint) if self.verible_lint else None,
            "verible_format": str(self.verible_format) if self.verible_format else None,
            "uvm_1_2_src": str(self.uvm_src_dir) if self.uvm_src_dir else None,
            "pyslang": True,
            "pyuvm": True,
        }


def discover_toolchain() -> ToolchainPaths:
    """Auto-discover installed simulators, linters, and UVM 1.2 headers."""
    local_app = Path(os.environ.get("LOCALAPPDATA", ""))
    iverilog_candidates = [
        Path(r"C:\iverilog\bin"),
        Path(r"C:\iverilog\gtkwave\bin"),
        local_app / "Programs" / "iverilog" / "app" / "bin",
        local_app / "Programs" / "iverilog" / "app" / "gtkwave" / "bin",
        Path(r"C:\Program Files\iverilog\bin"),
        Path(r"C:\Program Files\iverilog\gtkwave\bin"),
    ]
    verible_candidates = [
        local_app / "Programs" / "verible",
        Path(r"C:\verible\bin"),
    ]

    iverilog = _find_exe("iverilog", iverilog_candidates)
    vvp = _find_exe("vvp", iverilog_candidates)
    fst2vcd = _find_exe("fst2vcd", iverilog_candidates)
    verible_lint = _find_exe("verible-verilog-lint", verible_candidates)
    verible_format = _find_exe("verible-verilog-format", verible_candidates)
    uvm_src = VENDOR_UVM_SRC if (VENDOR_UVM_SRC / "uvm_pkg.sv").is_file() else None

    return ToolchainPaths(
        iverilog=iverilog,
        vvp=vvp,
        fst2vcd=fst2vcd,
        verible_lint=verible_lint,
        verible_format=verible_format,
        uvm_src_dir=uvm_src,
    )


def build_sim_env(toolchain: ToolchainPaths, extra: Optional[dict[str, str]] = None) -> dict[str, str]:
    """Build a subprocess environment with simulator bin directories on PATH."""
    env = os.environ.copy()
    prefix_dirs: list[str] = []
    for path in (toolchain.iverilog, toolchain.verible_lint):
        if path is not None:
            parent = str(path.parent)
            if parent not in prefix_dirs:
                prefix_dirs.append(parent)
    if prefix_dirs:
        env["PATH"] = os.pathsep.join(prefix_dirs) + os.pathsep + env.get("PATH", "")
    if extra:
        env.update(extra)
    return env

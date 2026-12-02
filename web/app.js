const state = {
  examples: [],
  activeFilename: "sync_fifo.sv",
  lastResult: null,
  activeFilePath: null,
  aiConfig: { provider: "auto", model: "", api_key: "", base_url: "" },
  waveZoom: 1.0,
  waveCursorTime: 0,
};

const $ = (id) => document.getElementById(id);

function switchTab(tabId) {
  document.querySelectorAll(".tab-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.tab === tabId);
  });
  document.querySelectorAll(".tab-pane").forEach((p) => {
    p.classList.toggle("active", p.id === `tab-${tabId}`);
  });
  if (tabId === "waves" && state.lastResult?.simulation?.waveform) {
    renderWaveformCanvas();
  }
}

document.querySelectorAll(".tab-btn").forEach((btn) => {
  btn.addEventListener("click", () => switchTab(btn.dataset.tab));
});

$("numTx").addEventListener("input", (e) => {
  $("numTxVal").textContent = e.target.value;
});

$("fileUpload").addEventListener("change", async (e) => {
  const file = e.target.files[0];
  if (!file) return;
  state.activeFilename = file.name;
  $("rtlInput").value = await file.text();
  document.querySelectorAll(".chip").forEach((c) => c.classList.remove("active"));
});

$("btnFormatRtl").addEventListener("click", async () => {
  const code = $("rtlInput").value;
  if (!code.trim()) return;
  const resp = await fetch("/api/format", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ code }),
  });
  if (resp.ok) {
    const data = await resp.json();
    $("rtlInput").value = data.formatted;
  }
});

// AI Modal
$("btnAiSettings").addEventListener("click", () => $("aiModal").classList.remove("hidden"));
$("btnCloseModal").addEventListener("click", () => $("aiModal").classList.add("hidden"));
$("btnSaveAi").addEventListener("click", () => {
  state.aiConfig = {
    provider: $("aiProvider").value,
    model: $("aiModel").value.trim(),
    api_key: $("aiKey").value.trim(),
    base_url: $("aiBaseUrl").value.trim(),
  };
  $("aiModeLabel").textContent = $("aiProvider").options[$("aiProvider").selectedIndex].value;
  $("aiModal").classList.add("hidden");
});

async function loadHealthAndExamples() {
  try {
    const [hResp, exResp] = await Promise.all([fetch("/api/health"), fetch("/api/examples")]);
    if (hResp.ok) {
      const h = await hResp.json();
      const tc = h.toolchain || {};
      const pills = [
        ["pyslang + UVM 1.2", Boolean(tc.uvm_1_2_src)],
        ["iverilog", Boolean(tc.iverilog)],
        ["pyuvm", Boolean(tc.pyuvm)],
        ["Verible", Boolean(tc.verible_lint)],
      ];
      $("toolPills").innerHTML = pills
        .map(([name, ok]) => `<span class="pill ${ok ? "ok" : ""}">${name}: ${ok ? "READY" : "OFF"}</span>`)
        .join("");
    }
    if (exResp.ok) {
      state.examples = await exResp.json();
      const chips = $("exampleChips");
      chips.innerHTML = "";
      state.examples.forEach((ex, idx) => {
        const b = document.createElement("button");
        b.className = "chip" + (idx === 0 ? " active" : "");
        b.textContent = `${ex.title} (${ex.protocol})`;
        b.addEventListener("click", () => {
          document.querySelectorAll(".chip").forEach((c) => c.classList.remove("active"));
          b.classList.add("active");
          state.activeFilename = ex.filename;
          $("rtlInput").value = ex.rtl_code;
          $("userPrompt").value = ex.prompt;
        });
        chips.appendChild(b);
      });
      if (state.examples.length > 0) {
        state.activeFilename = state.examples[0].filename;
        $("rtlInput").value = state.examples[0].rtl_code;
        $("userPrompt").value = state.examples[0].prompt;
      }
    }
  } catch (err) {
    console.error(err);
  }
}

function renderUvmDiagram(analysis) {
  const mod = analysis.module_name;
  const proto = analysis.protocol.protocol.toUpperCase();
  const inCount = analysis.ports.filter((p) => p.direction === "input").length;
  const outCount = analysis.ports.filter((p) => p.direction !== "input").length;

  $("uvmDiagram").innerHTML = `
  <svg viewBox="0 0 820 270" width="100%" height="245" xmlns="http://www.w3.org/2000/svg" style="font-family:var(--sans)">
    <defs>
      <marker id="arrow" markerWidth="8" markerHeight="8" refX="7" refY="3.5" orient="auto">
        <polygon points="0 0, 8 3.5, 0 7" fill="#22d3ee" />
      </marker>
    </defs>
    <!-- uvm_test -->
    <rect x="14" y="14" width="792" height="242" rx="10" fill="#0d1526" stroke="#334155" stroke-dasharray="5 3"/>
    <text x="28" y="34" fill="#94a3b8" font-size="11" font-weight="700">${mod}_base_test (uvm_test)</text>

    <!-- uvm_env -->
    <rect x="30" y="46" width="520" height="196" rx="8" fill="#111d33" stroke="#3b82f6"/>
    <text x="44" y="65" fill="#93c5fd" font-size="11" font-weight="700">${mod}_env (uvm_env)</text>

    <!-- uvm_agent -->
    <rect x="46" y="78" width="270" height="150" rx="7" fill="#0f172a" stroke="#22d3ee"/>
    <text x="58" y="96" fill="#67e8f9" font-size="11" font-weight="700">${mod}_agent (UVM_ACTIVE)</text>

    <rect x="60" y="108" width="110" height="36" rx="5" fill="#162238" stroke="#38bdf8"/>
    <text x="115" y="130" text-anchor="middle" fill="#e2e8f0" font-size="11">sequencer</text>

    <rect x="60" y="170" width="110" height="40" rx="5" fill="#162238" stroke="#38bdf8"/>
    <text x="115" y="194" text-anchor="middle" fill="#e2e8f0" font-size="11">driver</text>

    <rect x="192" y="170" width="110" height="40" rx="5" fill="#162238" stroke="#38bdf8"/>
    <text x="247" y="194" text-anchor="middle" fill="#e2e8f0" font-size="11">monitor</text>

    <line x1="115" y1="144" x2="115" y2="168" stroke="#22d3ee" stroke-width="1.6" marker-end="url(#arrow)"/>

    <!-- Scoreboard & Coverage -->
    <rect x="348" y="88" width="184" height="58" rx="7" fill="#0f2922" stroke="#10b981"/>
    <text x="440" y="112" text-anchor="middle" fill="#6ee7b7" font-size="11.5" font-weight="700">${mod}_scoreboard</text>
    <text x="440" y="130" text-anchor="middle" fill="#a7f3d0" font-size="10">${proto} Reference Model</text>

    <rect x="348" y="164" width="184" height="58" rx="7" fill="#231c0f" stroke="#f59e0b"/>
    <text x="440" y="188" text-anchor="middle" fill="#fcd34d" font-size="11.5" font-weight="700">${mod}_coverage</text>
    <text x="440" y="206" text-anchor="middle" fill="#fde68a" font-size="10">covergroup + bins</text>

    <line x1="302" y1="184" x2="346" y2="122" stroke="#22d3ee" stroke-width="1.5" marker-end="url(#arrow)"/>
    <line x1="302" y1="192" x2="346" y2="192" stroke="#22d3ee" stroke-width="1.5" marker-end="url(#arrow)"/>

    <!-- Virtual Interface + DUT + SVA -->
    <rect x="582" y="64" width="206" height="48" rx="7" fill="#172033" stroke="#64748b"/>
    <text x="685" y="85" text-anchor="middle" fill="#e2e8f0" font-size="11" font-weight="700">${mod}_if (virtual interface)</text>
    <text x="685" y="101" text-anchor="middle" fill="#94a3b8" font-size="10">${inCount} inputs • ${outCount} outputs</text>

    <rect x="582" y="136" width="206" height="58" rx="7" fill="#132238" stroke="#22d3ee" stroke-width="2"/>
    <text x="685" y="162" text-anchor="middle" fill="#22d3ee" font-size="12.5" font-weight="700">DUT: ${mod}</text>
    <text x="685" y="179" text-anchor="middle" fill="#cbd5e1" font-size="10">Protocol: ${proto}</text>

    <rect x="582" y="204" width="206" height="36" rx="6" fill="#24152a" stroke="#c084fc"/>
    <text x="685" y="226" text-anchor="middle" fill="#e9d5ff" font-size="11">bind ${mod}_sva (SVA)</text>

    <line x1="170" y1="190" x2="580" y2="88" stroke="#38bdf8" stroke-width="1.3" stroke-dasharray="4 3" marker-end="url(#arrow)"/>
    <line x1="685" y1="112" x2="685" y2="134" stroke="#22d3ee" stroke-width="1.6" marker-end="url(#arrow)"/>
  </svg>`;
}

function renderAnalysis(analysis, plan = null) {
  $("archEmpty").classList.add("hidden");
  $("archContent").classList.remove("hidden");

  const yosysCells = analysis.yosys_summary?.num_cells ?? "-";
  $("archKpis").innerHTML = `
    <div class="kpi-card"><div class="kpi-label">Module</div><div class="kpi-val">${analysis.module_name}</div></div>
    <div class="kpi-card"><div class="kpi-label">Protocol</div><div class="kpi-val">${analysis.protocol.protocol.toUpperCase()} (${Math.round(analysis.protocol.confidence * 100)}%)</div></div>
    <div class="kpi-card"><div class="kpi-label">Ports / Params</div><div class="kpi-val">${analysis.ports.length} / ${analysis.parameters.length}</div></div>
    <div class="kpi-card"><div class="kpi-label">Clock / Reset</div><div class="kpi-val">${analysis.clocks[0]?.signal || "Comb"} / ${analysis.resets[0]?.signal || "None"}</div></div>
    <div class="kpi-card"><div class="kpi-label">Yosys Cells</div><div class="kpi-val">${yosysCells}</div></div>
  `;

  renderUvmDiagram(analysis);

  const tbody = $("portsTable").querySelector("tbody");
  tbody.innerHTML = analysis.ports
    .map((p) => `<tr><td><code>${p.name}</code></td><td>${p.direction}</td><td>${p.width}b</td><td>${p.role}</td></tr>`)
    .join("");

  const planBox = $("planSummary");
  if (plan) {
    planBox.innerHTML = `
      <div class="scenario-item"><strong>Scoreboard:</strong> ${plan.scoreboard_strategy}</div>
      ${plan.scenarios
        .map(
          (s) => `<div class="scenario-item"><strong>${s.name}</strong> (${s.category}, ${s.num_transactions} tx)<br/>${s.description}</div>`
        )
        .join("")}
      ${plan.assertions
        .map((a) => `<div class="scenario-item"><strong>SVA ${a.name}:</strong> ${a.property_summary}</div>`)
        .join("")}
    `;
  } else {
    planBox.innerHTML = `<div class="scenario-item">${analysis.protocol.rationale}</div>`;
  }
}

function renderFiles(files) {
  $("fileCountBadge").textContent = files.length;
  const groups = { uvm_sv: "SystemVerilog UVM 1.2", sva: "SVA Assertions", pyuvm: "Executable pyuvm", build: "Build & Scripts", report: "Reports" };
  const tree = $("fileTree");
  tree.innerHTML = "";

  Object.entries(groups).forEach(([cat, label]) => {
    const items = files.filter((f) => f.category === cat);
    if (!items.length) return;
    const h = document.createElement("div");
    h.className = "file-group-title";
    h.textContent = label;
    tree.appendChild(h);

    items.forEach((f) => {
      const btn = document.createElement("button");
      btn.className = "file-item" + (f.path === state.activeFilePath ? " active" : "");
      btn.textContent = f.path;
      btn.addEventListener("click", () => selectFile(f.path));
      tree.appendChild(btn);
    });
  });

  if (files.length && !state.activeFilePath) {
    selectFile(files[0].path);
  } else if (state.activeFilePath) {
    selectFile(state.activeFilePath);
  }
}

function selectFile(path) {
  const f = (state.lastResult?.files || []).find((x) => x.path === path);
  if (!f) return;
  state.activeFilePath = path;
  $("activeFileName").textContent = f.path;
  $("activeFileDesc").textContent = `— ${f.description}`;
  $("codeViewer").textContent = f.content;
  document.querySelectorAll(".file-item").forEach((el) => {
    el.classList.toggle("active", el.textContent === path);
  });
}

$("btnCopyFile").addEventListener("click", () => {
  navigator.clipboard.writeText($("codeViewer").textContent || "");
});

function renderSimulationAndHeal(resp) {
  const sim = resp.simulation;
  const val = resp.validation;
  const banner = $("simSummaryBanner");
  const badge = $("simStatusBadge");

  if (!sim.executed) {
    banner.className = "sim-banner";
    banner.textContent = `SV UVM Compile: ${val.summary}. Live simulation skipped.`;
    badge.className = "badge";
    badge.textContent = val.sv_compile_passed ? "SV OK" : "ERR";
  } else if (sim.passed) {
    banner.className = "sim-banner pass";
    banner.textContent = `PASS — ${sim.transactions_checked} UVM transactions checked, 0 scoreboard errors (${sim.sim_time_ns.toFixed(1)} ns on ${sim.simulator})`;
    badge.className = "badge pass";
    badge.textContent = "PASS";
  } else {
    banner.className = "sim-banner fail";
    banner.textContent = `FAIL — ${sim.scoreboard_errors} scoreboard errors (${sim.transactions_checked} checked)`;
    badge.className = "badge fail";
    badge.textContent = "FAIL";
  }

  $("healTimeline").innerHTML = (resp.heal_history || [])
    .map(
      (h) => `
      <div class="timeline-item">
        <strong>Iter ${h.iteration} • ${h.stage}</strong> — ${h.success ? "PASSED" : "REPAIRED"}<br/>
        <span>${h.actions_taken}</span>
      </div>`
    )
    .join("");

  const diags = val.diagnostics || [];
  $("diagList").innerHTML = diags.length
    ? diags
        .slice(0, 25)
        .map(
          (d) => `<div class="diag-item ${d.severity}"><strong>[${d.tool}] ${d.file}:${d.line}</strong><br/>${d.message}</div>`
        )
        .join("")
    : `<div class="diag-item">Zero errors or warnings reported.</div>`;

  $("simLog").textContent = sim.stdout_log || "No simulation output.";
}

function renderCoverage(sim) {
  const cov = sim.coverage || {
    toggle_coverage_pct: 0,
    functional_coverage_pct: 0,
    assertion_pass_count: 0,
    assertion_fail_count: 0,
    signal_toggles: {},
    functional_bins: [],
  };

  $("covKpis").innerHTML = `
    <div class="kpi-card"><div class="kpi-label">Toggle Coverage</div><div class="kpi-val">${cov.toggle_coverage_pct.toFixed(1)}%</div></div>
    <div class="kpi-card"><div class="kpi-label">Functional Coverage</div><div class="kpi-val">${cov.functional_coverage_pct.toFixed(1)}%</div></div>
    <div class="kpi-card"><div class="kpi-label">Assertions Passed</div><div class="kpi-val">${cov.assertion_pass_count}</div></div>
    <div class="kpi-card"><div class="kpi-label">Assertions Failed</div><div class="kpi-val" style="color:${cov.assertion_fail_count ? "var(--red)" : "var(--green)"}">${cov.assertion_fail_count}</div></div>
  `;

  const tEntries = Object.entries(cov.signal_toggles || {});
  $("toggleBars").innerHTML = tEntries.length
    ? tEntries
        .map(
          ([sig, info]) => `
        <div class="bar-row">
          <div class="bar-meta"><span>${sig} (${info.width}b)</span><span>${info.toggled_bits}/${info.width} bits (${info.pct}%)</span></div>
          <div class="bar-track"><div class="bar-fill" style="width:${info.pct}%"></div></div>
        </div>`
        )
        .join("")
    : `<div class="label-muted">Run simulation to measure VCD toggle coverage.</div>`;

  $("funcBins").innerHTML = (cov.functional_bins || []).length
    ? cov.functional_bins
        .map(
          (item) => `
        <div class="bin-card">
          <strong>${item.signal}</strong>
          <div>${Object.entries(item.bins)
            .map(([k, v]) => `<span class="bin-pill ${v > 0 ? "hit" : ""}">${k}: ${v}</span>`)
            .join("")}</div>
        </div>`
        )
        .join("")
    : `<div class="label-muted">No functional bins recorded yet.</div>`;
}

// Built-in HTML5 Canvas VCD Waveform Viewer
function renderWaveformCanvas() {
  const wf = state.lastResult?.simulation?.waveform;
  const canvas = $("waveCanvas");
  const ctx = canvas.getContext("2d");
  const wrap = $("waveWrap");

  if (!wf || !wf.signals || !wf.signals.length) {
    canvas.width = wrap.clientWidth || 700;
    canvas.height = 240;
    ctx.fillStyle = "#8b9bb4";
    ctx.font = "13px Inter, sans-serif";
    ctx.fillText("No VCD waveform loaded yet. Run simulation to view digital timing traces.", 24, 60);
    return;
  }

  const labelW = 155;
  const rowH = 34;
  const topPad = 28;
  const endTime = Math.max(wf.end_time || 100, 10);
  const baseWidth = Math.max((wrap.clientWidth || 760) - labelW - 24, 520);
  const plotW = Math.round(baseWidth * state.waveZoom);
  const totalW = labelW + plotW + 20;
  const totalH = topPad + wf.signals.length * rowH + 16;

  canvas.width = totalW;
  canvas.height = totalH;

  ctx.fillStyle = "#070b12";
  ctx.fillRect(0, 0, totalW, totalH);

  const timeToX = (t) => labelW + (t / endTime) * plotW;

  // Time ruler ticks
  ctx.strokeStyle = "#1e293b";
  ctx.fillStyle = "#64748b";
  ctx.font = "10.5px Consolas, monospace";
  const tickCount = Math.min(12, Math.max(5, Math.floor(plotW / 90)));
  for (let i = 0; i <= tickCount; i++) {
    const t = Math.round((endTime * i) / tickCount);
    const x = timeToX(t);
    ctx.beginPath();
    ctx.moveTo(x, topPad - 6);
    ctx.lineTo(x, totalH);
    ctx.stroke();
    ctx.fillText(`${t}`, x + 3, 16);
  }

  // Signals
  wf.signals.forEach((sig, idx) => {
    const yTop = topPad + idx * rowH;
    const yMid = yTop + rowH / 2;
    const yHigh = yTop + 6;
    const yLow = yTop + rowH - 6;

    // Row separator & label
    ctx.fillStyle = "#0b111d";
    ctx.fillRect(0, yTop, labelW - 4, rowH - 1);
    ctx.fillStyle = "#cbd5e1";
    ctx.font = "11.5px Consolas, monospace";
    ctx.fillText(`${sig.name}${sig.width > 1 ? `[${sig.width - 1}:0]` : ""}`, 8, yMid + 4);

    const changes = sig.changes || [];
    if (!changes.length) return;

    if (sig.width === 1) {
      ctx.strokeStyle = "#22d3ee";
      ctx.lineWidth = 1.6;
      ctx.beginPath();
      let prevY = yLow;
      changes.forEach(([t, val], cIdx) => {
        const x = timeToX(t);
        const targetY = val === "1" ? yHigh : yLow;
        if (cIdx === 0) {
          ctx.moveTo(x, targetY);
        } else {
          ctx.lineTo(x, prevY);
          ctx.lineTo(x, targetY);
        }
        prevY = targetY;
      });
      ctx.lineTo(timeToX(endTime), prevY);
      ctx.stroke();
    } else {
      changes.forEach(([t, val], cIdx) => {
        const x1 = timeToX(t);
        const nextT = cIdx + 1 < changes.length ? changes[cIdx + 1][0] : endTime;
        const x2 = timeToX(nextT);
        const w = Math.max(x2 - x1, 2);

        ctx.strokeStyle = "#38bdf8";
        ctx.fillStyle = "rgba(56, 189, 248, 0.12)";
        ctx.beginPath();
        ctx.moveTo(x1, yMid);
        ctx.lineTo(Math.min(x1 + 4, x2), yHigh);
        ctx.lineTo(Math.max(x2 - 4, x1), yHigh);
        ctx.lineTo(x2, yMid);
        ctx.lineTo(Math.max(x2 - 4, x1), yLow);
        ctx.lineTo(Math.min(x1 + 4, x2), yLow);
        ctx.closePath();
        ctx.fill();
        ctx.stroke();

        if (w > 26) {
          const hex = /^[01]+$/.test(val) ? "0x" + parseInt(val, 2).toString(16).toUpperCase() : val;
          ctx.fillStyle = "#e2e8f0";
          ctx.font = "10.5px Consolas, monospace";
          ctx.fillText(hex, x1 + 6, yMid + 3.5);
        }
      });
    }
  });

  // Cursor line
  const cx = timeToX(state.waveCursorTime);
  ctx.strokeStyle = "#f59e0b";
  ctx.lineWidth = 1.2;
  ctx.beginPath();
  ctx.moveTo(cx, 0);
  ctx.lineTo(cx, totalH);
  ctx.stroke();
}

$("waveCanvas").addEventListener("click", (e) => {
  const wf = state.lastResult?.simulation?.waveform;
  if (!wf) return;
  const rect = $("waveCanvas").getBoundingClientRect();
  const x = e.clientX - rect.left;
  const labelW = 155;
  const plotW = $("waveCanvas").width - labelW - 20;
  if (x < labelW) return;
  const ratio = Math.max(0, Math.min(1, (x - labelW) / plotW));
  state.waveCursorTime = Math.round(ratio * (wf.end_time || 100));

  // Sample signal values at cursor
  const vals = wf.signals.slice(0, 6).map((s) => {
    let cur = "?";
    for (const [t, v] of s.changes) {
      if (t <= state.waveCursorTime) cur = v;
      else break;
    }
    const fmt = /^[01]+$/.test(cur) && s.width > 1 ? "0x" + parseInt(cur, 2).toString(16).toUpperCase() : cur;
    return `${s.name}=${fmt}`;
  });
  $("waveCursorInfo").textContent = `Cursor: ${state.waveCursorTime} | ${vals.join("  ")}`;
  renderWaveformCanvas();
});

$("btnZoomIn").addEventListener("click", () => { state.waveZoom = Math.min(6, state.waveZoom * 1.4); renderWaveformCanvas(); });
$("btnZoomOut").addEventListener("click", () => { state.waveZoom = Math.max(0.5, state.waveZoom / 1.4); renderWaveformCanvas(); });
$("btnZoomFit").addEventListener("click", () => { state.waveZoom = 1.0; renderWaveformCanvas(); });

$("btnAnalyze").addEventListener("click", async () => {
  const rtl_code = $("rtlInput").value;
  if (!rtl_code.trim()) return;
  const resp = await fetch("/api/analyze", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ rtl_code, filename: state.activeFilename }),
  });
  const data = await resp.json();
  if (!resp.ok) {
    alert(data.detail || "Analysis failed");
    return;
  }
  renderAnalysis(data, null);
  switchTab("arch");
});

$("btnGenerate").addEventListener("click", async () => {
  const rtl_code = $("rtlInput").value;
  if (!rtl_code.trim()) return;
  $("genSpinner").classList.remove("hidden");
  $("btnGenerate").disabled = true;

  try {
    const resp = await fetch("/api/generate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        rtl_code,
        filename: state.activeFilename,
        user_prompt: $("userPrompt").value,
        num_transactions: parseInt($("numTx").value, 10),
        run_simulation: $("chkSim").checked,
        enable_self_heal: $("chkHeal").checked,
        ai_config: state.aiConfig,
      }),
    });
    const data = await resp.json();
    if (!resp.ok) {
      alert(data.detail || "Generation failed");
      return;
    }
    state.lastResult = data;
    state.activeFilePath = data.files[0]?.path || null;

    renderAnalysis(data.analysis, data.plan);
    renderFiles(data.files);
    renderSimulationAndHeal(data);
    renderCoverage(data.simulation);

    $("btnDownloadZip").disabled = false;
    $("btnDownloadVcd").disabled = !data.simulation?.vcd_path;
    if (data.simulation?.waveform) {
      state.waveCursorTime = 0;
      renderWaveformCanvas();
    }
    switchTab("sim");
  } finally {
    $("genSpinner").classList.add("hidden");
    $("btnGenerate").disabled = false;
  }
});

$("btnDownloadZip").addEventListener("click", () => {
  if (state.lastResult?.run_id) {
    window.location.href = `/api/runs/${state.lastResult.run_id}/download`;
  }
});

$("btnDownloadVcd").addEventListener("click", () => {
  if (state.lastResult?.run_id) {
    window.location.href = `/api/runs/${state.lastResult.run_id}/vcd`;
  }
});

loadHealthAndExamples();

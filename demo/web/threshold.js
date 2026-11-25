"use strict";

const $ = (id) => document.getElementById(id);
const fmt = (n) => Number(n).toLocaleString("zh-CN");
const HEX32 = /^[0-9a-fA-F]{32}$/;
const state = { sets: [null, null], backend: null, running: false, result: null, history: null, selectedFraction: null, recordsVisible: false, probSignature: null, probResult: null, curveSignature: null, curveResult: null };

function toast(message) {
  const el = $("toast");
  el.textContent = message;
  el.classList.add("show");
  clearTimeout(toast._timer);
  toast._timer = setTimeout(() => el.classList.remove("show"), 3200);
}

function fail(message, detail) {
  $("errorMessage").textContent = message;
  $("errorDetail").textContent = detail || "";
  $("errorDetail").classList.toggle("hidden", !detail);
  $("errorPanel").classList.remove("hidden");
  $("errorPanel").scrollIntoView({ behavior: "smooth", block: "center" });
}

function firstField(line) {
  let text = line.trim();
  if (!text) return "";
  if (text.startsWith('"')) {
    let out = "", i = 1;
    while (i < text.length) {
      if (text[i] === '"') {
        if (text[i + 1] === '"') { out += '"'; i += 2; continue; }
        i += 1; break;
      }
      out += text[i++];
    }
    return out.trim();
  }
  let cut = text.length;
  for (const ch of [",", "\t"]) {
    const at = text.indexOf(ch);
    if (at >= 0) cut = Math.min(cut, at);
  }
  return text.slice(0, cut).trim();
}

function parseItems(text) {
  const items = [], seen = new Set();
  for (const row of String(text).split(/\r?\n/)) {
    const value = firstField(row);
    if (!value || seen.has(value)) continue;
    seen.add(value); items.push(value);
    if (items.length > 4096) throw new Error("单方超过 4096 条上限");
  }
  return items;
}

async function hashItems(items) {
  const hashes = [], seen = new Set(), map = new Map();
  for (let i = 0; i < items.length; i += 1) {
    const value = items[i];
    const hash = HEX32.test(value) ? value.toLowerCase() : window.sha256Hex(value).slice(0, 32);
    if (!seen.has(hash)) { seen.add(hash); hashes.push(hash); map.set(hash, value); }
    if ((i + 1) % 2000 === 0) await new Promise((resolve) => setTimeout(resolve, 0));
  }
  return { hashes, map };
}

async function loadText(index, name, text) {
  const items = parseItems(text);
  if (!items.length) throw new Error(`${name} 没有有效元素`);
  const hashed = await hashItems(items);
  state.sets[index] = { name, items, hashes: hashed.hashes, map: hashed.map };
  renderSet(index);
  renderMeta();
}

async function loadFile(index, file) {
  try {
    const text = await file.text();
    await loadText(index, file.name, text);
    toast(`${file.name} 已在本机哈希，明文未上传`);
  } catch (error) {
    state.sets[index] = null;
    renderSet(index);
    fail(String(error.message || error));
  }
}

function renderSet(index) {
  const entry = state.sets[index];
  const count = $(index === 0 ? "countA" : "countB");
  const preview = $(index === 0 ? "previewA" : "previewB");
  if (!entry) {
    count.textContent = "未选择";
    preview.textContent = "每行一个元素；取第一个字段";
    return;
  }
  count.textContent = `${fmt(entry.items.length)} 行 / ${fmt(entry.hashes.length)} 哈希`;
  preview.textContent = entry.items.slice(0, 4).join("\n") + (entry.items.length > 4 ? `\n… 共 ${fmt(entry.items.length)} 行` : "");
}

function nextPow2(value) {
  let n = 64;
  while (n < value) n *= 2;
  return n;
}

function renderMeta() {
  const sizes = state.sets.map((entry) => (entry ? entry.hashes.length : 0));
  const max = Math.max(...sizes);
  const select = $("capacity");
  if (max) {
    const n = nextPow2(max);
    if (n <= 4096) {
      if (!Array.from(select.options).some((opt) => Number(opt.value) === n)) {
        const opt = document.createElement("option");
        opt.value = String(n); opt.textContent = String(n); select.appendChild(opt);
      }
      select.value = String(n);
    }
  }
  const ready = sizes.every((size) => size > 0);
  $("inputHint").textContent = ready
    ? `A=${fmt(sizes[0])} / B=${fmt(sizes[1])} 条哈希；GS 容量 ${select.value}，轮数 ${$("rounds").value}，target=${$("target").value}（count 必须严格大于 target）。`
    : "上传 A/B 两方文件后运行；也可载入样例。";
  $("runBtn").disabled = !ready || state.running || !(state.backend && state.backend.available);
  markProbabilityStale();
}

function renderBackend() {
  const el = $("backendBanner");
  const backend = state.backend || {};
  el.className = "backend-banner";
  el.textContent = "";
  const strong = document.createElement("strong");
  if (backend.available) {
    el.classList.add("ok");
    strong.textContent = "CCS'23 复现后端已就绪";
    el.appendChild(strong);
    el.appendChild(document.createTextNode(` · ${backend.protocol} · 最终 PSI 阶段：未提供（官方源码缺失）`));
  } else {
    el.classList.add("warn");
    strong.textContent = "CCS'23 复现后端不可用";
    el.appendChild(strong);
    el.appendChild(document.createTextNode(` · ${backend.error || "GS/MP-SPDZ 私有构建缺失"}`));
  }
}

async function refreshStatus() {
  try {
    const response = await fetch("/api/ccs23/status", { cache: "no-store" });
    state.backend = await response.json();
  } catch (error) {
    state.backend = { available: false, error: String(error) };
  }
  renderBackend();
  renderMeta();
}

function metric(label, value) {
  const box = document.createElement("div");
  box.className = "metric";
  const a = document.createElement("span"); a.textContent = label;
  const b = document.createElement("strong"); b.textContent = value;
  box.append(a, b);
  return box;
}

function probSignature() {
  const data = state.sets.map((entry) => (entry ? entry.hashes.join("") : ""));
  return [data[0], data[1], $("capacity").value, $("rounds").value, $("m").value, $("target").value].join("|");
}

function invalidateProbability(reason) {
  state.probSignature = null;
  state.probResult = null;
  const panel = $("ccsProb");
  if (!panel) return;
  panel.classList.add("pending");
  $("ccsProbValue").textContent = "—";
  $("ccsProbBar").style.width = "0%";
  $("ccsProbTrack").setAttribute("aria-valuenow", "0");
  $("ccsProbNote").textContent = reason || "上传 A/B 数据并运行 10 轮真实 GS + F-count 后显示";
  $("ccsProbMetrics").textContent = "";
  $("ccsProbRows").textContent = "等待运行当前数据的真实多轮实验…";
}

function markProbabilityStale() {
  if (state.probSignature && state.probSignature !== probSignature()) {
    invalidateProbability("数据或参数已改变，请重新运行 10 轮真实实验。旧结果已失效。");
  }
}

function renderProbabilityCurrent(data) {
  const rate = Number(data.accept_rate) || 0;
  const panel = $("ccsProb");
  panel.classList.remove("pending");
  $("ccsProbValue").textContent = `${(rate * 100).toFixed(1)}%`;
  $("ccsProbBar").style.width = `${Math.max(0, Math.min(100, rate * 100))}%`;
  $("ccsProbTrack").setAttribute("aria-valuenow", String(Math.round(rate * 100)));
  $("ccsProbNote").textContent =
    `当前 A/B 数据 · target=${data.target} · ${data.rounds} 轮 GS · ${data.trials} 次独立随机实验`;
  const grid = $("ccsProbMetrics");
  grid.textContent = "";
  grid.appendChild(metric("总实验次数", data.trials));
  grid.appendChild(metric("接受次数", data.accepted));
  grid.appendChild(metric("未接受次数", data.trials - data.accepted));
  grid.appendChild(metric("target（严格大于）", data.target));
  $("ccsProbRows").textContent = data.rows.map((row) =>
    `seed=${row.seed}  GS=${row.gs_count}/${row.gs_target}  F-count compare=${row.mpc_compare} count=${row.mpc_count}  ${row.agreement ? "一致" : "不一致"}`
  ).join("\n") + `\n\n${data.note}`;
  state.probResult = data;
  state.probSignature = probSignature();
}

async function runProbability() {
  if (state.running) return;
  if (!state.sets.every(Boolean)) { toast("请先上传 A/B 两方数据"); return; }
  const sig = probSignature();
  state.running = true;
  $("probRunBtn").disabled = true;
  $("probRunBtn").textContent = "当前数据真实 10 轮运行中…";
  try {
    const response = await fetch("/api/ccs23/experiment", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        sets: state.sets.map((entry) => entry.hashes),
        n: Number($("capacity").value),
        rounds: Number($("rounds").value),
        target: Number($("target").value),
        m: Number($("m").value),
        seed: Number($("seed").value),
        trials: 10,
      }),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
    if (probSignature() !== sig) {
      invalidateProbability("参数在运行期间发生变化；本次结果已丢弃，请按当前参数重新运行。");
      toast("参数已改变，概率结果已作废");
      return;
    }
    renderProbabilityCurrent(data);
    toast(`当前数据完成 10 轮：${data.accepted}/${data.trials} 接受`);
  } catch (error) {
    invalidateProbability(`运行失败：${error.message || error}`);
    fail(String(error.message || error));
  } finally {
    state.running = false;
    $("probRunBtn").disabled = false;
    $("probRunBtn").textContent = "运行 10 轮真实概率实验 →";
  }
}

function dataIntersectionSize() {
  if (!state.sets[0] || !state.sets[1]) return null;
  const b = new Set(state.sets[1].hashes);
  return state.sets[0].hashes.filter((hash) => b.has(hash)).length;
}

function curveSignature() {
  return ["curveTau", "curveK", "curveM", "curveN", "curveExperiments", "curveSeed", "curveZStep"]
    .map((id) => $(id).value).join("|");
}

function invalidateCurve(reason) {
  state.curveSignature = null;
  state.curveResult = null;
  $("curveMetrics").textContent = "";
  $("curveTable").textContent = "暂无实验数据。";
  $("curveChart").innerHTML = "";
  $("curveStatus").textContent = reason || "等待运行；真实 F-count 每轮约 1–3 秒，实验次数越多耗时越长。";
}

function markCurveStale() {
  if (state.curveSignature && state.curveSignature !== curveSignature()) {
    invalidateCurve("曲线参数已改变，旧曲线已失效；请重新运行。");
  }
}

function renderCurveChart(points, n) {
  const svg = $("curveChart");
  if (!points.length) { svg.innerHTML = ""; return; }
  const W = 640, H = 340, left = 68, right = 26, top = 38, bottom = 62;
  const pw = W - left - right, ph = H - top - bottom;
  const zmin = points[0].z, zmax = points[points.length - 1].z;
  const x = (z) => zmax === zmin ? left + pw / 2 : left + (z - zmin) / (zmax - zmin) * pw;
  const y = (r) => top + (1 - r) * ph;
  const parts = [];
  parts.push(`<circle cx="${left + 6}" cy="14" r="3.2" fill="#38e1d0"/><text x="${left + 15}" y="18" fill="#d9fbf5" font-size="10">GS 阶段</text>`);
  parts.push(`<circle cx="${left + 86}" cy="14" r="3.2" fill="#ffb86b"/><text x="${left + 95}" y="18" fill="#ffd9a0" font-size="10">GS+F-count 阶段</text>`);
  parts.push(`<text x="${left + 216}" y="18" fill="#8a9bb0" font-size="10">◌ 完整 pTPSI：未实现，不绘制</text>`);
  for (const tick of [0, 0.25, 0.5, 0.75, 1]) {
    const yy = y(tick);
    parts.push(`<line x1="${left}" y1="${yy}" x2="${W - right}" y2="${yy}" stroke="rgba(255,255,255,.1)" stroke-dasharray="3 5"/>`);
    parts.push(`<text x="${left - 9}" y="${yy + 4}" text-anchor="end" fill="#7891a8" font-size="11">${tick * 100}%</text>`);
  }
  parts.push(`<line x1="${left}" y1="${top}" x2="${left}" y2="${H - bottom}" stroke="rgba(255,255,255,.25)"/>`);
  parts.push(`<line x1="${left}" y1="${H - bottom}" x2="${W - right}" y2="${H - bottom}" stroke="rgba(255,255,255,.25)"/>`);
  if (points.length > 1) {
    const gsPath = points.map((p, i) => `${i ? "L" : "M"}${x(p.z).toFixed(1)},${y(p.gs_rate).toFixed(1)}`).join(" ");
    const pipePath = points.map((p, i) => `${i ? "L" : "M"}${x(p.z).toFixed(1)},${y(p.pipeline_rate).toFixed(1)}`).join(" ");
    parts.push(`<path d="${gsPath}" fill="none" stroke="#38e1d0" stroke-width="2.5" stroke-linejoin="round"/>`);
    parts.push(`<path d="${pipePath}" fill="none" stroke="#ffb86b" stroke-width="2.5" stroke-linejoin="round"/>`);
  }
  const stride = Math.max(1, Math.ceil(points.length / 9));
  points.forEach((p, index) => {
    const cx = x(p.z);
    const gsCy = y(p.gs_rate);
    const pipeCy = y(p.pipeline_rate);
    parts.push(`<circle cx="${cx}" cy="${gsCy}" r="3.5" fill="#38e1d0" stroke="#06131d" stroke-width="1.5"><title>z=${p.z} · GS ${p.gs_accepted}/${p.experiments} = ${(p.gs_rate * 100).toFixed(1)}% · mean GS count=${Number(p.mean_gs_count).toFixed(2)}</title></circle>`);
    parts.push(`<circle cx="${cx}" cy="${pipeCy}" r="3.5" fill="#ffb86b" stroke="#06131d" stroke-width="1.5"><title>z=${p.z} · GS+F-count ${p.pipeline_accepted}/${p.experiments} = ${(p.pipeline_rate * 100).toFixed(1)}% · mean MPC count=${p.mean_mpc_count == null ? "n/a" : Number(p.mean_mpc_count).toFixed(2)}</title></circle>`);
    if (index % stride === 0 || index === points.length - 1) {
      parts.push(`<text x="${cx}" y="${H - bottom + 20}" text-anchor="middle" fill="#7891a8" font-size="10">${p.z}</text>`);
    }
  });
  parts.push(`<text x="${W / 2}" y="${H - 8}" text-anchor="middle" fill="#7891a8" font-size="10">真实交集规模 z（N=${n}）</text>`);
  parts.push(`<text x="14" y="${H / 2}" transform="rotate(-90 14 ${H / 2})" text-anchor="middle" fill="#7891a8" font-size="10">实验接受概率</text>`);
  svg.innerHTML = parts.join("");
}

function renderCurve(data) {
  const points = data.points || [];
  state.curveResult = data;
  state.curveSignature = curveSignature();
  const grid = $("curveMetrics");
  grid.textContent = "";
  grid.appendChild(metric("参数", `k=${data.k} · τ=${data.tau}`));
  grid.appendChild(metric("m / N", `${data.m} / ${data.n}`));
  grid.appendChild(metric("GS 内部门限 τ_GS", data.gs_tau));
  grid.appendChild(metric("每 z 实验", data.experiments));
  grid.appendChild(metric("z 采样点", data.z_points));
  grid.appendChild(metric("总真实运行", data.total_runs));
  grid.appendChild(metric("内部 k0 / m2", `${data.internal_k} / ${data.internal_m2}`));
  grid.appendChild(metric("耗时", `${data.elapsed_s}s`));
  grid.appendChild(metric("完整 pTPSI", "未实现"));
  $("curveStatus").textContent =
    `N=${data.n} · k=${data.k} · τ=${data.tau} · m=${data.m} · τ_GS=${data.gs_tau} · ` +
    `z=0..${data.n} 步长 ${data.z_step} · 每 z ${data.experiments} 次 · ` +
    `共 ${data.total_runs} 次真实 GS + semi2k F-count · 用时 ${data.elapsed_s}s`;

  const box = $("curveTable");
  box.innerHTML = "";
  const table = document.createElement("table");
  table.className = "records-table";
  table.style.whiteSpace = "normal";
  const head = document.createElement("tr");
  for (const label of ["z", "实验次数", "GS 成功", "GS 接受率", "GS+F-count 成功", "GS+F-count 接受率", "平均 GS count", "平均 MPC count"]) {
    const th = document.createElement("th");
    th.textContent = label;
    head.appendChild(th);
  }
  table.appendChild(head);
  for (const p of points) {
    const tr = document.createElement("tr");
    const cells = [
      p.z,
      p.experiments,
      `${p.gs_accepted}/${p.experiments}`,
      probPct(p.gs_rate),
      `${p.pipeline_accepted}/${p.experiments}`,
      probPct(p.pipeline_rate),
      Number(p.mean_gs_count).toFixed(2),
      p.mean_mpc_count == null ? "n/a" : Number(p.mean_mpc_count).toFixed(2),
    ];
    for (const value of cells) {
      const td = document.createElement("td");
      td.textContent = String(value);
      tr.appendChild(td);
    }
    table.appendChild(tr);
  }
  const scroll = document.createElement("div");
  scroll.style.overflowX = "auto";
  scroll.appendChild(table);
  box.appendChild(scroll);

  const log = document.createElement("div");
  log.style.marginTop = "10px";
  log.style.whiteSpace = "pre-wrap";
  log.textContent = `实验摘要日志：${data.summary_log}\n` +
    (data.log_samples || []).slice(0, 6).map((x) =>
      `z=${x.z} trial=${x.trial} seed=${x.seed}\n  GS log: ${x.gs_log}\n  MPC log: ${x.mpc_log}`
    ).join("\n");
  box.appendChild(log);

  const note = document.createElement("div");
  note.style.marginTop = "8px";
  note.style.color = "#ffd9a0";
  note.textContent = data.full_psi_note;
  box.appendChild(note);

  renderCurveChart(points, data.n);
}

async function runCurve() {
  if (state.running) return;
  const tau = Number($("curveTau").value);
  const k = Number($("curveK").value);
  const m = Number($("curveM").value);
  const n = Number($("curveN").value);
  const experiments = Number($("curveExperiments").value);
  const seed = Number($("curveSeed").value);
  const zStep = Number($("curveZStep").value);
  if (!Number.isInteger(k) || k < 1 || k > 64) { toast("GS 并行次数 k 必须是 1..64"); return; }
  if (!Number.isInteger(tau) || tau < 0 || tau > k) { toast("交集门限 τ 必须在 0..k"); return; }
  if (!Number.isInteger(experiments) || experiments < 1 || experiments > 50) { toast("每 z 实验次数必须在 1..50"); return; }
  if (!Number.isInteger(seed) || seed < 1) { toast("随机种子必须是正整数"); return; }
  if (!Number.isInteger(zStep) || zStep < 0 || zStep > n) { toast("z 步长必须是 0 或 1..N"); return; }
  const sig = curveSignature();
  state.running = true;
  $("curveRunBtn").disabled = true;
  $("curveRunBtn").textContent = "真实 GS + F-count 运行中…";
  $("curveStatus").textContent =
    `正在按 z 逐一执行真实 GS 和两个 semi2k F-count 进程；每个 z ${experiments} 次实验，真实运行较慢，请勿关闭页面。`;
  try {
    const response = await fetch("/api/ccs23/real-curve", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ tau, k, m, n, experiments, seed, z_step: zStep }),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
    if (curveSignature() !== sig) {
      invalidateCurve("曲线运行期间参数发生变化；本次结果已丢弃，请按当前参数重新运行。");
      toast("参数已改变，曲线结果已作废");
      return;
    }
    renderCurve(data);
    toast(`真实曲线完成：${data.total_runs} 次 GS + F-count`);
  } catch (error) {
    invalidateCurve(`曲线运行失败：${error.message || error}`);
    fail(String(error.message || error));
  } finally {
    state.running = false;
    $("curveRunBtn").disabled = false;
    $("curveRunBtn").textContent = "运行真实 GS + F-count 曲线 →";
  }
}

function renderResult(data) {
  state.result = data;
  $("resultPanel").classList.remove("hidden");
  $("gsCount").textContent = `${fmt(data.gs_count)} / ${fmt(data.gs_target)}`;
  $("gsMeta").textContent = `GS count / target · 用时 ${data.gs_time || "n/a"}s`;
  $("mpcCount").textContent = `${fmt(data.mpc_count)} / compare=${data.mpc_compare}`;
  $("mpcMeta").textContent = `MPC count / compare · 用时 ${data.mpc_time || "n/a"}s · 通信 ${data.mpc_comm_mb || "n/a"} MB`;
  const accept = String(data.mpc_compare) === "1";
  $("decisionText").textContent = accept ? "达到门限（通过）" : "未达到门限（⊥）";
  $("decisionText").className = `decision-big ${accept ? "decision-accept" : "decision-reject"}`;
  $("decisionNote").textContent = accept
    ? "F-count 的 compare_result=1。官方源码没有最终 PSI 阶段，本页不输出交集，也不把该结果伪装成精确交集。"
    : "F-count 的 compare_result=0，协议应输出 ⊥。这是真实阈值判定，不是前端概率。";
  const grid = $("metricGrid");
  grid.textContent = "";
  grid.appendChild(metric("GS 轮数", data.rounds));
  grid.appendChild(metric("GS 容量 N", data.n));
  grid.appendChild(metric("GS count", data.gs_count));
  grid.appendChild(metric("F-count count", data.mpc_count));
  grid.appendChild(metric("一致性", data.agreement ? "GS == MPC" : "不一致"));
  grid.appendChild(metric("MPC 通信", `${data.mpc_comm_mb || "n/a"} MB`));
  $("detailBox").textContent = [
    `run_id: ${data.run_id}`,
    `seed: ${data.seed}`,
    `MPC 进程返回码: ${data.mpc_rc}`,
    `GS 日志: ${data.gs_log}`,
    `MPC 日志: ${data.mpc_log}`,
    "说明：GS/F-count 结果来自真实程序；最终 PSI 阶段未包含在官方 2023 源码中。",
  ].join("\n");
}

async function runOnce() {
  if (state.running) return;
  if (!state.sets.every(Boolean)) { toast("请先载入 A/B 两方数据"); return; }
  const n = Number($("capacity").value);
  const rounds = Number($("rounds").value);
  const target = Number($("target").value);
  const m = Number($("m").value);
  const seed = Number($("seed").value);
  if (!Number.isInteger(rounds) || rounds < 1 || rounds > 64) { toast("轮数必须是 1..64"); return; }
  if (!Number.isInteger(target) || target < 0 || target > rounds) { toast("target 必须在 0..轮数"); return; }
  if (!Number.isInteger(seed) || seed < 1) { toast("种子必须是正整数"); return; }
  state.running = true;
  $("runBtn").disabled = true;
  $("runBtn").textContent = "真实 GS + MPC 运行中…";
  try {
    const response = await fetch("/api/ccs23/run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        sets: state.sets.map((entry) => entry.hashes),
        n, rounds, target, m, seed,
      }),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
    renderResult(data);
    toast(`真实结果：GS=${data.gs_count}，F-count=${data.mpc_compare}/${data.mpc_count}`);
  } catch (error) {
    fail(String(error.message || error));
  } finally {
    state.running = false;
    $("runBtn").disabled = false;
    $("runBtn").textContent = "运行一次真实 GS + F-count →";
  }
}

async function runExperiment() {
  if (state.running) return;
  if (!state.sets.every(Boolean)) { toast("请先载入 A/B 两方数据"); return; }
  state.running = true;
  $("experimentBtn").disabled = true;
  $("experimentBtn").textContent = "真实 5 轮运行中…";
  try {
    const response = await fetch("/api/ccs23/experiment", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        sets: state.sets.map((entry) => entry.hashes),
        n: Number($("capacity").value),
        rounds: Number($("rounds").value),
        target: Number($("target").value),
        m: Number($("m").value),
        seed: Number($("seed").value),
        trials: 5,
      }),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
    $("experimentPanel").classList.remove("hidden");
    $("experimentMetrics").textContent = "";
    $("experimentMetrics").appendChild(metric("真实轮数", data.trials));
    $("experimentMetrics").appendChild(metric("通过", data.accepted));
    $("experimentMetrics").appendChild(metric("经验接受率", `${(data.accept_rate * 100).toFixed(1)}%`));
    $("experimentMetrics").appendChild(metric("target", data.target));
    $("experimentRows").textContent = data.rows.map((row) =>
      `seed=${row.seed}  GS=${row.gs_count}/${row.gs_target}  F-count compare=${row.mpc_compare} count=${row.mpc_count}  一致=${row.agreement}`
    ).join("\n") + `\n\n${data.note}`;
  } catch (error) {
    fail(String(error.message || error));
  } finally {
    state.running = false;
    $("experimentBtn").disabled = false;
    $("experimentBtn").textContent = "同一数据跑 5 轮真实实验";
  }
}

function exactGroup(fraction) {
  const groups = state.history ? state.history.groups : [];
  return groups.find((group) => Math.abs(group.fraction - Number(fraction)) < 1e-9) || null;
}

function probPct(value) {
  return `${(Number(value) * 100).toFixed(1)}%`;
}

function renderLineChart(groups, selected) {
  const svg = $("lineChart");
  if (!groups.length) { svg.innerHTML = ""; return; }
  const W = 640, H = 280, left = 64, right = 18, top = 24, bottom = 50;
  const pw = W - left - right, ph = H - top - bottom;
  const fmin = groups[0].fraction, fmax = groups[groups.length - 1].fraction;
  const x = (f) => fmax === fmin ? left + pw / 2 : left + (f - fmin) / (fmax - fmin) * pw;
  const y = (r) => top + (1 - r) * ph;
  const parts = [];
  for (const tick of [0, 0.25, 0.5, 0.75, 1]) {
    const yy = y(tick);
    parts.push(`<line x1="${left}" y1="${yy}" x2="${W - right}" y2="${yy}" stroke="rgba(255,255,255,.1)" stroke-dasharray="3 5"/>`);
    parts.push(`<text x="${left - 10}" y="${yy + 4}" text-anchor="end" fill="#7891a8" font-size="11">${tick * 100}%</text>`);
  }
  parts.push(`<line x1="${left}" y1="${top}" x2="${left}" y2="${H - bottom}" stroke="rgba(255,255,255,.25)"/>`);
  parts.push(`<line x1="${left}" y1="${H - bottom}" x2="${W - right}" y2="${H - bottom}" stroke="rgba(255,255,255,.25)"/>`);
  if (groups.length > 1) {
    const path = groups.map((group, index) => `${index ? "L" : "M"}${x(group.fraction).toFixed(1)},${y(group.accept_rate).toFixed(1)}`).join(" ");
    parts.push(`<path d="${path}" fill="none" stroke="#38e1d0" stroke-width="2.5" stroke-linejoin="round"/>`);
  }
  for (const group of groups) {
    const isSel = selected != null && Math.abs(group.fraction - selected) < 1e-9;
    const cx = x(group.fraction), cy = y(group.accept_rate);
    parts.push(`<circle cx="${cx}" cy="${cy}" r="${isSel ? 7 : 5}" fill="${isSel ? "#8b9cff" : "#38e1d0"}" stroke="#06131d" stroke-width="2"><title>f=${group.fraction.toFixed(2)} · ${group.accepted}/${group.trials} = ${probPct(group.accept_rate)}</title></circle>`);
    parts.push(`<text x="${cx}" y="${cy - 13}" text-anchor="middle" fill="#d9fbf5" font-size="11">${probPct(group.accept_rate)}</text>`);
    parts.push(`<text x="${cx}" y="${H - bottom + 22}" text-anchor="middle" fill="#7891a8" font-size="10">f=${group.fraction.toFixed(2)}</text>`);
  }
  parts.push(`<text x="${W / 2}" y="${H - 8}" text-anchor="middle" fill="#7891a8" font-size="10">交集比例</text>`);
  svg.innerHTML = parts.join("");
}

function renderBarChart(groups, selected) {
  const svg = $("barChart");
  if (!groups.length) { svg.innerHTML = ""; return; }
  const W = 640, H = 280, left = 56, right = 18, top = 24, bottom = 52;
  const pw = W - left - right, ph = H - top - bottom;
  const n = groups.length;
  const slot = pw / n;
  const barWidth = Math.min(70, slot * 0.56);
  const parts = [];
  for (const tick of [0, 0.25, 0.5, 0.75, 1]) {
    const yy = top + (1 - tick) * ph;
    parts.push(`<line x1="${left}" y1="${yy}" x2="${W - right}" y2="${yy}" stroke="rgba(255,255,255,.1)" stroke-dasharray="3 5"/>`);
    parts.push(`<text x="${left - 9}" y="${yy + 4}" text-anchor="end" fill="#7891a8" font-size="11">${tick * 100}%</text>`);
  }
  parts.push(`<line x1="${left}" y1="${top}" x2="${left}" y2="${H - bottom}" stroke="rgba(255,255,255,.25)"/>`);
  parts.push(`<line x1="${left}" y1="${H - bottom}" x2="${W - right}" y2="${H - bottom}" stroke="rgba(255,255,255,.25)"/>`);
  groups.forEach((group, index) => {
    const cx = left + slot * (index + 0.5);
    const h = Math.max(2, group.accept_rate * ph);
    const bx = cx - barWidth / 2, by = H - bottom - h;
    const isSel = selected != null && Math.abs(group.fraction - selected) < 1e-9;
    parts.push(`<rect x="${bx}" y="${by}" width="${barWidth}" height="${h}" rx="5" fill="${isSel ? "#8b9cff" : "#38e1d0"}" opacity="${isSel ? 1 : .78}"><title>f=${group.fraction.toFixed(2)} · ${group.accepted}/${group.trials} = ${probPct(group.accept_rate)}</title></rect>`);
    parts.push(`<text x="${cx}" y="${by - 7}" text-anchor="middle" fill="#d9fbf5" font-size="11">${probPct(group.accept_rate)}</text>`);
    parts.push(`<text x="${cx}" y="${H - bottom + 20}" text-anchor="middle" fill="#7891a8" font-size="10">f=${group.fraction.toFixed(2)}</text>`);
    parts.push(`<text x="${cx}" y="${H - bottom + 34}" text-anchor="middle" fill="#7891a8" font-size="9">${group.accepted}/${group.trials}</text>`);
  });
  parts.push(`<text x="${W / 2}" y="${H - 7}" text-anchor="middle" fill="#7891a8" font-size="10">交集比例</text>`);
  svg.innerHTML = parts.join("");
}

function renderSelected(group) {
  const noData = $("probNoData");
  if (!group) {
    $("selectedRate").textContent = "无数据";
    $("selectedSummary").textContent = "没有该交集比例的真实历史实验记录；本页不会插值或生成虚假概率。";
    noData.textContent = "该交集比例没有真实实验数据。请从下拉框选择已有实测点，或运行新的真实实验。";
    noData.classList.remove("hidden");
    $("recordsTable").innerHTML = "";
    $("recordsTitle").textContent = "RAW RECORDS · 无数据";
    return;
  }
  noData.classList.add("hidden");
  $("selectedRate").textContent = probPct(group.accept_rate);
  $("selectedSummary").textContent =
    `f=${group.fraction.toFixed(2)} · 通过 ${group.accepted} / 总实验 ${group.trials} · 未通过 ${group.trials - group.accepted} · ` +
    `平均 F-count count=${group.mean_count == null ? "n/a" : group.mean_count.toFixed(2)} · ` +
    `GS/MPC 一致率=${probPct(group.agreement_rate == null ? 0 : group.agreement_rate)}`;
  renderRecords(group);
}

function renderRecords(group) {
  const table = $("recordsTable");
  table.innerHTML = "";
  if (!group || !state.history) {
    $("recordsTitle").textContent = "RAW RECORDS · 无数据";
    return;
  }
  const rows = state.history.rows
    .filter((row) => Math.abs(row.fraction - group.fraction) < 1e-9)
    .sort((a, b) => a.seed - b.seed);
  $("recordsTitle").textContent = `RAW RECORDS · f=${group.fraction.toFixed(2)} · ${rows.length} 轮真实记录`;
  const head = document.createElement("tr");
  for (const label of ["seed", "GS count", "target", "F-count compare", "F-count count", "GS/MPC 一致", "判定"]) {
    const th = document.createElement("th"); th.textContent = label; head.appendChild(th);
  }
  table.appendChild(head);
  for (const row of rows) {
    const tr = document.createElement("tr");
    tr.className = String(row.mpc_compare) === "1" ? "accept" : "reject";
    const cells = [row.seed, row.gs_count, row.target, row.mpc_compare, row.mpc_count == null ? "n/a" : row.mpc_count, row.agreement, String(row.mpc_compare) === "1" ? "达到门限" : "⊥"];
    for (const value of cells) {
      const td = document.createElement("td"); td.textContent = String(value); tr.appendChild(td);
    }
    table.appendChild(tr);
  }
}

function setFraction(value) {
  const group = exactGroup(value);
  if (!group) {
    state.selectedFraction = null;
    $("fractionSelect").value = "";
    renderLineChart(state.history.groups, null);
    renderBarChart(state.history.groups, null);
    renderSelected(null);
    return;
  }
  state.selectedFraction = group.fraction;
  $("fractionSelect").value = group.fraction.toFixed(2);
  $("fractionQuery").value = group.fraction.toFixed(2);
  renderLineChart(state.history.groups, group.fraction);
  renderBarChart(state.history.groups, group.fraction);
  renderSelected(group);
}

function renderProbability(data) {
  $("probabilityPanel").classList.remove("hidden");
  const groups = data.groups || [];
  $("probSource").textContent = data.available
    ? `${data.source}。每个点是真实实验记录；悬停可看 接受/总次数。`
    : "尚无可用的真实历史实验数据。";
  const metrics = $("probMetrics");
  metrics.textContent = "";
  const totalTrials = groups.reduce((sum, group) => sum + group.trials, 0);
  const totalAccepted = groups.reduce((sum, group) => sum + group.accepted, 0);
  metrics.appendChild(metric("总实验次数", totalTrials));
  metrics.appendChild(metric("通过次数", totalAccepted));
  metrics.appendChild(metric("未通过次数", totalTrials - totalAccepted));
  metrics.appendChild(metric("实测比例点", groups.length));
  if (!groups.length) {
    renderLineChart([], null);
    renderBarChart([], null);
    renderSelected(null);
    return;
  }
  const select = $("fractionSelect");
  select.textContent = "";
  for (const group of groups) {
    const option = document.createElement("option");
    option.value = group.fraction.toFixed(2);
    option.textContent = `f=${group.fraction.toFixed(2)} · ${group.accepted}/${group.trials} = ${probPct(group.accept_rate)}`;
    select.appendChild(option);
  }
  const preferred = groups.find((group) => Math.abs(group.fraction - 0.10) < 1e-9) || groups[0];
  setFraction(preferred.fraction);
}

async function loadHistory() {
  try {
    const response = await fetch("/api/ccs23/history", { cache: "no-store" });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
    state.history = data;
    renderProbability(data);
    toast("已载入真实历史实验数据；曲线和柱状图均来自原始记录");
  } catch (error) {
    $("probabilityPanel").classList.remove("hidden");
    $("probSource").textContent = "历史实验数据加载失败。";
    $("probNoData").textContent = String(error.message || error);
    $("probNoData").classList.remove("hidden");
  }
}

async function loadSamples(kind) {
  try {
    const names = kind === "reject" ? ["ad_A.txt", "ad_C.txt"] : ["ad_A.txt", "ad_B.txt"];
    const responses = await Promise.all(names.map((name) => fetch(`/static/samples/${name}`, { cache: "no-store" })));
    if (responses.some((response) => !response.ok)) throw new Error("样例加载失败");
    const texts = await Promise.all(responses.map((response) => response.text()));
    await loadText(0, names[0], texts[0]);
    await loadText(1, names[1], texts[1]);
    if (kind === "reject") $("target").value = "8";
    toast(`${names.join(" + ")} 已载入；点击运行`);
  } catch (error) {
    fail(String(error.message || error));
  }
}

function resetAll() {
  state.sets = [null, null];
  state.result = null;
  state.recordsVisible = false;
  renderSet(0); renderSet(1); renderMeta();
  $("resultPanel").classList.add("hidden");
  $("experimentPanel").classList.add("hidden");
  $("errorPanel").classList.add("hidden");
  invalidateProbability("已清空 A/B 数据；请重新上传并运行 10 轮真实实验。");
}

function boot() {
  $("fileA").addEventListener("change", (event) => event.target.files[0] && loadFile(0, event.target.files[0]));
  $("fileB").addEventListener("change", (event) => event.target.files[0] && loadFile(1, event.target.files[0]));
  $("sampleBtn").addEventListener("click", () => loadSamples("pass"));
  $("sampleRejectBtn").addEventListener("click", () => loadSamples("reject"));
  $("clearBtn").addEventListener("click", resetAll);
  $("runBtn").addEventListener("click", runOnce);
  $("experimentBtn").addEventListener("click", runExperiment);
  $("historyBtn").addEventListener("click", () => { window.location.href = "/privacy"; });
  $("resetBtn").addEventListener("click", resetAll);
  $("probRunBtn").addEventListener("click", runProbability);
  $("curveRunBtn").addEventListener("click", runCurve);
  for (const id of ["capacity", "rounds", "m", "target"]) $(id).addEventListener("change", renderMeta);
  for (const id of ["curveTau", "curveK", "curveM", "curveN", "curveExperiments", "curveSeed", "curveZStep"]) $(id).addEventListener("change", markCurveStale);
  refreshStatus();
}

boot();

const $ = (id) => document.getElementById(id);
const fmt = (n) => Number(n).toLocaleString("zh-CN");
const DEFAULT_MAX_ITEMS = 1048576;
const MAX_FILE_BYTES = 48 * 1024 * 1024;

const state = {
  files: { a: null, b: null, c: null },
  busy: false,
  token: 0,
  timer: null,
  poller: null,
  result: null,
  backend: { exists: false, patched: false },
  remote: { configured: false, url: "", urls: [], reachable: false, ready_count: 0, fallback_used: false, error: "" },
  scenarios: [],
  scenario: null,
  capacityLog: "auto",
  sampleBusy: false,
  sampleToken: 0,
  distributed: { configured: false, enabled: false, ready: false, roles: [], nodes: [], error: "" },
  probe: null,
  runMode: "distributed-manual",
  staging: false,
  topology: [],
  resultManual: false,
  liveTimer: null,
  liveBusy: false,
  manual: {
    ids: { 0: "", 1: "", 2: "" },
    sizes: {},
    info: {},
    token: 0,
    error: "",
    autoIds: { 0: null, 1: null, 2: null },
    autoFailed: { 0: null, 1: null, 2: null },
  },
  limits: { max_items_per_party: DEFAULT_MAX_ITEMS, capacity_n_log: 20 },
};

function maxItems() {
  return Number((state.limits && state.limits.max_items_per_party) || DEFAULT_MAX_ITEMS);
}

function isDistributed() {
  return state.runMode === "distributed-direct"
    || state.runMode === "distributed-manual"
    || state.runMode === "distributed-relay";
}

function isManual() {
  return state.runMode === "distributed-manual";
}

function distributedTransport() {
  return state.runMode === "distributed-relay" ? "relay" : "direct";
}

function activeSizes() {
  if (isManual()) return [0, 1, 2].map((role) => Number(state.manual.sizes[role] || 0));
  return ["a", "b", "c"].map((role) => (state.files[role] ? state.files[role].items.length : 0));
}

function dataReady() {
  if (isManual()) return [0, 1, 2].every((role) => Boolean(state.manual.info[role]) && state.manual.sizes[role] > 0);
  return ["a", "b", "c"].every((role) => Boolean(state.files[role]));
}

function maxNLog() {
  return Math.min(20, Number((state.limits && state.limits.capacity_n_log) || 20));
}

function escapeHtml(value) {
  return String(value == null ? "" : value)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#039;");
}

function toast(message) {
  const el = $("toast");
  if (!el) return;
  el.textContent = message;
  el.classList.add("show");
  clearTimeout(toast._timer);
  toast._timer = setTimeout(() => el.classList.remove("show"), 3200);
}

function fail(message, detail) {
  state.busy = false;
  $("runBtn").disabled = false;
  $("setupPanel").classList.remove("hidden");
  $("progressPanel").classList.add("hidden");
  $("errorPanel").classList.remove("hidden");
  $("errorMessage").textContent = message;
  $("errorDetail").textContent = detail || "";
  $("errorDetail").classList.add("hidden");
  $("errorToggleBtn").classList.toggle("hidden", !detail);
  $("errorToggleBtn").textContent = "显示原始错误";
}

function scenarioById(id) {
  return state.scenarios.find((item) => item.id === id);
}

function cleanScenarioId(value) {
  const cleaned = String(value == null ? "" : value).trim().toLowerCase().replace(/[^a-z0-9_-]/g, "");
  return ["med", "gene", "ad", "ride"].includes(cleaned) ? cleaned : "";
}

function scenarioRoleText(scenario) {
  if (!scenario) return "A / B / C";
  return `A ${scenario.party_a} / B ${scenario.party_b} / C ${scenario.party_c}`;
}

function scenarioExampleText(scenario) {
  if (!scenario || !scenario.example) return "";
  const example = scenario.example;
  return `业务示例：${scenario.data_a} ${fmt(example.size_a)} / ${scenario.data_b} ${fmt(example.size_b)} / ${scenario.data_c} ${fmt(example.size_c)} → 共同 ${fmt(example.intersection)}；${scenario.threshold_label} = ${fmt(example.threshold)} 时通过。示例为合成数据，不代表本机实测。`;
}

function distributedRole(role) {
  return (state.distributed.roles || []).find((item) => Number(item.role) === Number(role));
}

function updateRunButton() {
  const button = $("runBtn");
  if (!button) return;
  if (state.runMode === "distributed-direct") button.textContent = "开始分布式真实求交 →";
  else if (state.runMode === "distributed-manual") button.textContent = "用三方 staged_id 开始求交 →";
  else if (state.runMode === "distributed-relay") button.textContent = "开始分布式（转发）→";
  else button.textContent = "开始单机真实求交 →";
}

function setRunMode(value, rerender = true) {
  state.runMode = value;
  document.querySelectorAll('input[name="runMode"]').forEach((input) => {
    input.checked = input.value === value;
  });
  const manual = isManual();
  const manualPanel = $("manualStaging");
  if (manualPanel) manualPanel.classList.toggle("hidden", !manual);
  const fileGrid = $("fileGrid");
  if (fileGrid) fileGrid.classList.toggle("hidden", manual);
  const sampleRow = $("sampleRow");
  if (sampleRow) sampleRow.classList.toggle("hidden", manual);
  const sampleDownloads = document.querySelector(".sample-downloads");
  if (sampleDownloads) sampleDownloads.classList.toggle("hidden", manual);
  const modeWarn = $("modePrivacyWarn");
  if (modeWarn) {
    const messages = {
      single: "<b>单机模式：</b>A/B/C 三份明文都在这个浏览器里。服务端只收到 128-bit 哈希，但这不能证明“数据不出域”，只能做功能对照。现场讲隐私请切到“各方自传”。",
      "distributed-direct": "<b>单人直传：</b>当前浏览器同时读取 A/B/C 三份明文，再分别传到三个节点；只适合联调，不作为隐私演示。",
      "distributed-relay": "<b>转发模式：</b>控制台会临时接收三方 128-bit 哈希；只在浏览器无法直连节点时使用。",
    };
    const message = messages[value] || "";
    modeWarn.innerHTML = message;
    modeWarn.classList.toggle("hidden", !message);
  }
  const setupLabel = $("setupLabel");
  if (setupLabel) setupLabel.textContent = manual ? "STEP 01 · 填写三方 staged_id" : "STEP 01 · 选择三份集合";
  const hint = $("perfHint");
  if (hint) hint.classList.toggle("hidden", manual);
  if (state.distributed && state.distributed.ready) {
    renderDistributed();
    renderBackendBanner();
  }
  renderPrivacyModeNote();
  renderPrivacyBoundary();
  updateRunButton();
  if (rerender) renderMeta();
}

function renderPrivacyModeNote() {
  const el = $("privacyModeNote");
  if (!el) return;
  let kind = "warn";
  let text = "";
  if (isManual()) {
    kind = "ok";
    text = "<b>隐私边界：</b>三方各自在自己的浏览器里读取并哈希，只有本角色的哈希进入自己的节点；控制台只收到 3 个 staged_id 和条数，不接收任何明文或哈希。交集只留在 P0 节点，P0 可在本节点 <code>/node</code> 输入 run_id 查看。";
  } else if (state.runMode === "distributed-direct") {
    text = "<b>单人联调模式：</b>当前浏览器会同时接触 A/B/C 三份明文，再把三份哈希分别送到三个节点。节点之间仍是真实协议通信，但现场演示隐私边界时请改用“各方自传”。";
  } else if (state.runMode === "distributed-relay") {
    text = "<b>兼容转发模式：</b>控制台会临时接收三方 128-bit 哈希再转发到节点；不保留交集元素。网络受限时才使用，生产演示优先各方自传。";
  } else {
    text = "<b>单机模式：</b>三份哈希发往同一后端，不能证明数据在参与方本地、跨机通信。只用于对照。";
  }
  const topology = state.distributed && state.distributed.topology_mode;
  const topoText = topologyNote(state.distributed || {});
  if (topology && topology !== "3-node" && topoText) {
    text += `<div style="margin-top:6px;color:#ffc06a">拓扑提醒：${escapeHtml(topoText)}。要证明“一台机器拿不到两边明文”，现场应使用三台独立物理节点。</div>`;
  }
  el.className = `node-status ${kind}`;
  el.innerHTML = text;
}

function renderPrivacyBoundary() {
  const grid = $("privacyGrid");
  const badge = $("privacyModeBadge");
  const caveat = $("privacyCaveat");
  if (!grid || !badge || !caveat) return;
  const scenario = state.scenario;
  const partyName = (key, fallback) => {
    if (!scenario) return fallback;
    return `${key} ${scenario[`party_${key.toLowerCase()}`] || fallback}`;
  };
  const dataName = (key, fallback) => (scenario && scenario[`data_${key.toLowerCase()}`]) || fallback;

  const parties = [
    {
      chip: "P0", key: "A", name: partyName("A", "A 方"), data: dataName("A", "本地方名单"),
      upload: "本机读取、浏览器哈希；只向 P0 节点提交 128-bit 哈希与 staged_id。",
      sees: "保留自己的明细；交集元素只留在本节点，默认不回传控制台，是否展示由 PSI_NODE_RESULT_EXPORT 控制。",
    },
    {
      chip: "P1", key: "B", name: partyName("B", "B 方"), data: dataName("B", "本地 B 名单"),
      upload: "本机读取、浏览器哈希；只向 P1 节点提交 128-bit 哈希与 staged_id。",
      sees: "只得到任务状态和门限判定；不获得交集元素，也看不到 A/C 的明细。",
    },
    {
      chip: "P2", key: "C", name: partyName("C", "C 方"), data: dataName("C", "本地 C 名单"),
      upload: "本机读取、浏览器哈希；只向 P2 节点提交 128-bit 哈希与 staged_id。",
      sees: "只得到任务状态和门限判定；不获得交集元素，也看不到 A/B 的明细。",
    },
  ];

  let controlReceives;
  let controlNever;
  let tone = "ok";
  let badgeText;
  let caveatText;
  if (isManual()) {
    badgeText = "各方自传 · 推荐现场模式";
    controlReceives = "staged_id、各方条数、运行状态、交集条数、交集摘要。";
    controlNever = "三方明文、128-bit 哈希、交集元素。";
    caveatText = "当前模式可以作为现场隐私叙事：控制台只拿到引用和统计，拿不到三方名单。低熵数据（手机号、身份证号）的裸 SHA-256 仍可被字典攻击，生产要换 OPRF / 加盐哈希；未达门限时协议只输出 ⊥。";
  } else if (state.runMode === "distributed-direct") {
    badgeText = "单人联调 · 隐私会降级";
    tone = "warn";
    controlReceives = "staged_id、条数、状态、交集条数、摘要；此外当前浏览器会同时接触 A/B/C 三份明文。";
    controlNever = "控制台服务端不接收集合，但当前浏览器不再是隐私边界。";
    caveatText = "当前是单人联调模式：一个浏览器同时读取三份明文，不能用来证明“数据不出域”。现场请切换到“各方自传”。";
  } else if (state.runMode === "distributed-relay") {
    badgeText = "转发兼容 · 控制台接触哈希";
    tone = "warn";
    controlReceives = "三方 128-bit 哈希、条数、状态、交集条数、摘要。";
    controlNever = "三方明文、交集元素。";
    caveatText = "转发模式会让控制台临时接收三方哈希，只在浏览器无法直连节点时使用；生产演示优先各方自传。";
  } else {
    badgeText = "单机旧模式 · 不能证明跨机";
    tone = "warn";
    controlReceives = "三份 128-bit 哈希、运行状态、交集条数与摘要。";
    controlNever = "明文、交集元素。";
    caveatText = "三份哈希发往同一后端，不能证明数据在参与方本地、跨机通信；只保留作对照。";
  }


  badge.className = `privacy-badge ${tone}`;
  badge.textContent = badgeText;
  grid.innerHTML = parties.map((party) => `
    <div class="privacy-col">
      <div class="privacy-col-head"><span class="privacy-chip">${party.chip}</span><b>${escapeHtml(party.name)}</b></div>
      <div class="privacy-row"><span>本机数据</span><strong>${escapeHtml(party.data)}</strong></div>
      <div class="privacy-row"><span>上传什么</span><p>${escapeHtml(party.upload)}</p></div>
      <div class="privacy-row"><span>运行后可见</span><p>${escapeHtml(party.sees)}</p></div>
    </div>`).join("") + `
    <div class="privacy-col control">
      <div class="privacy-col-head"><span class="privacy-chip">控制台</span><b>协调方 / 调度</b></div>
      <div class="privacy-row"><span>收到</span><p>${escapeHtml(controlReceives)}</p></div>
      <div class="privacy-row"><span>收不到</span><p>${escapeHtml(controlNever)}</p></div>
      <div class="privacy-row"><span>可讲结论</span><p>${isManual() ? "控制台不接触三方名单，只做编排和统计。" : "当前模式有隐私降级，现场必须如实说明。"}</p></div>
    </div>`;
  caveat.className = `privacy-caveat ${tone}`;
  caveat.textContent = caveatText;
}

function renderDistributed() {
  const el = $("distributedSummary");
  renderManualLinks();
  if (!el) return;
  const info = state.distributed || {};
  const roles = info.roles || [];
  const ready = Boolean(info.ready);
  const topology = topologyNote(info);
  document.querySelectorAll('input[name="runMode"]').forEach((input) => {
    if (!input.value.startsWith("distributed")) return;
    input.disabled = !ready;
    const label = input.closest(".mode-option");
    if (label) label.classList.toggle("disabled", !ready);
  });
  if (!ready && isDistributed()) setRunMode("single", false);
  if (!info.configured) {
    el.innerHTML = `未配置分布式节点，当前只能使用单机真实模式。复制 <code>demo/distributed-nodes.example.json</code> 为 <code>demo/distributed-nodes.json</code> 并填写节点地址。`;
    updateRunButton();
    return;
  }
  const chips = roles.map((item) => {
    const role = Number(item.role);
    const status = item.reachable && item.ready ? "ok" : "warn";
    const text = !item.reachable ? "不可达" : !item.ready ? "无二进制" : "在线";
    return `<span class="route-chip"><b>P${role}</b><span>${escapeHtml(item.node || "未配置")} · ${escapeHtml(item.advertise_host || "")}</span><span class="route-status ${status}"><i></i>${text}</span></span>`;
  }).join('<span class="route-arrow">↔</span>');
  el.innerHTML =
    `<b>${ready ? "分布式节点已就绪" : "分布式节点未全部就绪"}</b> · 端口基址 <code>${escapeHtml(info.port_base || "")}</code>` +
    (topology ? ` · ${escapeHtml(topology)}` : "") +
    (info.error ? ` · <span style="color:#ffc06a">${escapeHtml(info.error)}</span>` : "") +
    `<div class="route-line">${chips || "尚未配置角色"}</div>` +
    `<div class="hint" style="margin-top:8px">${isManual()
      ? "各方自传模式：每位参与方只把自己的集合上传到本节点，控制台只收到 staged_id。"
      : "直传模式：浏览器按角色把集合上传到对应节点，控制台只下发任务；转发模式：控制台临时接收哈希再转发。"}</div>`;
  renderProbe();
  renderPrivacyModeNote();
  renderPrivacyBoundary();
  updateRunButton();
}

function topologyNote(info) {
  const mode = info && info.topology_mode;
  if (mode === "3-node") return "3 台物理节点，P0/P1/P2 各自独立";
  if (mode === "2-node") {
    const co = (info.co_located || [])
      .map((item) => `P${(item.roles || []).join("/P")} 同机`)
      .join("、");
    return `2 台物理节点${co ? `（${co}）` : ""}，其余链路为真实跨机通信`;
  }
  if (mode === "single-node") return "所有角色在同一物理节点，不能证明跨机通信";
  return "";
}

function renderProbe() {
  const el = $("probeResult");
  if (!el) return;
  const data = state.probe;
  if (!data) {
    el.classList.add("hidden");
    return;
  }
  el.classList.remove("hidden");
  if (data.skipped) {
    el.className = "node-status warn";
    el.textContent = data.note || "没有跨机链路可探测。";
    return;
  }
  el.className = `node-status ${data.ok ? "ok" : "bad"}`;
  const edges = (data.edges || []).map((edge) => {
    const target = edge.to_role == null ? "?" : `P${edge.to_role}`;
    const ms = edge.elapsed_ms != null ? ` ${edge.elapsed_ms}ms` : "";
    const detail = edge.ok ? "" : ` · ${escapeHtml(edge.error || "不可达")}`;
    return `<span class="probe-edge"><b>${edge.ok ? "✓" : "✗"}</b>` +
      `${escapeHtml(edge.from_node || "")} P${edge.from_role}→${target} ` +
      `${escapeHtml(edge.to_node || "")}${ms}${detail}</span>`;
  }).join("");
  el.innerHTML = `<b>${data.ok ? "节点互通正常" : "存在跨机链路不通"}</b>` +
    `<div style="margin-top:6px">${edges || "没有返回链路结果"}</div>`;
}

async function probeNetwork() {
  const button = $("probeBtn");
  const el = $("probeResult");
  if (button) button.disabled = true;
  if (el) {
    el.classList.remove("hidden");
    el.className = "node-status warn";
    el.textContent = "正在从各节点访问对端节点的 HTTP 端口…";
  }
  try {
    const response = await fetch("/api/distributed/probe", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: "{}",
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
    state.probe = data;
    renderProbe();
    toast(data.ok ? "节点互通自检通过" : "节点互通自检发现不通的链路");
  } catch (error) {
    if (el) {
      el.classList.remove("hidden");
      el.className = "node-status bad";
      el.textContent = `节点互通自检失败：${error.message}`;
    }
    toast(`节点互通自检失败：${error.message}`);
  } finally {
    if (button) button.disabled = false;
  }
}

async function stageRole(role) {
  const node = distributedRole(role);
  if (!node || !node.url) throw new Error(`P${role} 没有配置节点地址`);
  const label = ["a", "b", "c"][role].toUpperCase();
  const entry = state.files[["a", "b", "c"][role]];
  if (!entry) throw new Error(`${label} 方还没有载入文件`);
  $("progressStage").textContent = `正在把 ${label} 方集合直传到 ${node.node}（不经过控制台）…`;
  const response = await fetch(`${String(node.url).replace(/\/$/, "")}/api/node/stage`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      role,
      set: entry.hashes.join("\n"),
      scenario: state.scenario ? state.scenario.id : "ad",
      ttl: 1800,
    }),
  });
  const data = await response.json();
  if (!response.ok) throw new Error(`${node.node} 暂存失败：${data.error || `HTTP ${response.status}`}`);
  return { node: data.node || node.node, id: data.staged_id, count: data.count };
}

function stagedInputId(role) {
  return `stagedP${role}`;
}

function normalizeStagedId(raw) {
  return String(raw || "").trim().replace(/^P?[0-2]\s*[:=]\s*/i, "").trim();
}

function manualIds() {
  const ids = {};
  [0, 1, 2].forEach((role) => {
    const input = $(stagedInputId(role));
    ids[role] = normalizeStagedId(input ? input.value : "");
  });
  return ids;
}

function validStagedId(value) {
  return /^[A-Za-z0-9_.-]{6,80}$/.test(String(value || ""));
}

function setManualStatus(text, kind = "") {
  const el = $("manualStatus");
  if (!el) return;
  el.textContent = text;
  el.className = `node-status${kind ? ` ${kind}` : ""}`;
}

function renderManualLinks() {
  const el = $("nodeLinks");
  if (!el) return;
  const roles = (state.distributed && state.distributed.roles) || [];
  const scenarioId = cleanScenarioId(state.scenario && state.scenario.id) || "med";
  el.innerHTML = roles.map((item) => {
    const base = String(item.url || "").replace(/\/$/, "");
    if (!base) return "";
    return `<a class="node-link" href="${escapeHtml(base)}/participant?role=${Number(item.role)}&scenario=${encodeURIComponent(scenarioId)}" target="_blank" rel="noreferrer">` +
      `<b>P${Number(item.role)}</b> ${escapeHtml(item.node || "")} · 打开参与方页</a>`;
  }).join("");
}

async function refreshManual(silent = false) {
  if (!isManual()) return dataReady();
  const ids = manualIds();
  const token = ++state.manual.token;
  state.manual.ids = ids;
  state.manual.info = {};
  state.manual.sizes = {};
  let firstError = "";
  [0, 1, 2].forEach((role) => {
    const input = $(stagedInputId(role));
    if (input) input.classList.remove("invalid");
  });
  if ([0, 1, 2].every((role) => !ids[role])) {
    state.manual.error = "";
    setManualStatus("请把三方各自节点的 staged_id 填进来；控制台只保存引用。", "warn");
    renderMeta();
    return false;
  }
  if (!silent) setManualStatus("正在向 P0/P1/P2 节点核对 staged_id…");
  const results = await Promise.all([0, 1, 2].map(async (role) => {
    const id = ids[role];
    if (!validStagedId(id)) {
      firstError = firstError || `P${role} 的 staged_id 格式不正确`;
      const input = $(stagedInputId(role));
      if (input) input.classList.add("invalid");
      return;
    }
    const node = distributedRole(role);
    if (!node || !node.url) {
      firstError = firstError || `P${role} 没有配置节点地址`;
      return;
    }
    try {
      const response = await fetch(`${String(node.url).replace(/\/$/, "")}/api/node/staged?id=${encodeURIComponent(id)}`, { cache: "no-store" });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
      if (data.role != null && Number(data.role) !== role) {
        throw new Error(`这个 id 实际属于 P${data.role}`);
      }
      state.manual.info[role] = data;
      state.manual.sizes[role] = Number(data.count || 0);
    } catch (error) {
      firstError = firstError || `P${role}：${error.message}`;
      const input = $(stagedInputId(role));
      if (input) input.classList.add("invalid");
    }
  }));
  if (token !== state.manual.token) return dataReady();
  state.manual.error = firstError;
  if (firstError) {
    setManualStatus(`核对失败：${firstError}`, "bad");
  } else if (dataReady()) {
    const detail = [0, 1, 2].map((role) => {
      const info = state.manual.info[role] || {};
      return `P${role}@${info.node || "节点"} ${fmt(state.manual.sizes[role])} 条`;
    }).join(" · ");
    setManualStatus(`三方暂存已核对：${detail}。控制台只保存 staged_id，不接收集合。`, "ok");
  } else {
    setManualStatus("三个 staged_id 都填写后，才能开始协议。", "warn");
  }
  renderMeta();
  return dataReady();
}

async function pollLiveStaged() {
  if (!isManual() || state.liveBusy || state.busy) return;
  state.liveBusy = true;
  const controller = new AbortController();
  const abortTimer = setTimeout(() => controller.abort(), 7000);
  try {
    const response = await fetch("/api/agent/staged/live?max_age=300", {
      cache: "no-store",
      signal: controller.signal,
    });
    if (!response.ok) return;
    const data = await response.json();
    const wanted = cleanScenarioId(state.scenario && state.scenario.id);
    const latest = {};
    for (const item of Array.isArray(data.staged) ? data.staged : []) {
      const role = Number(item.role);
      if (![0, 1, 2].includes(role)) continue;
      const itemScenario = cleanScenarioId(item.scenario);
      if (wanted && itemScenario && itemScenario !== wanted) continue;
      if (!latest[role]) latest[role] = item;
    }
    let discovered = 0;
    const autoFilled = [];
    [0, 1, 2].forEach((role) => {
      const item = latest[role];
      const input = $(stagedInputId(role));
      if (!item || !item.staged_id || !input) return;
      const current = input.value.trim();
      const autoId = state.manual.autoIds[role];
      if (current && current !== autoId) return;
      if (current === item.staged_id) return;
      if (state.manual.autoFailed[role] === item.staged_id) return;
      input.value = item.staged_id;
      state.manual.autoIds[role] = item.staged_id;
      state.manual.autoFailed[role] = null;
      discovered += 1;
      autoFilled.push(role);
    });
    if (!discovered) {
      if ([0, 1, 2].every((role) => !state.manual.info[role])) {
        setManualStatus("自动发现已开启：参与方提交后，这里会自动填入 staged_id。", "");
      }
      return;
    }
    await refreshManual(true);
    [0, 1, 2].forEach((role) => {
      if (!autoFilled.includes(role)) return;
      if (state.manual.info[role]) return;
      state.manual.autoFailed[role] = state.manual.autoIds[role];
    });
    const filled = [0, 1, 2].filter((role) => Boolean(state.manual.info[role])).length;
    if (filled === 3) {
      setManualStatus("已自动发现三方上传并核对通过，可以直接开始求交。", "ok");
    } else {
      setManualStatus(`已自动发现 ${discovered} 个新上传，已核对 ${filled}/3，等待其余参与方提交…`, "warn");
    }
  } catch (_) {
    // 手工输入与刷新按钮始终可用；自动发现只是便捷通道。
  } finally {
    clearTimeout(abortTimer);
    state.liveBusy = false;
  }
}

function startLiveStagePolling() {
  if (state.liveTimer) clearInterval(state.liveTimer);
  pollLiveStaged();
  state.liveTimer = setInterval(() => {
    if (!document.hidden) pollLiveStaged();
  }, 2000);
}

function renderTopology(nodes, transport, privacy, manual = false) {
  const panel = $("topologyPanel");
  if (!panel) return;
  const list = Array.isArray(nodes) ? nodes : [];
  panel.classList.remove("hidden");
  const direct = transport !== "distributed-relay";
  const modeLabel = manual ? "各方自传" : (direct ? "单人直传" : "转发");
  const note = manual
    ? "三位参与方各自在自己的节点上传，控制台只收到 staged_id；每个节点只持有自己那一方的集合。"
    : (privacy && privacy.note) || (direct
      ? "一个浏览器按角色分别上传三份集合到对应节点；每个节点只收到自己的集合，控制台不接收哈希。"
      : "控制台临时接收哈希后转发到节点。");
  $("topologySummary").innerHTML =
    `<b>${modeLabel}</b> · ` + escapeHtml(note);
  if (!list.length) {
    $("topologyGrid").innerHTML = `<div class="node-card"><div class="node-name">等待节点状态…</div><div class="node-host">节点代理启动后这里会显示 P0/P1/P2 的地址、数据量和阶段。</div></div>`;
    return;
  }
  const stateText = { running: "运行中", done: "完成", failed: "失败", cancelled: "已取消", starting: "启动中" };
  $("topologyGrid").innerHTML = list.map((node) => {
    const role = Number(node.role);
    const state = node.state || "starting";
    const metrics = [
      ["数据量", node.input_count == null ? "—" : `${fmt(node.input_count)} 条`],
      ["耗时", node.elapsed == null ? "—" : `${Number(node.elapsed).toFixed(2)}s`],
      ["离线/份额/交集", `${Number(node.offline_s || 0).toFixed(2)} / ${Number(node.share_s || 0).toFixed(2)} / ${Number(node.intersection_s || 0).toFixed(2)}s`],
      ["通信量", node.comm_mb == null ? "—" : `${Number(node.comm_mb).toFixed(1)} MB`],
    ];
    const logs = (node.log_tail || []).filter(Boolean).slice(-3).join("\n");
    const network = node.listening ? "协议端口已监听" : (node.ready_for_p0 ? "P0 已接入" : "—");
    return `<article class="node-card">
      <div class="node-head"><span class="node-role-badge">P${role} · ${escapeHtml(node.role_name || "")}</span><span class="node-state ${escapeHtml(state)}">${stateText[state] || state}</span></div>
      <div class="node-name">${escapeHtml(node.node || "未命名节点")}</div>
      <div class="node-host">${escapeHtml(node.advertise_host || node.url || "")}</div>
      <div class="node-host">网络：${escapeHtml(network)}</div>
      <div class="node-metrics">${metrics.map(([label, value]) => `<div><span>${label}</span><strong>${value}</strong></div>`).join("")}</div>
      ${logs ? `<pre class="node-log">${escapeHtml(logs)}</pre>` : ""}
      ${node.state === "failed" && node.message ? `<p class="node-note">${escapeHtml(node.message)}</p>` : ""}
    </article>`;
  }).join("");
}

function renderBackendBanner() {
  const el = $("backendBanner");
  if (!el) return;
  const backend = state.backend || {};
  const remote = state.remote || {};
  el.textContent = "";
  el.className = "backend-banner";
  const strong = document.createElement("strong");

  if (state.distributed && state.distributed.ready) {
    el.classList.add("ok");
    strong.textContent = "分布式真实后端已就绪";
    el.appendChild(strong);
    const detail = document.createElement("span");
    const roles = (state.distributed.roles || [])
      .map((item) => `P${item.role}@${item.node}(${item.advertise_host})`)
      .join(" · ");
    detail.textContent = ` · ${roles}。${isManual()
      ? "各方自传模式下每个节点只收到自己那一方的集合，控制台只保存 staged_id。"
      : "直传模式下每个节点只收到自己的集合，控制台不参与密文转发。"}`;
    el.appendChild(detail);
    return;
  }

  if (backend.exists) {
    el.classList.add("ok");
    if (backend.source === "remote") {
      strong.textContent = backend.remote_fallback_used
        ? "远程真实后端已就绪（备用）"
        : "远程真实后端已就绪";
      el.appendChild(strong);
      const detail = document.createElement("span");
      const remoteUrls = backend.remote_urls || remote.urls || [];
      const backupNote = remoteUrls.length > 1
        ? `（主/备共 ${remoteUrls.length} 个，${backend.remote_fallback_used ? "主后端不可达，已自动切到备用" : "主后端可用"}）`
        : "";
      detail.textContent = ` · ${backend.remote_url || backend.binary}${backupNote}。浏览器本地做 SHA-256，只有哈希发往服务器；首页的演示模式也仍可使用。`;
      el.appendChild(detail);
    } else {
      strong.textContent = backend.patched ? "本机真实后端已就绪（已打补丁）" : "本机真实后端已就绪（未打补丁）";
      el.appendChild(strong);
      const detail = document.createElement("span");
      detail.textContent = ` · ${backend.binary || "MYPSI_BIN"}${backend.patched ? "，可演示未达到门限" : "，只能演示达到门限"}。首页的演示模式也仍可使用。`;
      el.appendChild(detail);
    }
    return;
  }

  el.classList.add("warn");
  strong.textContent = "当前只有演示模式可用";
  el.appendChild(strong);
  const detail = document.createElement("span");
  if (remote.configured) {
    const remoteUrls = remote.urls || [];
    const tried = remoteUrls.length > 1 ? `（已尝试 ${remoteUrls.length} 个地址）` : "";
    detail.textContent = ` · 远程 ${remote.url || ""}${tried} 不可达：${remote.error || "未知原因"}。${backend.note || ""}`;
  } else {
    detail.textContent = " · 本机没有 Linux 真实二进制。";
  }
  el.appendChild(detail);

  const linkUrl = remote.configured && remote.reachable ? (backend.public_url || remote.url) : "";
  if (linkUrl) {
    const prefix = document.createElement("span");
    prefix.textContent = " 真实数据请打开 ";
    el.appendChild(prefix);
    const link = document.createElement("a");
    link.href = `${String(linkUrl).replace(/\/$/, "")}/real`;
    link.target = "_blank";
    link.rel = "noopener";
    link.textContent = link.href;
    el.appendChild(link);
    const tail = document.createElement("span");
    tail.textContent = "（或在服务器上启动 PSI Demo Server (Linux - Real Data)）。";
    el.appendChild(tail);
  } else {
    const tail = document.createElement("span");
    tail.textContent = " 请在 Linux 服务器设置 MYPSI_BIN，或设置 PSI_REMOTE 指向已配好的服务器后重启。";
    el.appendChild(tail);
  }
}

function backendPoolItems() {
  if (state.distributed && state.distributed.ready) {
    return (state.distributed.roles || []).map((item) => ({
      role: "node",
      url: `P${item.role} ${item.node || "未配置"} · ${item.advertise_host || ""}`,
      ready: true,
      reachable: true,
      selected: true,
      tag: "分布式",
      error: "",
    }));
  }
  const backend = state.backend || {};
  const remote = state.remote || {};
  const candidates = backend.remote_candidates || remote.candidates || [];
  if (Array.isArray(candidates) && candidates.length) return candidates;
  if (backend.exists && backend.source !== "remote") {
    return [{
      role: "local",
      url: backend.binary || "MYPSI_BIN",
      ready: true,
      reachable: true,
      selected: true,
      error: "",
    }];
  }
  return [];
}

function renderBackendPool() {
  const el = $("backendPool");
  if (!el) return;
  const items = backendPoolItems();
  el.textContent = "";
  if (!items.length) {
    el.hidden = true;
    return;
  }
  el.hidden = false;
  for (const item of items) {
    const chip = document.createElement("span");
    const role = item.role === "primary" ? "主" : item.role === "local" ? "本机" : item.role === "node" ? "节点" : "备";
    const status = item.tag || (!item.reachable ? "不可达" : !item.ready ? "无真实后端" : item.selected ? "已选中" : "在线");
    chip.className = "backend-chip";
    if (item.ready) chip.classList.add("ready");
    if (item.selected) chip.classList.add("selected");
    if (!item.ready) chip.classList.add("offline");
    chip.title = item.error || item.url || "";
    const dot = document.createElement("i");
    dot.className = "dot";
    chip.appendChild(dot);
    const roleEl = document.createElement("span");
    roleEl.className = "role";
    roleEl.textContent = role;
    chip.appendChild(roleEl);
    const addr = document.createElement("span");
    addr.className = "addr";
    addr.textContent = item.url || "未配置地址";
    chip.appendChild(addr);
    const tag = document.createElement("span");
    tag.className = "tag";
    tag.textContent = status;
    chip.appendChild(tag);
    el.appendChild(chip);
  }
  const button = document.createElement("button");
  button.type = "button";
  button.className = "backend-refresh";
  button.dataset.backendRefresh = "1";
  button.textContent = "重新检测";
  el.appendChild(button);
}

function updateModePill() {
  if (state.distributed && state.distributed.ready) {
    $("modePill").textContent = "分布式真实后端";
  } else if (!state.backend.exists) {
    $("modePill").textContent = "仅演示模式";
  } else if (state.backend.source === "remote") {
    $("modePill").textContent = state.backend.remote_fallback_used
      ? "远程真实后端（备用）"
      : "远程真实后端";
  } else if (!state.backend.patched) {
    $("modePill").textContent = "后端未打补丁";
  } else {
    $("modePill").textContent = "本机真实后端";
  }
}

async function refreshBackends() {
  const button = document.querySelector("[data-backend-refresh]");
  if (button) button.disabled = true;
  const wasSingle = state.runMode === "single";
  try {
    const response = await fetch("/api/backends?refresh=1", { cache: "no-store" });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const payload = await response.json();
    state.backend = payload.backend || state.backend;
    state.remote = payload.remote || state.remote;
    if (payload.distributed) state.distributed = payload.distributed;
    updateModePill();
    renderBackendBanner();
    renderBackendPool();
    renderDistributed();
    renderMeta();
    if (state.distributed.ready && wasSingle) setRunMode("distributed-manual");
    if (state.distributed.ready) {
      toast("分布式真实后端检测完成，可以开始运行");
    } else if (!state.backend.exists) {
      toast("真实后端均不可用；演示模式仍可使用");
    } else if (state.backend.remote_fallback_used) {
      toast("主后端不可达，已自动切到备用后端");
    } else {
      toast("真实后端检测完成，可以开始运行");
    }
  } catch (error) {
    toast(`检测失败：${error.message}`);
  } finally {
    const next = document.querySelector("[data-backend-refresh]");
    if (next) next.disabled = false;
  }
}

async function refreshDistributed() {
  try {
    const response = await fetch("/api/distributed/status?refresh=1", { cache: "no-store" });
    if (!response.ok) return;
    const data = await response.json();
    const wasSingle = state.runMode === "single";
    state.distributed = data;
    renderDistributed();
    renderBackendBanner();
    renderBackendPool();
    updateModePill();
    renderMeta();
    syncSampleButtons();
    if (data.ready && wasSingle) setRunMode("distributed-manual");
  } catch (_) {
    /* keep the last known distributed status */
  }
}

function renderScenarioTabs() {
  const tabs = $("scenarioTabs");
  tabs.innerHTML = "";
  state.scenarios.forEach((scenario) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "scenario-tab";
    button.dataset.scenario = scenario.id;
    button.textContent = scenario.name;
    button.addEventListener("click", () => applyScenario(scenario.id));
    tabs.appendChild(button);
  });
}

function applyScenario(id, updateUrl = true) {
  const scenario = scenarioById(id) || state.scenarios[0];
  if (!scenario) return;
  const changed = !state.scenario || state.scenario.id !== scenario.id;
  state.scenario = scenario;
  document.querySelectorAll("#scenarioTabs .scenario-tab").forEach((button) => {
    button.classList.toggle("active", button.dataset.scenario === scenario.id);
  });
  $("roleLabelA").textContent = scenario.party_a;
  $("roleLabelB").textContent = scenario.party_b;
  $("roleLabelC").textContent = scenario.party_c;
  $("sourceLabelA").textContent = scenario.data_a;
  $("sourceLabelB").textContent = scenario.data_b;
  $("sourceLabelC").textContent = scenario.data_c;
  $("thresholdLabel").textContent = scenario.threshold_label;
  $("scenarioRealNote").textContent = `${scenario.tagline} ${scenario.real_note}`;
  $("sampleLinkA").href = `/static/samples/${scenario.id}_A.txt`;
  $("sampleLinkB").href = `/static/samples/${scenario.id}_B.txt`;
  $("sampleLinkC").href = `/static/samples/${scenario.id}_C.txt`;
  $("sampleLinkA").textContent = `下载 ${scenario.party_a} 样例`;
  $("sampleLinkB").textContent = `下载 ${scenario.party_b} 样例`;
  $("sampleLinkC").textContent = `下载 ${scenario.party_c} 样例`;
  document.title = `PSI Lab · ${scenario.name} · 真实数据三方求交`;
  if (changed) {
    state.sampleToken += 1;
    state.sampleBusy = false;
    state.files = { a: null, b: null, c: null };
    ["a", "b", "c"].forEach((role) => {
      const input = $("file" + role.toUpperCase());
      if (input) input.value = "";
      renderRole(role);
    });
    $("resultPanel").classList.add("hidden");
    $("setupPanel").classList.remove("hidden");
    if (isManual()) {
      state.manual.info = {};
      state.manual.sizes = {};
      state.manual.error = "";
      [0, 1, 2].forEach((role) => {
        const input = $(stagedInputId(role));
        if (input && state.manual.autoIds[role] && input.value.trim() === state.manual.autoIds[role]) {
          input.value = "";
        }
        state.manual.autoIds[role] = null;
        state.manual.autoFailed[role] = null;
        if (input) input.classList.remove("invalid");
      });
    }
  }
  if (updateUrl) {
    const url = new URL(window.location.href);
    url.searchParams.set("scenario", scenario.id);
    window.history.replaceState(null, "", url);
  }
  renderPrivacyBoundary();
  renderMeta();
  renderManualLinks();
}

function syncSampleButtons() {
  const canRun = Boolean(state.distributed.ready) || Boolean(state.backend.exists);
  ["samplePassBtn", "sampleRejectBtn"].forEach((id) => {
    const button = $(id);
    if (button) button.disabled = state.sampleBusy || state.busy || !canRun;
  });
}

function parseItems(text) {
  const items = [];
  const seen = new Set();
  for (const raw of String(text).split(/\r?\n/)) {
    const value = raw.trim();
    if (!value || seen.has(value)) continue;
    seen.add(value);
    items.push(value);
    if (items.length > maxItems()) {
      throw new Error(`单方去重后超过 ${fmt(maxItems())} 条，请先抽样`);
    }
  }
  return items;
}

async function hashItems(items) {
  const hashes = new Array(items.length);
  const map = new Map();
  const started = performance.now();
  for (let index = 0; index < items.length; index += 1) {
    const value = items[index];
    const hash = window.sha256Hex(value).slice(0, 32);
    hashes[index] = hash;
    if (!map.has(hash)) map.set(hash, value);
    if (index % 4000 === 3999) await new Promise((resolve) => setTimeout(resolve, 0));
  }
  return { hashes, map, ms: performance.now() - started };
}


async function loadText(role, name, text) {
  const label = role.toUpperCase();
  $("count" + label).textContent = "读取中…";
  try {
    const items = parseItems(text);
    if (!items.length) throw new Error("文件里没有有效行");
    const hashed = await hashItems(items);
    state.files[role] = { name, items, ...hashed };
    renderRole(role);
    renderMeta();
  } catch (error) {
    state.files[role] = null;
    $("count" + label).textContent = "读取失败";
    $("preview" + label).textContent = error.message;
    renderMeta();
    throw error;
  }
}

async function loadFile(role, file) {
  if (!file) return;
  const label = role.toUpperCase();
  if (file.size > MAX_FILE_BYTES) {
    state.files[role] = null;
    $("count" + label).textContent = "读取失败";
    $("preview" + label).textContent = "文件超过 48MB，请先抽样";
    renderMeta();
    toast(`${label} 方：文件超过 48MB，请先抽样`);
    return;
  }
  try {
    await loadText(role, file.name, await file.text());
  } catch (error) {
    toast(`${label} 方：${error.message}`);
  }
}

async function loadSamplesAndRun(threshold) {
  if (state.sampleBusy || state.busy) return;
  if (isManual()) {
    // 一键样例会把 A/B/C 三份明文载入同一个浏览器，本质上只能做联调。
    // 这里自动切到可执行样例的模式，并在提示里说明隐私边界降低。
    if (state.backend.exists) {
      setRunMode("single");
      toast("一键样例会把三份样例载入同一浏览器，已切到“单机真实（旧模式）”；正式隐私演示请用“各方自传”。");
    } else if (state.distributed.ready) {
      setRunMode("distributed-direct");
      toast("一键样例会把三份样例载入同一浏览器，已切到“单人直传（联调）”；正式隐私演示请用“各方自传”。");
    } else {
      toast("真实后端未就绪：请检查 PSI_REMOTE 或 MYPSI_BIN");
      return;
    }
  }
  if (isDistributed() ? !state.distributed.ready : !state.backend.exists) {
    toast("真实后端未就绪：请检查 PSI_REMOTE 或 MYPSI_BIN");
    return;
  }
  const scenario = state.scenario;
  if (!scenario) {
    toast("场景尚未加载完成");
    return;
  }
  const token = ++state.sampleToken;
  state.sampleBusy = true;
  syncSampleButtons();
  try {
    const roles = ["A", "B", "C"];
    const responses = await Promise.all(roles.map((role) => (
      fetch(`/static/samples/${scenario.id}_${role}.txt`, { cache: "no-store" })
    )));
    const texts = await Promise.all(responses.map(async (response) => {
      if (!response.ok) throw new Error(`样例下载失败：HTTP ${response.status}`);
      return response.text();
    }));
    if (token !== state.sampleToken || state.scenario !== scenario) return;
    state.files = { a: null, b: null, c: null };
    await Promise.all(roles.map((role, index) => (
      loadText(role.toLowerCase(), `${scenario.id}_${role}.txt`, texts[index])
    )));
    if (token !== state.sampleToken || state.scenario !== scenario) return;
    $("threshold").value = String(threshold);
    renderMeta();
    toast(`样例已载入，正在运行（k=${threshold}）`);
    await run();
  } catch (error) {
    if (token === state.sampleToken) toast(`一键样例失败：${error.message}`);
  } finally {
    if (token === state.sampleToken) {
      state.sampleBusy = false;
      syncSampleButtons();
    }
  }
}

function renderRole(role) {
  const label = role.toUpperCase();
  const entry = state.files[role];
  if (!entry) {
    $("count" + label).textContent = "未选择";
    const format = state.scenario ? state.scenario.element_format : "元素";
    $("preview" + label).textContent = `每行一个${format}；CSV 请先抽成一列`;
    return;
  }
  $("count" + label).textContent = `${fmt(entry.items.length)} 条`;
  const preview = entry.items.slice(0, 4).join("\n");
  $("preview" + label).textContent = `${preview}${entry.items.length > 4 ? "\n…" : ""}\n\n本地哈希 ${entry.ms.toFixed(2)}s · ${entry.name}`;
}

const CAPACITY_HINT = {
  8: "≈3s",
  9: "≈3.5s",
  10: "≈4s",
  11: "≈14s",
  12: "≈55s",
  13: "≈3.5min",
};

function capacity() {
  const sizes = activeSizes();
  const largest = Math.max(0, ...sizes);
  if (!largest) return { largest, requiredLog: 0, nLog: 0, n: 0, manual: false, invalid: false };
  const requiredLog = Math.max(8, Math.ceil(Math.log2(largest)));
  const manual = Number.isInteger(state.capacityLog);
  const requested = manual ? state.capacityLog : requiredLog;
  const invalid = manual && requested < requiredLog;
  const nLog = invalid ? requiredLog : requested;
  return { largest, requiredLog, nLog, n: 2 ** nLog, manual, invalid };
}

function fillCapacityOptions() {
  const select = $("capacityLog");
  if (!select) return;
  const options = ['<option value="auto">自动（按最大集合）</option>'];
  const maxNLog = Math.min(20, Number(state.limits.capacity_n_log || 20));
  for (let nLog = 8; nLog <= maxNLog; nLog += 1) {
    const hint = CAPACITY_HINT[nLog] ? `　${CAPACITY_HINT[nLog]}` : "　很慢，不建议现场";
    options.push(`<option value="${nLog}">2^${nLog} = ${fmt(2 ** nLog)}${hint}</option>`);
  }
  select.innerHTML = options.join("");
  select.value = Number.isInteger(state.capacityLog) ? String(state.capacityLog) : "auto";
}

function thresholdStatus() {
  const ready = dataReady();
  const sizes = activeSizes();
  const max = ready ? Math.min(...sizes) : 0;
  const raw = $("threshold").value.trim();
  let message = "";
  let value = null;
  if (!ready) {
    message = "载入 A、B、C 三份文件后可设置门限";
  } else if (!raw) {
    message = "请输入正整数门限 k";
  } else if (!/^\d+$/.test(raw)) {
    message = "门限必须是正整数";
  } else {
    value = Number(raw);
    if (!Number.isSafeInteger(value) || value < 1) message = "门限至少为 1";
    else if (value > max) message = `门限不能超过三方最小集合 ${fmt(max)} 条`;
  }
  return { ready, max, value, message, valid: ready && !message };
}

function updateThresholdFeedback() {
  const status = thresholdStatus();
  const input = $("threshold");
  const error = $("thresholdError");
  input.max = status.max ? String(status.max) : "";
  input.classList.toggle("invalid", status.ready && Boolean(status.message));
  input.setAttribute("aria-invalid", String(status.ready && Boolean(status.message)));
  error.textContent = status.ready ? status.message : "";
  error.classList.toggle("hidden", !status.ready || !status.message);
  return status;
}

function renderMeta() {
  const ready = dataReady();
  const sizes = activeSizes();
  const cap = capacity();
  const capSelect = $("capacityLog");
  const capError = $("capacityError");
  if (capSelect) capSelect.classList.toggle("invalid", cap.invalid);
  if (capError) {
    capError.textContent = cap.invalid
      ? `不能小于自动容量 2^${cap.requiredLog} = ${fmt(2 ** cap.requiredLog)}`
      : "";
    capError.classList.toggle("hidden", !cap.invalid);
  }
  const threshold = $("threshold");
  const thresholdLabel = state.scenario ? state.scenario.threshold_label : "交集门限 k";
  $("thresholdLabel").textContent = thresholdLabel;
  if (ready && cap.n > 0) {
    $("realMeta").innerHTML =
      `${isManual() ? "节点已暂存" : "去重后"}：A <b>${fmt(sizes[0])}</b> / B <b>${fmt(sizes[1])}</b> / C <b>${fmt(sizes[2])}</b> 条；` +
      `协议容量 <b>2^${cap.nLog} = ${fmt(cap.n)}</b>（${cap.manual ? (cap.invalid ? "手动指定不足" : "手动指定") : "按最大集合自动取"}）。` +
      (state.scenario ? `<br>${scenarioRoleText(state.scenario)}；${state.scenario.real_note}` : "") +
      (isManual() ? "<br>控制台只保存 staged_id，不接收任何一方的明文或哈希。" : "");
    const maxThreshold = Math.min(...sizes);
    $("thresholdHint").textContent = `${thresholdLabel}：可填 1..${fmt(maxThreshold)}（三方最小集合）；超过会显示红色提示，无法开始。`;
  } else {
    $("realMeta").textContent = isManual()
      ? "填写三个 staged_id 并核对成功后，这里显示各节点暂存条数与协议容量。"
      : (state.scenario
        ? `选择三份文件后，这里显示去重条数与协议容量。${scenarioExampleText(state.scenario)}`
        : "选择三份文件后，这里显示去重条数与协议容量。");
    $("thresholdHint").textContent = `${thresholdLabel}：交集 ≥ k 才输出；未达到输出 ⊥。`;
  }
  const status = updateThresholdFeedback();
  const canRun = isDistributed() ? Boolean(state.distributed.ready) : Boolean(state.backend.exists);
  const maxNLog = Math.min(20, Number(state.limits.capacity_n_log || 20));
  $("runBtn").disabled = !status.valid || !canRun || cap.nLog > maxNLog || cap.invalid;
  updateRunButton();
}

function stopTimers() {
  if (state.timer) clearInterval(state.timer);
  if (state.poller) clearInterval(state.poller);
  state.timer = null;
  state.poller = null;
}

function protocolPortText() {
  const ports = state.backend.ports || {};
  return ports.p0 && ports.p1 ? `${ports.p0}/${ports.p1}` : "1212/1213";
}

function stageText(progress) {
  const stage = Number(progress.stage || 0);
  if (progress.decision === "accept") return "已得到结果（达到门限）";
  if (progress.decision === "reject") return "已得到结果（未达到门限，输出 ⊥）";
  if (stage >= 4) return "交集阶段完成，整理输出…";
  if (stage === 3) return "份额收发完成，进入门限比较…";
  if (stage === 2) return "离线阶段完成（编码 + OPRF），进入份额收发…";
  if (progress.message) return progress.message;
  return `启动两个发送方（端口 ${protocolPortText()}）…`;
}

async function pollProgress(token, startedAt) {
  try {
    const response = await fetch("/api/progress", { cache: "no-store" });
    const data = await response.json();
    if (token !== state.token) return;
    if (!state.staging) $("progressStage").textContent = stageText(data);
    if (Array.isArray(data.nodes) && data.nodes.length) {
      renderTopology(data.nodes, data.transport, data.privacy);
    }
    const percent = Number(data.percent || 5);
    $("progressBar").style.width = `${Math.max(5, percent)}%`;
    const parts = [`已运行 ${((performance.now() - startedAt) / 1000).toFixed(1)}s`];
    if (data.offline_s != null) parts.push(`离线 ${Number(data.offline_s).toFixed(2)}s`);
    if (data.share_s != null) parts.push(`份额 ${Number(data.share_s).toFixed(2)}s`);
    if (data.intersection_s != null) parts.push(`交集 ${Number(data.intersection_s).toFixed(2)}s`);
    if (data.intersection_size != null) parts.push(`交集规模 ${fmt(data.intersection_size)}`);
    $("progressStats").textContent = parts.join(" · ");
  } catch (_) {
    /* keep the last known progress */
  }
}

async function stageAllRoles() {
  const staged = {};
  const entries = await Promise.all([0, 1, 2].map(async (role) => {
    try {
      return [role, await stageRole(role)];
    } catch (error) {
      throw new Error(`P${role} 暂存失败：${error.message}`);
    }
  }));
  entries.forEach(([role, item]) => { staged[String(role)] = item; });
  return staged;
}

async function run() {
  if (state.busy) return;
  const manual = isManual();
  const ready = manual ? dataReady() : ["a", "b", "c"].every((role) => state.files[role]);
  if (!ready) {
    if (manual) {
      toast("先填写 P0/P1/P2 三个节点的 staged_id，并等待核对通过");
      refreshManual();
    } else {
      toast("先选择 A、B、C 三份文件");
    }
    return;
  }
  const distributed = isDistributed();
  if (distributed && !state.distributed.ready) {
    toast("分布式节点未全部就绪：请检查 demo/distributed-nodes.json 与各节点代理");
    return;
  }
  if (!distributed && !state.backend.exists) {
    toast("真实后端未就绪：请检查 PSI_REMOTE 或 MYPSI_BIN");
    return;
  }
  const cap = capacity();
  if (cap.invalid) {
    toast(`协议容量不能小于自动容量 2^${cap.requiredLog}`);
    return;
  }
  if (cap.nLog > maxNLog()) {
    toast(`超过 2^${maxNLog()}，请先抽样到 ${fmt(2 ** maxNLog())} 条以内`);
    return;
  }
  const thresholdCheck = thresholdStatus();
  if (!thresholdCheck.valid) {
    updateThresholdFeedback();
    toast(thresholdCheck.message);
    return;
  }
  const threshold = thresholdCheck.value;
  const transport = distributedTransport();

  state.busy = true;
  state.result = null;
  state.topology = [];
  state.staging = distributed && transport === "direct" && !manual;
  state.token += 1;
  const token = state.token;
  $("runBtn").disabled = true;
  $("errorPanel").classList.add("hidden");
  $("resultPanel").classList.add("hidden");
  $("progressPanel").classList.remove("hidden");
  $("setupPanel").classList.add("hidden");
  const topologyPanel = $("topologyPanel");
  if (topologyPanel) topologyPanel.classList.add("hidden");
  $("progressTimer").textContent = "0.00s";
  $("progressBar").style.width = "5%";
  $("progressStage").textContent = distributed
    ? (manual
      ? "三方已各自把集合暂存到本节点，正在启动 P1/P2 协议进程…"
      : (transport === "direct"
        ? "正在把 A/B/C 三份集合按角色直传到对应节点（控制台不接收哈希）…"
        : "正在把三方哈希交给控制面，由控制面转发到各节点…"))
    : `启动两个发送方（端口 ${protocolPortText()}）…`;
  $("progressStats").textContent = "等待后端日志…";

  const startedAt = performance.now();
  state.timer = setInterval(() => {
    if (token === state.token) {
      $("progressTimer").textContent = `${((performance.now() - startedAt) / 1000).toFixed(2)}s`;
    }
  }, 100);
  state.poller = setInterval(() => pollProgress(token, startedAt), 700);

  try {
    let data;
    if (distributed) {
      const payload = {
        mode: "distributed",
        transport,
        scenario: state.scenario ? state.scenario.id : "med",
        threshold,
        capacity_n_log: cap.nLog,
      };
      if (manual) {
        const ids = manualIds();
        payload.staged = {
          0: { id: ids[0], count: state.manual.sizes[0] },
          1: { id: ids[1], count: state.manual.sizes[1] },
          2: { id: ids[2], count: state.manual.sizes[2] },
        };
        payload.transport = "direct";
        state.staging = false;
        $("progressStage").textContent = "三个节点已核对 staged_id，正在启动 P1/P2 协议进程…";
        $("progressStats").textContent = "控制台不持有三方哈希，只等待节点状态…";
      } else if (transport === "direct") {
        payload.staged = await stageAllRoles();
        if (token !== state.token) return;
        state.staging = false;
        $("progressStage").textContent = "节点已收到各自集合，正在启动 P1/P2 协议进程…";
        $("progressStats").textContent = "等待各节点回报状态…";
      } else {
        payload.data_mode = "files";
        payload.set_a = state.files.a.hashes.join("\n");
        payload.set_b = state.files.b.hashes.join("\n");
        payload.set_c = state.files.c.hashes.join("\n");
      }
      const response = await fetch("/api/distributed/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      data = await response.json();
      if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
    } else {
      const payload = {
        mode: "file",
        data_mode: "files",
        scenario: state.scenario ? state.scenario.id : "med",
        threshold,
        capacity_n_log: cap.nLog,
        set_a: state.files.a.hashes.join("\n"),
        set_b: state.files.b.hashes.join("\n"),
        set_c: state.files.c.hashes.join("\n"),
      };
      const response = await fetch("/api/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      data = await response.json();
      if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
    }
    if (token !== state.token) return;
    stopTimers();
    state.busy = false;
    state.staging = false;
    $("runBtn").disabled = false;
    $("progressBar").style.width = "100%";
    $("progressStage").textContent = "完成";
    state.resultManual = manual;
    state.result = data;
    renderResult(data);
  } catch (error) {
    if (token !== state.token) return;
    stopTimers();
    state.staging = false;
    fail(error.message || String(error), error.stack || "");
  }
}

function metric(label, value) {
  return `<div class="metric"><span>${label}</span><strong>${value}</strong></div>`;
}

function mappedIntersection(result) {
  // Distributed runs never bring intersection elements back to the console.
  if (result.mode === "distributed" || state.resultManual) return [];
  if (state.scenario && state.scenario.result_granularity === "count_only") return [];
  const map = state.files.a ? state.files.a.map : new Map();
  const fallbackB = state.files.b ? state.files.b.map : new Map();
  const fallbackC = state.files.c ? state.files.c.map : new Map();
  return (result.intersection_hashes || []).map((hash) => map.get(hash) || fallbackB.get(hash) || fallbackC.get(hash) || hash);
}

function renderResult(result) {
  const accept = result.decision === "accept";
  const scenario = scenarioById(result.scenario) || state.scenario || {};
  const thresholdLabel = scenario.threshold_label || "交集门限 k";
  const countOnly = scenario.result_granularity === "count_only";
  const distributed = result.mode === "distributed";
  const manualResult = Boolean(state.resultManual);
  const transportLabel = distributed
    ? (manualResult ? "分布式 · 各方自传" : (result.transport === "relay" ? "分布式 · 转发" : "分布式 · 直传"))
    : "单机真实";
  const card = $("decisionCard");
  card.classList.toggle("accept", accept);
  card.classList.toggle("reject", !accept);
  $("decisionBadge").textContent = accept ? "达到门限" : "未达到门限";
  $("resultBig").textContent = accept ? fmt(result.intersection_size) : "⊥";
  $("resultSub").textContent = accept
    ? `${countOnly ? "共同元素" : "交集"} ${fmt(result.intersection_size)} 条 ≥ ${thresholdLabel} ${fmt(result.threshold)}`
    : (result.reference_intersection == null
      ? `没有达到 ${thresholdLabel} ${fmt(result.threshold)}，协议输出 ⊥（未返回任何交集元素）`
      : `参考交集 ${fmt(result.reference_intersection)} 条 < ${thresholdLabel} ${fmt(result.threshold)}，协议输出 ⊥`);

  const m = result.metrics || {};
  $("metricGrid").innerHTML = [
    metric("场景 / 角色", `${scenario.name || result.scenario || "—"}<br>${scenarioRoleText(scenario)}`),
    metric("运行模式", `${transportLabel}<br>${distributed ? "P0/P1/P2 分节点运行" : "单进程编排"}`),
    metric("端到端墙钟", `${Number(result.wall_s || 0).toFixed(2)}s`),
    metric("协议总时间", `${Number(m.total_s || 0).toFixed(2)}s`),
    metric("离线 / 份额 / 交集", `${Number(m.offline_s || 0).toFixed(2)} / ${Number(m.share_s || 0).toFixed(2)} / ${Number(m.intersection_s || 0).toFixed(2)}s`),
    metric("通信量", `${Number(m.comm_mb || 0).toFixed(1)} MB`),
    metric("三方规模 A / B / C", `${fmt(result.size_a || 0)} / ${fmt(result.size_b || 0)} / ${fmt(result.size_c || 0)}`),
    metric("协议容量 / 门限", `2^${result.n_log} = ${fmt(result.n)} / k=${fmt(result.threshold)}`),
    metric("参考交集（仅讲解）", result.reference_intersection == null ? "—" : `${fmt(result.reference_intersection)} 条`),
    metric("交集去向", distributed
      ? `仅 P0 节点本地<br>摘要 ${escapeHtml((result.intersection_digest || "—").slice(0, 16))}${result.intersection_digest ? "…" : ""}`
      : "本机演示"),
  ].join("");

  const items = mappedIntersection(result);
  const preview = items.slice(0, 8).map((item, index) => `${String(index + 1).padStart(2, "0")}. ${item}`).join("\n");
  $("resultPreview").textContent = accept
    ? (countOnly
      ? `本次场景只输出共同元素条数与门限结论，不展示、也不返回元素明细。\n` +
        `共同元素条数：${fmt(result.intersection_size)}；门限：${thresholdLabel} = ${fmt(result.threshold)}。`
      : (distributed
      ? `交集 ${fmt(result.intersection_size)} 条由 P0 节点本地持有；控制台只收到条数和摘要，未接收交集元素。\n` +
        `交集摘要：${result.intersection_digest || "—"}\n` +
        `查看明细：在 P0 节点打开 /node，输入 run_id ${result.run_id}`
      : (preview + (items.length > 8 ? `\n… 另有 ${fmt(items.length - 8)} 条` : ""))))
    : (distributed
      ? "未达到门限：三方节点均未输出交集元素；本次为分布式运行，控制台不保留可展示的交集明细。"
      : "未达到门限：协议没有输出交集元素（上方“交集条数”仅用于讲解）。");

  $("actionNote").textContent = accept ? (scenario.action_accept || "") : (scenario.action_reject || "");
  $("demoNote").textContent =
    `${scenario.name || result.scenario || "本次场景"}：${scenarioRoleText(scenario)}；` +
    `A ${fmt(result.size_a)} / B ${fmt(result.size_b)} / C ${fmt(result.size_c)} 条，` +
    `容量 2^${result.n_log}；` +
    (distributed
      ? (manualResult
        ? "三方各自在自己的浏览器里完成哈希并直传到本节点，控制台只持有 staged_id，不接收任何一方的明文或哈希，由三方 Qin-3 协议真实计算。"
        : result.transport === "relay"
        ? "控制面接收 128-bit 哈希后转发给各节点，由三方 Qin-3 协议真实计算。"
        : "浏览器按角色把 128-bit 哈希直传到对应节点，控制台不接收哈希，由三方 Qin-3 协议真实计算。")
      : "交集由三方 Qin-3 协议真实计算，浏览器只上传 128-bit 哈希。") +
    ` 本次 ${thresholdLabel}=${fmt(result.threshold)}。` +
    (scenario.real_note ? ` ${scenario.real_note}` : "") +
    (accept
      ? (result.reference_matches_protocol ? " 协议输出与服务端参考值一致。" : "")
      : (distributed
        ? " 未达门限时协议不返回元素；分布式直传模式下控制台不持有三方哈希，因此不提供参考交集。"
        : " 未达门限时协议只输出 ⊥，不返回交集元素，也不返回精确交集大小。"));
  if (distributed && Array.isArray(result.topology) && result.topology.length) {
    renderTopology(result.topology, result.transport, result.privacy, manualResult);
  } else {
    const topologyPanel = $("topologyPanel");
    if (topologyPanel) topologyPanel.classList.add("hidden");
  }
  $("resultPanel").classList.remove("hidden");
  $("progressPanel").classList.add("hidden");
  $("setupPanel").classList.add("hidden");
  $("resultPanel").scrollIntoView({ behavior: "smooth", block: "start" });
}

function conclusionText(result) {
  const m = result.metrics || {};
  const accept = result.decision === "accept";
  const scenario = scenarioById(result.scenario) || state.scenario || {};
  const thresholdLabel = scenario.threshold_label || "交集门限 k";
  const countOnly = scenario.result_granularity === "count_only";
  const distributed = result.mode === "distributed";
  const manualResult = Boolean(state.resultManual);
  const transportLabel = distributed
    ? (manualResult ? "分布式 · 各方自传节点" : (result.transport === "relay" ? "分布式 · 控制面转发" : "分布式 · 浏览器直传各节点"))
    : "单机真实（三份哈希发往同一后端）";
  const lines = [
    "【PSI 真实数据运行结论】",
    `场景：${scenario.name || result.scenario || "—"}；角色：${scenarioRoleText(scenario)}`,
    `运行模式：${transportLabel}`,
    `门限含义：${thresholdLabel}`,
    `规模：A ${fmt(result.size_a)} / B ${fmt(result.size_b)} / C ${fmt(result.size_c)} 条；协议容量 2^${result.n_log} = ${fmt(result.n)}`,
    `门限：${thresholdLabel} = ${fmt(result.threshold)}`,
    accept
      ? `结果：达到门限，${countOnly ? "共同元素" : "交集"} ${fmt(result.intersection_size)} 条；${scenario.action_accept || ""}`
      : `结果：未达到门限（⊥）${result.reference_intersection == null ? "，协议未输出任何交集元素" : `，参考交集 ${fmt(result.reference_intersection)} 条（协议未输出）`}；${scenario.action_reject || ""}`,
    `耗时：墙钟 ${Number(result.wall_s || 0).toFixed(2)}s；协议总 ${Number(m.total_s || 0).toFixed(2)}s（离线 ${Number(m.offline_s || 0).toFixed(2)}s / 份额 ${Number(m.share_s || 0).toFixed(2)}s / 交集 ${Number(m.intersection_s || 0).toFixed(2)}s）；通信 ${Number(m.comm_mb || 0).toFixed(1)} MB`,
    `run_id：${result.run_id}`,
  ];
  if (distributed) {
    lines.push(`交集去向：仅 P0 节点本地；控制台只收到条数和摘要，不接收交集元素。`);
    lines.push(`查看明细：在 P0 节点打开 /node，输入 run_id ${result.run_id}。`);
  }
  if (distributed && Array.isArray(result.topology)) {
    lines.push(`节点：${result.topology.map((node) => `P${node.role}@${node.node}(${node.advertise_host})`).join(" · ")}`);
  }
  lines.push(distributed
    ? (manualResult
      ? "说明：三方各自在本人电脑上哈希并直传本节点，控制台只持有 staged_id，不接收任何一方的明文或哈希；未达门限时协议不输出具体交集。"
      : result.transport === "relay"
      ? "说明：控制面临时接收三方 128-bit 哈希后转发；未达门限时协议不输出具体交集。"
      : "说明：浏览器按角色分别把 128-bit 哈希直传到对应节点，控制台不接收哈希；未达门限时协议不输出具体交集。")
    : "说明：明文在浏览器本地哈希，服务端只收到 128-bit 哈希；未达门限时协议不输出具体交集。");
  return lines.join("\n");
}

async function copyConclusion() {
  if (!state.result) return;
  const text = conclusionText(state.result);
  try {
    await navigator.clipboard.writeText(text);
    toast("结论已复制");
  } catch (_) {
    const area = document.createElement("textarea");
    area.value = text;
    document.body.appendChild(area);
    area.select();
    document.execCommand("copy");
    area.remove();
    toast("结论已复制");
  }
}

function exportResult() {
  if (!state.result) return;
  const result = state.result;
  const payload = {
    app: "PSI Lab Demo · Real Data",
    exported_at: new Date().toISOString(),
    ui_mode: state.resultManual ? "distributed-manual" : (result.mode === "distributed" ? `distributed-${result.transport}` : "single"),
    conclusion: conclusionText(result),
    intersection: mappedIntersection(result),
    result,
  };
  const blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = `psi-real-${result.run_id}.json`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1500);
  toast("已导出 JSON");
}

async function cancel() {
  state.token += 1;
  stopTimers();
  state.busy = false;
  state.staging = false;
  $("runBtn").disabled = false;
  $("setupPanel").classList.remove("hidden");
  $("progressPanel").classList.add("hidden");
  try {
    const response = await fetch("/api/cancel", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
    const data = await response.json();
    toast(data.cancelled ? "已终止后端进程" : "任务已结束");
  } catch (error) {
    toast(`取消失败：${error.message}`);
  }
}

async function boot() {
  setRunMode(state.runMode, false);
  fillCapacityOptions();
  document.querySelectorAll('input[name="runMode"]').forEach((input) => {
    input.addEventListener("change", (event) => {
      if (event.target.checked) setRunMode(event.target.value);
    });
  });
  let manualTimer = null;
  [0, 1, 2].forEach((role) => {
    const input = $(stagedInputId(role));
    if (!input) return;
    input.addEventListener("input", () => {
      clearTimeout(manualTimer);
      manualTimer = setTimeout(() => refreshManual(true), 500);
    });
    input.addEventListener("change", () => {
      clearTimeout(manualTimer);
      refreshManual(true);
    });
    input.addEventListener("paste", () => {
      clearTimeout(manualTimer);
      manualTimer = setTimeout(() => refreshManual(true), 50);
    });
  });
  ["a", "b", "c"].forEach((role) => {
    $("file" + role.toUpperCase()).addEventListener("change", (event) => {
      loadFile(role, event.target.files && event.target.files[0]);
    });
  });

  $("threshold").addEventListener("input", renderMeta);
  $("capacityLog").addEventListener("change", (event) => {
    state.capacityLog = event.target.value === "auto" ? "auto" : Number(event.target.value);
    renderMeta();
  });
  $("samplePassBtn").addEventListener("click", () => loadSamplesAndRun(200));
  $("sampleRejectBtn").addEventListener("click", () => loadSamplesAndRun(400));
  $("runBtn").addEventListener("click", run);
  $("cancelBtn").addEventListener("click", cancel);
  const probeBtn = $("probeBtn");
  if (probeBtn) probeBtn.addEventListener("click", probeNetwork);
  $("copyBtn").addEventListener("click", copyConclusion);
  $("exportBtn").addEventListener("click", exportResult);
  $("rerunBtn").addEventListener("click", () => {
    $("resultPanel").classList.add("hidden");
    const topologyPanel = $("topologyPanel");
    if (topologyPanel) topologyPanel.classList.add("hidden");
    state.topology = [];
    $("setupPanel").classList.remove("hidden");
    $("setupPanel").scrollIntoView({ behavior: "smooth", block: "start" });
  });
  $("resetBtn").addEventListener("click", () => {
    state.files = { a: null, b: null, c: null };
    ["a", "b", "c"].forEach((role) => {
      $("file" + role.toUpperCase()).value = "";
      renderRole(role);
    });
    $("resultPanel").classList.add("hidden");
    $("errorPanel").classList.add("hidden");
    const topologyPanel = $("topologyPanel");
    if (topologyPanel) topologyPanel.classList.add("hidden");
    state.topology = [];
    $("setupPanel").classList.remove("hidden");
    renderMeta();
    $("setupPanel").scrollIntoView({ behavior: "smooth", block: "start" });
  });
  $("errorBackBtn").addEventListener("click", () => {
    $("errorPanel").classList.add("hidden");
    $("setupPanel").classList.remove("hidden");
    $("setupPanel").scrollIntoView({ behavior: "smooth", block: "start" });
  });
  $("errorToggleBtn").addEventListener("click", () => {
    $("errorDetail").classList.toggle("hidden");
    $("errorToggleBtn").textContent = $("errorDetail").classList.contains("hidden") ? "显示原始错误" : "收起原始错误";
  });
  const pool = $("backendPool");
  if (pool) {
    pool.addEventListener("click", (event) => {
      if (event.target.closest("[data-backend-refresh]")) refreshBackends();
    });
  }

  try {
    const response = await fetch("/api/config", { cache: "no-store" });
    const config = await response.json();
    state.backend = config.backend || state.backend;
    state.remote = config.remote || state.remote;
    state.distributed = config.distributed || state.distributed;
    state.limits = config.limits || state.limits;
    state.scenarios = config.scenarios || [];
    fillCapacityOptions();
    renderScenarioTabs();
    const requested = new URLSearchParams(window.location.search).get("scenario") || "med";
    applyScenario(requested, false);
    updateModePill();
    renderBackendBanner();
    renderBackendPool();
    renderDistributed();
    renderMeta();
    refreshDistributed();
  } catch (error) {
    toast(`读取配置失败：${error.message}`);
  }
  startLiveStagePolling();
  syncSampleButtons();
}

boot();

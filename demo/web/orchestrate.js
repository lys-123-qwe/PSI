const $ = (id) => document.getElementById(id);
const fmt = (n) => (n === null || n === undefined || n === "") ? "—" : Number(n).toLocaleString("zh-CN");
const state = {
  info: null,
  aliceStage: null,
  bobStage: null,
  pipeline: { alice: false, bob: false, psi: false, result: false },
  busy: false,
  result: null,
};

function escapeHtml(value) {
  return String(value == null ? "" : value)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#039;");
}

function toast(message) {
  const el = $("toast");
  el.textContent = message;
  el.classList.add("show");
  clearTimeout(toast._timer);
  toast._timer = setTimeout(() => el.classList.remove("show"), 3400);
}

function nodeBase(which) {
  const value = $(which + "Url").value.trim().replace(/\/+$/, "");
  if (!value) throw new Error(which + " 节点地址为空");
  return value;
}

function tokenHeaders() {
  const token = $("nodeToken").value.trim();
  return token ? { "X-PSI-Node-Token": token } : {};
}

async function fetchJson(url, options = {}) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), options.timeoutMs || 900000);
  const headers = { Accept: "application/json", ...(options.headers || {}) };
  let body;
  if (options.body !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(options.body);
  }
  try {
    const response = await fetch(url, {
      method: options.method || (body ? "POST" : "GET"),
      headers,
      body,
      signal: controller.signal,
      cache: "no-store",
    });
    const text = await response.text();
    let data = {};
    try { data = text ? JSON.parse(text) : {}; } catch (_) { data = { error: text.slice(0, 400) }; }
    if (!response.ok) throw new Error(data.error || ("HTTP " + response.status));
    return data;
  } catch (error) {
    if (error.name === "AbortError") throw new Error("请求超时");
    throw error;
  } finally {
    clearTimeout(timer);
  }
}

function pipelineComplete() {
  return state.pipeline.alice && state.pipeline.bob && state.pipeline.psi && state.pipeline.result;
}

function updateRunState() {
  const ready = pipelineComplete() && state.aliceStage && state.bobStage && !state.busy;
  $("runBtn").disabled = !ready;
  const parts = [];
  if (!pipelineComplete()) parts.push("编排未完成");
  if (!state.aliceStage) parts.push("Alice 未暂存");
  if (!state.bobStage) parts.push("Bob 未暂存");
  if (state.busy) parts.push("运行中");
  $("pipelineStatus").textContent = pipelineComplete() ? "编排完成 · 4/4" : "编排未完成 · " + [state.pipeline.alice, state.pipeline.bob, state.pipeline.psi, state.pipeline.result].filter(Boolean).length + "/4";
  $("runStatus").textContent = ready ? "已就绪，可以开始双节点求交" : (parts.join(" · ") || "等待运行");
  $("exportBtn").disabled = !state.result;
}

function slotLabel(type) {
  return {
    alice: ["Alice 数据", "data-source · role=alice"],
    bob: ["Bob 数据", "data-source · role=bob"],
    psi: ["两方 PSI 组件", "blazingfast-psi-2p@1.0.0"],
    result: ["结果", "intersection cardinality"],
  }[type] || [type, ""];
}

function fillSlot(slot, type) {
  const accept = slot.dataset.accept;
  if (accept !== type) {
    toast("这个槽位需要 " + slotLabel(accept)[0]);
    return;
  }
  const [label, note] = slotLabel(type);
  slot.classList.add("done");
  slot.dataset.filled = "1";
  slot.innerHTML =
    `<span>slot ${Array.from(slot.parentNode.children).indexOf(slot) + 1}</span>` +
    `<b>${escapeHtml(label)}</b><small>${escapeHtml(note)}</small>` +
    `<button class="ghost ghost-small" type="button">移除</button>`;
  slot.querySelector("button").addEventListener("click", () => clearSlot(slot));
  state.pipeline[type] = true;
  updateRunState();
}

function clearSlot(slot) {
  const type = slot.dataset.accept;
  state.pipeline[type] = false;
  slot.classList.remove("done", "over");
  slot.dataset.filled = "";
  const [label, note] = slotLabel(type);
  slot.innerHTML = `<span>slot ${Array.from(slot.parentNode.children).indexOf(slot) + 1}</span><b>${escapeHtml(label)}</b><small>拖入 ${escapeHtml(note.split(" · ")[0])}</small>`;
  updateRunState();
}

function bindPipeline() {
  document.querySelectorAll(".palette-card").forEach((card) => {
    card.addEventListener("dragstart", (event) => {
      event.dataTransfer.setData("text/plain", card.dataset.type);
      event.dataTransfer.effectAllowed = "copy";
    });
  });
  document.querySelectorAll(".pipe-slot").forEach((slot) => {
    slot.addEventListener("dragover", (event) => {
      event.preventDefault();
      slot.classList.add("over");
    });
    slot.addEventListener("dragleave", () => slot.classList.remove("over"));
    slot.addEventListener("drop", (event) => {
      event.preventDefault();
      slot.classList.remove("over");
      fillSlot(slot, event.dataTransfer.getData("text/plain"));
    });
  });
  $("autoPipeline").addEventListener("click", () => {
    document.querySelectorAll(".pipe-slot").forEach((slot) => fillSlot(slot, slot.dataset.accept));
  });
  $("clearPipeline").addEventListener("click", () => {
    document.querySelectorAll(".pipe-slot").forEach(clearSlot);
  });
}

async function readRoleText(role) {
  const file = $(role + "File").files[0];
  if (file) return await file.text();
  return $(role + "Text").value;
}

async function stageRole(role) {
  const label = role === "alice" ? "Alice" : "Bob";
  const status = $(role + "StageStatus");
  const button = $(role + "StageBtn");
  try {
    throw new Error("旧版直传已停用：新版上传要求浏览器端信封加密（AES-256-GCM + RSA-OAEP），请到 /psi2p 的 Alice / Bob 上传页提交。");
    const text = await readRoleText(role);
    if (!text.trim()) throw new Error(label + " 还没有数据");
    status.className = "stage-status";
    status.textContent = "正在上传到 " + nodeBase(role) + " …";
    button.disabled = true;
    const response = await fetchJson(nodeBase(role) + "/api/psi2p/node/stage", {
      method: "POST",
      headers: tokenHeaders(),
      body: {
        role,
        text,
        mode: $(role + "Mode").value,
        label: $(role + "File").files[0] ? $(role + "File").files[0].name : "pasted",
      },
      timeoutMs: 180000,
    });
    state[role + "Stage"] = response;
    status.className = "stage-status ok";
    status.innerHTML = `已暂存 <b>${fmt(response.count)}</b> 条 · stage_id <code>${escapeHtml(response.stage_id)}</code> · 仅 ${escapeHtml(label)} 节点持有`;
    toast(label + " 数据已上传到本节点");
  } catch (error) {
    status.className = "stage-status bad";
    status.textContent = "上传失败：" + error.message;
    toast(label + " 上传失败：" + error.message);
  } finally {
    button.disabled = false;
    updateRunState();
  }
}

function fillSample(role) {
  const base = role === "alice" ? 100000 : 100050;
  const lines = [];
  for (let i = 0; i < 100; i += 1) lines.push(base + i);
  $(role + "Text").value = lines.join("\n");
  toast((role === "alice" ? "Alice" : "Bob") + " 样例已填入：100 条，交集 50 条");
}

function renderResult(result) {
  state.result = result;
  const panel = $("resultPanel");
  const error = $("runError");
  if (!result || result.ok === false) {
    panel.classList.add("hidden");
    error.classList.remove("hidden");
    error.textContent = (result && (result.error || "运行失败")) || "运行失败";
    updateRunState();
    return;
  }
  error.classList.add("hidden");
  panel.classList.remove("hidden");
  $("intersectionValue").textContent = fmt(result.intersection);
  const relay = result.relay || {};
  const cells = [
    ["Alice 输入", fmt(result.input_a) + " 条"],
    ["Bob 输入", fmt(result.input_b) + " 条"],
    ["传输", result.transport === "relay" ? "云中转（盲转发）" : "P2P 直连"],
    ["总耗时", fmt(result.elapsed_s) + " s"],
    ["Alice 节点", result.alice && result.alice.node ? result.alice.node : "—"],
    ["Bob 节点", result.bob && result.bob.node ? result.bob.node : "—"],
  ];
  if (result.transport === "relay") {
    cells.push(["中继字节", fmt(relay.bytes_forwarded) + " B"]);
    cells.push(["中继连接", fmt(relay.connections)]);
  }
  $("resultGrid").innerHTML = cells.map(([label, value]) =>
    `<div class="result-cell"><span>${escapeHtml(label)}</span><b>${escapeHtml(value)}</b></div>`).join("");
  const checks = [
    "控制面收到的集合数量：0（只收到两个 stage_id）",
    "Alice 节点只保存 Alice 的输入；Bob 节点只保存 Bob 的输入",
    "结果只返回交集基数，不返回交集元素",
  ];
  if (result.transport === "relay") {
    checks.push("中继只转发 PSI 协议字节，plaintext_inspected=false，payload_logged=false");
  }
  $("privacyChecklist").innerHTML = checks.map((text) => `<div><i></i><span>${escapeHtml(text)}</span></div>`).join("");
  updateRunState();
}

async function runDistributed() {
  if (!pipelineComplete()) return toast("先把四个槽位编排完整");
  if (!state.aliceStage || !state.bobStage) return toast("Alice/Bob 都要先在自己的节点暂存");
  const transport = $("transport").value;
  state.busy = true;
  updateRunState();
  $("runError").classList.add("hidden");
  $("runStatus").textContent = "正在启动双节点 PSI…";
  const started = Date.now();
  const timer = setInterval(() => {
    $("runStatus").textContent = "双节点 PSI 运行中… " + ((Date.now() - started) / 1000).toFixed(1) + " s";
  }, 250);
  try {
    const result = await fetchJson("/api/psi2p/run", {
      method: "POST",
      body: {
        alice_url: nodeBase("alice"),
        bob_url: nodeBase("bob"),
        relay_url: $("relayUrl").value.trim() || nodeBase("alice"),
        alice_stage: state.aliceStage.stage_id,
        bob_stage: state.bobStage.stage_id,
        transport,
        port: Number($("port").value),
        relay_port: Number($("relayPort").value),
        threads: Number($("threads").value),
        timeout_s: 300,
      },
      timeoutMs: 900000,
    });
    renderResult(result);
    if (result.ok) toast("双节点 PSI 完成：交集 " + fmt(result.intersection) + " 条");
    else toast("运行失败：" + (result.error || "未知错误"));
  } catch (error) {
    renderResult({ ok: false, error: error.message });
    toast("运行失败：" + error.message);
  } finally {
    clearInterval(timer);
    state.busy = false;
    updateRunState();
  }
}
async function runSelftest() {
  const button = $("selftestBtn");
  const status = $("selftestStatus");
  const panel = $("selftestPanel");
  button.disabled = true;
  status.textContent = "正在本机回环跑 8 组 × 100 条…";
  panel.classList.add("hidden");
  try {
    const data = await fetchJson("/api/psi2p/selftest", {
      method: "POST",
      body: { rounds: 8, size: 100, threads: Number($("threads").value) || 4 },
      timeoutMs: 900000,
    });
    panel.classList.remove("hidden");
    if (!data.available) {
      status.textContent = "不可用：" + (data.error || "两方二进制未就绪");
      $("selftestSummary").innerHTML = `<div class="stage-status bad">${escapeHtml(data.error || "")}</div>`;
      $("selftestBody").innerHTML = "";
      return;
    }
    status.textContent = `完成：${data.passed}/${data.rounds} 组通过，用时 ${data.elapsed_s}s`;
    $("selftestSummary").innerHTML =
      `<div class="stage-status ${data.ok ? "ok" : "bad"}">` +
      `范围：${escapeHtml(data.scope)} · 每组 ${fmt(data.size)} 条 · 期望交集 ${fmt(data.size / 2)} 条 · ` +
      `通过 ${data.passed}/${data.rounds}</div>`;
    $("selftestBody").innerHTML = (data.results || []).map((item) =>
      `<tr><td>${item.round}</td><td>${fmt(item.expected)}</td><td>${fmt(item.intersection)}</td>` +
      `<td>${item.elapsed_s == null ? "—" : fmt(item.elapsed_s) + " s"}</td>` +
      `<td>${item.communication_mb == null ? "—" : fmt(item.communication_mb) + " MB"}</td></tr>`).join("");
  } catch (error) {
    status.textContent = "自检失败：" + error.message;
    panel.classList.remove("hidden");
    $("selftestSummary").innerHTML = `<div class="stage-status bad">${escapeHtml(error.message)}</div>`;
    $("selftestBody").innerHTML = "";
  } finally {
    button.disabled = false;
  }
}

function exportResult() {
  if (!state.result) return;
  const blob = new Blob([JSON.stringify(state.result, null, 2)], { type: "application/json" });
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = "psi2p-result-" + new Date().toISOString().replace(/[:.]/g, "-") + ".json";
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  toast("结果 JSON 已导出");
}

function updateTransportNote() {
  const relay = $("transport").value === "relay";
  $("relayRow").classList.toggle("hidden", !relay);
  $("transportNote").textContent = relay
    ? "云中转：Bob 先连中继，中继再连 Alice；中继只转发 PSI 协议字节并计数，不解析、不落盘。"
    : "P2P：Bob 直接连接 Alice 的监听端口，不经过第三方。";
  $("transportNote").className = "stage-status";
}

function renderInfo(info) {
  const config = info.config || {};
  const alice = config.alice || {};
  const bob = config.bob || {};
  const relay = config.relay || {};
  if (! $("aliceUrl").value) $("aliceUrl").value = alice.url || "";
  if (! $("bobUrl").value) $("bobUrl").value = bob.url || "";
  if (! $("relayUrl").value) $("relayUrl").value = relay.url || alice.url || "";
  if (config.port) $("port").value = config.port;
  if (config.relay_port) $("relayPort").value = config.relay_port;
  if (config.threads) $("threads").value = config.threads;
  $("aliceNodeLabel").textContent = `${alice.name || "Alice"} · ${alice.advertise_host || ""} · 只保存 Alice 集合`;
  $("bobNodeLabel").textContent = `${bob.name || "Bob"} · ${bob.advertise_host || ""} · 只保存 Bob 集合`;
  const binary = info.binary || {};
  const binaryBox = $("binaryInfo");
  if (binary.available) {
    binaryBox.className = "stage-status ok";
    binaryBox.innerHTML = `两方二进制已就绪：<code>${escapeHtml(binary.path)}</code>`;
  } else {
    binaryBox.className = "stage-status bad";
    binaryBox.innerHTML = `控制面本机未找到两方二进制。<br><code>${escapeHtml(binary.path || "")}</code><br>${escapeHtml(binary.hint || "")}`;
  }
  const nodeBox = $("nodeInfo");
  nodeBox.className = "stage-status ok";
  nodeBox.innerHTML =
    `编排默认：<b>${escapeHtml(alice.name || "Alice")}</b> → <b>${escapeHtml(bob.name || "Bob")}</b> · ` +
    `组件 <code>${escapeHtml((info.component || {}).name || "blazingfast-psi-2p")}</code>`;
  const secureNodes = /^https:/i.test(alice.url || "") || /^https:/i.test(bob.url || "");
  $("aliceStageBtn").disabled = secureNodes;
  $("bobStageBtn").disabled = secureNodes;
  if (secureNodes) {
    nodeBox.className = "stage-status warn";
    nodeBox.innerHTML += "<br>当前是 HTTPS 上传通道：本旧版页不再从浏览器直传，请使用 <code>/psi2p</code> 的 Alice/Bob 节点上传页。";
  }
}

function bindButtons() {
  $("aliceStageBtn").addEventListener("click", () => stageRole("alice"));
  $("bobStageBtn").addEventListener("click", () => stageRole("bob"));
  $("aliceSample").addEventListener("click", () => fillSample("alice"));
  $("bobSample").addEventListener("click", () => fillSample("bob"));
  $("runBtn").addEventListener("click", runDistributed);
  $("exportBtn").addEventListener("click", exportResult);
  $("selftestBtn").addEventListener("click", runSelftest);
  $("transport").addEventListener("change", updateTransportNote);
}

async function boot() {
  bindPipeline();
  bindButtons();
  try {
    const info = await fetchJson("/api/psi2p", { timeoutMs: 30000 });
    state.info = info;
    renderInfo(info);
    updateTransportNote();
  } catch (error) {
    $("binaryInfo").className = "stage-status bad";
    $("binaryInfo").textContent = "读取组件配置失败：" + error.message;
    $("nodeInfo").className = "stage-status bad";
    $("nodeInfo").textContent = "请确认当前服务已加载 psi2p 路由。";
  }
  updateRunState();
}

boot();

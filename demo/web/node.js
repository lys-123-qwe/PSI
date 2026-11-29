const $ = (id) => document.getElementById(id);
const fmt = (n) => Number(n).toLocaleString("zh-CN");
const ROLE_LABEL = { 0: "P0 · 接收方", 1: "P1 · 发送方", 2: "P2 · 发送方" };

const state = {
  status: null,
  role: 0,
  file: null,
  staged: null,
  result: null,
  resultExport: true,
  maxItems: 131072,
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
  toast._timer = setTimeout(() => el.classList.remove("show"), 3200);
}

function setStatus(el, text, kind = "") {
  el.textContent = text;
  el.className = `node-status${kind ? ` ${kind}` : ""}`;
}

function parseItems(text) {
  const items = [];
  const seen = new Set();
  for (const raw of String(text).split(/\r?\n/)) {
    const value = raw.trim();
    if (!value || seen.has(value)) continue;
    seen.add(value);
    items.push(value);
    if (items.length > state.maxItems) {
      throw new Error(`单方去重后超过 ${fmt(state.maxItems)} 条，请先抽样`);
    }
  }
  return items;
}

async function hashItems(items) {
  const hashes = new Array(items.length);
  for (let index = 0; index < items.length; index += 1) {
    hashes[index] = window.sha256Hex(items[index]).slice(0, 32);
    if (index % 4000 === 3999) await new Promise((resolve) => setTimeout(resolve, 0));
  }
  return hashes;
}

function renderFacts() {
  const info = state.status || {};
  const rows = [
    `<li><b>节点</b><br>${escapeHtml(info.node || "—")}${info.hostname ? ` · ${escapeHtml(info.hostname)}` : ""}</li>`,
    `<li><b>对外地址</b><br>${escapeHtml(info.advertise_host || "未设置 PSI_ADVERTISE_HOST")}</li>`,
    `<li><b>本节点角色</b><br>${(info.roles || [0, 1, 2]).map((role) => `P${role}`).join(" · ")}</li>`,
    `<li><b>真实后端</b><br>${info.binary_exists ? "已就绪" : "未找到可执行二进制"}${info.port_base ? ` · 端口基址 ${escapeHtml(info.port_base)}` : ""}</li>`,
    `<li><b>单方上限</b><br>${fmt(state.maxItems)} 条（运营容量 2^${escapeHtml(info.capacity_n_log || 17)}）</li>`,
    `<li><b>P0 结果查看</b><br>${state.resultExport ? "本节点允许查询" : "已被 PSI_NODE_RESULT_EXPORT 关闭"}</li>`,
  ];
  $("nodeFacts").innerHTML = rows.join("");
  const banner = $("nodeBanner");
  if (info.binary_exists) {
    setStatus(banner, `本节点 ${info.node || ""} 已连接；可以上传本角色集合。`, "ok");
  } else {
    setStatus(banner, `本节点 ${info.node || ""} 未找到真实二进制；上传接口可用，但运行真实协议前需要先编译并设置 MYPSI_BIN。`, "warn");
  }
}

function applyRoles() {
  const info = state.status || {};
  const roles = Array.isArray(info.roles) && info.roles.length ? info.roles.map(Number) : [0, 1, 2];
  const select = $("roleSelect");
  Array.from(select.options).forEach((option) => {
    const role = Number(option.value);
    option.disabled = !roles.includes(role);
    if (option.disabled) option.textContent = `${ROLE_LABEL[role]}（本节点未配置）`;
  });
  const query = Number(new URLSearchParams(location.search).get("role"));
  const preferred = roles.includes(query) ? query : roles[0];
  select.value = String(preferred);
  state.role = preferred;
  updateResultPanel();
}

function updateResultPanel() {
  const panel = $("p0ResultPanel");
  if (!panel) return;
  const visible = state.role === 0;
  panel.classList.toggle("hidden", !visible);
  if (!visible) return;
  const status = $("resultStatus");
  if (!state.resultExport) {
    setStatus(status, "本节点已关闭 P0 结果导出（PSI_NODE_RESULT_EXPORT=0）；协议结果仍保留在节点本地。", "warn");
    $("queryResultBtn").disabled = true;
  } else {
    $("queryResultBtn").disabled = false;
  }
}

function resetStage() {
  state.staged = null;
  $("stagedBox").classList.add("hidden");
  $("stagedId").textContent = "—";
  $("stagedMeta").textContent = "";
  $("stageBtn").disabled = !state.file;
}

async function loadFile(file) {
  state.file = null;
  state.staged = null;
  $("stageBtn").disabled = true;
  $("stagedBox").classList.add("hidden");
  if (!file) {
    $("nodePreview").textContent = "文件只在浏览器内存中读取；不会上传明文。";
    return;
  }
  $("nodePreview").textContent = "正在读取并本地哈希…";
  try {
    const text = await file.text();
    const items = parseItems(text);
    if (!items.length) throw new Error("文件里没有有效行");
    const hashes = await hashItems(items);
    state.file = { name: file.name, items, hashes };
    $("nodePreview").textContent = `${items.slice(0, 5).join("\n")}${items.length > 5 ? "\n…" : ""}\n\n共 ${fmt(items.length)} 条；浏览器本地已哈希，等待提交。`;
    $("stageBtn").disabled = false;
    setStatus($("stageStatus"), `已读取 ${fmt(items.length)} 条，明文仍只在浏览器内存中。`, "ok");
  } catch (error) {
    $("nodePreview").textContent = error.message;
    setStatus($("stageStatus"), `读取失败：${error.message}`, "bad");
  }
}

async function stage() {
  if (!state.file) return;
  const button = $("stageBtn");
  button.disabled = true;
  setStatus($("stageStatus"), "正在把 128-bit 哈希提交到本节点代理…");
  try {
    const response = await fetch("/api/node/stage", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        role: state.role,
        set: state.file.hashes.join("\n"),
        ttl: 1800,
      }),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
    state.staged = data;
    $("stagedId").textContent = data.staged_id;
    $("stagedMeta").textContent =
      `节点 ${data.node || ""} · P${state.role} · ${fmt(data.count)} 条 · ` +
      `摘要 ${data.digest || "—"} · ${data.expires_in ? `${Math.round(data.expires_in / 60)} 分钟内有效` : ""}`;
    $("stagedBox").classList.remove("hidden");
    setStatus($("stageStatus"), `本节点已暂存 ${fmt(data.count)} 条哈希；控制台只需要 staged_id。`, "ok");
  } catch (error) {
    setStatus($("stageStatus"), `提交失败：${error.message}`, "bad");
  } finally {
    button.disabled = false;
  }
}

async function copyStaged() {
  const value = state.staged ? state.staged.staged_id : "";
  if (!value) return;
  try {
    await navigator.clipboard.writeText(value);
    toast("staged_id 已复制，发给控制台即可");
  } catch (_) {
    toast(`复制失败，请手动复制：${value}`);
  }
}

async function queryResult() {
  const runId = $("runIdInput").value.trim();
  if (!/^[A-Za-z0-9_.-]{1,80}$/.test(runId)) {
    setStatus($("resultStatus"), "run_id 只能包含字母、数字、下划线、点和连字符。", "bad");
    return;
  }
  const button = $("queryResultBtn");
  button.disabled = true;
  setStatus($("resultStatus"), "正在向本节点查询；明细不会离开这台机器…");
  try {
    const response = await fetch(`/api/node/run?run_id=${encodeURIComponent(runId)}&include_hashes=1`, { cache: "no-store" });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
    if (Number(data.role) !== 0) throw new Error("这个 run_id 不属于 P0；只有接收方节点保存交集");
    if (data.state !== "done") throw new Error(`任务状态是 ${data.state || "未知"}，请等协议结束后再查询`);
    state.result = data;
    if (data.intersection_hashes_redacted === false) state.resultExport = true;
    const hashes = Array.isArray(data.intersection_hashes) ? data.intersection_hashes : [];
    const map = new Map();
    if (state.file && state.role === 0) {
      state.file.hashes.forEach((hash, index) => map.set(hash, state.file.items[index]));
    }
    const mapped = hashes.map((hash) => map.get(hash) || hash);
    const mappedCount = hashes.reduce((count, hash) => count + (map.has(hash) ? 1 : 0), 0);
    const preview = mapped.slice(0, 20).map((item, index) => `${String(index + 1).padStart(2, "0")}. ${item}`).join("\n");
    const accept = data.decision === "accept";
    $("resultCount").textContent = accept ? `${fmt(data.intersection_size || hashes.length)} 条` : "⊥ 未达到门限";
    $("resultMeta").textContent = accept
      ? (mappedCount === 0
        ? "当前浏览器没有加载 P0 文件，以下显示 128-bit 哈希；重新选择 P0 文件后可映射回原文。"
        : mappedCount < hashes.length
        ? `已把 ${fmt(mappedCount)} / ${fmt(hashes.length)} 条映射回本机原文；其余显示 128-bit 哈希。`
        : "以下元素已在本节点浏览器内映射回原文，未上传。")
      : "未达到门限：协议没有输出交集元素。";
    $("resultDigest").textContent = `摘要：${data.intersection_digest || "—"}`;
    $("resultPreview").textContent = accept
      ? (preview + (mapped.length > 20 ? `\n… 另有 ${fmt(mapped.length - 20)} 条` : ""))
      : "本次没有可展示的交集元素。";
    $("resultBox").classList.remove("hidden");
    setStatus($("resultStatus"), accept ? "已从本节点本地读到结果；控制台没有收到这些元素。" : "本节点确认：未达到门限，输出 ⊥。", "ok");
  } catch (error) {
    $("resultBox").classList.add("hidden");
    setStatus($("resultStatus"), `查询失败：${error.message}`, "bad");
  } finally {
    button.disabled = !state.resultExport;
  }
}

async function boot() {
  $("roleSelect").addEventListener("change", (event) => {
    state.role = Number(event.target.value);
    resetStage();
  });
  $("nodeFile").addEventListener("change", (event) => loadFile(event.target.files && event.target.files[0]));
  $("stageBtn").addEventListener("click", stage);
  $("clearBtn").addEventListener("click", () => {
    state.file = null;
    $("nodeFile").value = "";
    $("nodePreview").textContent = "文件只在浏览器内存中读取；不会上传明文。";
    setStatus($("stageStatus"), "等待选择文件。");
    resetStage();
  });
  $("copyBtn").addEventListener("click", copyStaged);
  $("queryResultBtn").addEventListener("click", queryResult);
  $("runIdInput").addEventListener("keydown", (event) => {
    if (event.key === "Enter") queryResult();
  });
  const requestedRun = new URLSearchParams(location.search).get("run_id");
  if (requestedRun) $("runIdInput").value = requestedRun;
  try {
    const response = await fetch("/api/node/status", { cache: "no-store" });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
    state.status = data;
    state.maxItems = Number(data.max_items_per_party || 131072);
    state.resultExport = data.result_export !== false;
    applyRoles();
    renderFacts();
  } catch (error) {
    setStatus($("nodeBanner"), `读取节点状态失败：${error.message}`, "bad");
  }
}

boot();

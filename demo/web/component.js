const $ = (id) => document.getElementById(id);
const fmt = (n) => Number(n).toLocaleString("zh-CN");

const state = { manifest: null, version: "", name: "", components: [] };

function toast(message) {
  const el = $("toast");
  el.textContent = message;
  el.classList.add("show");
  clearTimeout(toast._timer);
  toast._timer = setTimeout(() => el.classList.remove("show"), 3200);
}

function escapeHtml(value) {
  return String(value == null ? "" : value)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#039;");
}

function card(label, value, note) {
  return `<div class="component-card"><span>${escapeHtml(label)}</span><strong>${escapeHtml(value)}</strong>` +
    (note ? `<small>${escapeHtml(note)}</small>` : "") + `</div>`;
}

function isTwoParty(data) {
  const parties = Number(((data.inputs || {}).constraints || {}).parties || (data.limits || {}).max_parties || 0);
  return parties === 2 || String(data.name || "").indexOf("blazingfast") >= 0;
}

function renderHero(data) {
  const two = isTwoParty(data);
  $("heroTitle").textContent = two
    ? "两方精确 PSI：Alice / Bob 双节点，支持 P2P 与盲转发"
    : "三方概率门限 PSI，封装成可注册的平台组件";
  $("heroText").textContent = two
    ? "Alice 与 Bob 各自在自己的节点暂存集合、各自启动自己的进程；控制面只交换 stage_id、地址和端口，最终只拿到交集基数。传输可直连，也可经只转发字节、不解析不落盘的盲中继。"
    : "这个页面把算法能力写成平台能读的清单：组件名、版本、输入输出、参数、容量边界、网络端口和隐私边界。后续接入隐语/K8S 类平台时，平台按清单注册、按版本选择、按参数编排，不需要改协议代码。";
}

function renderSummary(data) {
  const limits = data.limits || {};
  const runtime = data.runtime || {};
  const paper = data.paper || {};
  const two = isTwoParty(data);
  const nLog = limits.capacity_n_log || limits.binary_supported_n_log || "—";
  $("summaryGrid").innerHTML = [
    card("组件名", data.name, data.display_name),
    card("版本", data.selected_version || data.version, "平台按版本选择；旧版本保留兼容"),
    card("协议", data.protocol, paper.venue ? `${paper.venue} · ${paper.title}` : ""),
    card("参与方", two ? "2 方" : "3 方", two ? "Alice / Bob 各持一方集合" : "P0/P1/P2，门限由三方共同判定"),
    card("单方上限", `${fmt(limits.max_items_per_party)} 条`, `容量 2^${nLog}`),
    card("哈希位长", `${limits.hash_bits} bit`, two ? "输入为 uint32，明文不出节点" : `${limits.hash_hex_chars || "—"} 位十六进制；明文不出节点`),
    card("运行时", `${runtime.os || "linux"} / ${runtime.arch || "x86_64"}`, `NTL: ${runtime.ntl && runtime.ntl.used ? "启用" : "未声明"}`),
  ].join("");
  $("versionPill").textContent = data.selected_version || data.version || "—";
  document.title = two ? "PSI Lab · 两方组件" : "PSI Lab · 平台组件";
}

function renderIO(data) {
  const inputs = data.inputs || {};
  const outputs = data.outputs || {};
  const params = (inputs.parameters) || {};
  const constraints = inputs.constraints || {};
  const capacity = constraints.capacity_n_log;
  let capacityText = "";
  if (capacity && typeof capacity === "object") {
    capacityText = `容量 2^${capacity.min || "—"}–2^${capacity.max || "—"}` +
      `（实际运营 2^${capacity.operational_max || "—"}）`;
  } else if (capacity) {
    capacityText = `容量上限 2^${capacity}`;
  }
  const paramRows = Object.entries(params).map(([key, value]) => (
    `<tr><td><code>${escapeHtml(key)}</code></td><td>${escapeHtml(value.type || "")}</td>` +
    `<td>${escapeHtml(value.description || "")}</td></tr>`
  )).join("");
  const outputRows = Object.entries(outputs).map(([key, value]) => (
    `<tr><td><code>${escapeHtml(key)}</code></td><td>${escapeHtml(value.type || "")}</td>` +
    `<td>${escapeHtml(value.description || "")}</td></tr>`
  )).join("");
  $("ioContent").innerHTML =
    `<h3>输入与初始化参数</h3><p class="hint">${escapeHtml(inputs.sets && inputs.sets.items ? inputs.sets.items.description : "")}</p>` +
    `<p class="hint">约束：参与方 ${escapeHtml(constraints.parties || "—")} 个；` +
    `位长 ${escapeHtml(constraints.hash_bits || constraints.input_bits || "—")} bit；` +
    `单方运营上限 ${constraints.max_items_per_party ? fmt(constraints.max_items_per_party) + " 条" : "—"}；` +
    `硬上限 ${constraints.hard_max_items_per_party ? fmt(constraints.hard_max_items_per_party) + " 条" : "—"}；` +
    capacityText + `。超限时按下方策略拒绝启动。</p>` +
    `<table class="manifest-table"><thead><tr><th>参数</th><th>类型</th><th>说明</th></tr></thead><tbody>${paramRows}</tbody></table>` +
    `<h3 style="margin-top:18px">输出</h3>` +
    `<table class="manifest-table"><thead><tr><th>字段</th><th>类型</th><th>说明</th></tr></thead><tbody>${outputRows}</tbody></table>`;
}

function renderRoles(data) {
  const roles = data.roles || [];
  const network = data.network || {};
  const roleCards = roles.map((role) => (
    `<div class="component-card"><span>P${escapeHtml(role.id)} · ${escapeHtml(role.name)}</span>` +
    `<strong>${escapeHtml(role.display_name)}</strong>` +
    `<small>输入：${escapeHtml(role.input)}<br>网络：${escapeHtml(role.network)}</small></div>`
  )).join("");
  const ports = network.ports || {};
  const portChips = Object.entries(ports).map(([key, value]) => (
    `<span class="role-chip"><b>${escapeHtml(key)}</b> ${escapeHtml(value)}</span>`
  )).join("");
  const relay = network.relay;
  const relayText = relay
    ? `<p class="hint">中继：<code>${escapeHtml(relay.mode || "")}</code>；只看到 ${escapeHtml(relay.sees || "")}；` +
      `解析明文 <code>${relay.plaintext_inspected ? "true" : "false"}</code>；落盘 <code>${relay.payload_logged ? "true" : "false"}</code>。</p>`
    : "";
  $("rolesContent").innerHTML =
    `<div class="component-grid">${roleCards}</div>` +
    `<p class="hint" style="margin-top:14px">端口偏移：</p><div>${portChips}</div>` +
    (network.role_host_env ? `<p class="hint">环境变量：${(network.role_host_env || []).map((item) => `<code>${escapeHtml(item)}</code>`).join(" / ")}；` +
      `绑定地址 <code>${escapeHtml(network.bind_host_env || "")}</code>。</p>` : "") +
    relayText;
}

function renderManifest(data) {
  const clean = { ...data };
  delete clean.registry;
  $("manifestJson").textContent = JSON.stringify(clean, null, 2);
  const curl = `curl -X POST http://127.0.0.1:8787/api/component/register \\\n` +
    `  -H "Content-Type: application/json" \\\n` +
    `  --data-binary @component.json`;
  $("registerExample").textContent = curl;
  $("registerStatus").textContent = data.registry
    ? `演示注册表已有 ${data.registry.count} 个组件记录。`
    : "";
}

async function loadComponents() {
  const response = await fetch("/api/component/versions", { cache: "no-store" });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
  state.components = data.components || [];
  if (!state.components.length) {
    state.components = [{ name: "ptpsi-qin3", display_name: "三方概率门限 PSI（Qin-3）", version: data.active }];
  }
  const select = $("componentSelect");
  select.innerHTML = state.components.map((item) => (
    `<option value="${escapeHtml(item.name)}">${escapeHtml(item.display_name || item.name)} · v${escapeHtml(item.version || "")}</option>`
  )).join("");
}

function setUrl(name) {
  const url = new URL(window.location.href);
  if (name && name !== "ptpsi-qin3") url.searchParams.set("name", name);
  else url.searchParams.delete("name");
  window.history.replaceState(null, "", url.toString());
}

async function load(name, version) {
  const chosen = name || state.name || "ptpsi-qin3";
  const query = new URLSearchParams();
  if (chosen !== "ptpsi-qin3") query.set("name", chosen);
  if (version) query.set("version", version);
  const suffix = query.toString() ? `?${query.toString()}` : "";
  const response = await fetch(`/api/component${suffix}`, { cache: "no-store" });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
  state.manifest = data;
  state.name = data.name || chosen;
  state.version = data.selected_version || data.version;
  renderHero(data);
  renderSummary(data);
  renderIO(data);
  renderRoles(data);
  renderManifest(data);
  const select = $("versionSelect");
  const versions = data.available_versions || [];
  select.innerHTML = versions.map((item) => `<option value="${escapeHtml(item)}">${escapeHtml(item)}</option>`).join("");
  select.value = state.version;
  $("componentSelect").value = state.name;
  $("registryName").value = state.name;
  setUrl(state.name);
}

async function register() {
  if (!state.manifest) return;
  $("registerBtn").disabled = true;
  try {
    const clean = { ...state.manifest };
    delete clean.registry;
    delete clean.selected_version;
    delete clean.available_versions;
    const response = await fetch("/api/component/register", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ manifest: clean }),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
    toast(`已注册 ${data.registry_id}`);
    $("registerStatus").textContent = `注册成功：${data.registry_id}`;
    await loadRegistry();
  } catch (error) {
    toast(`注册失败：${error.message}`);
  } finally {
    $("registerBtn").disabled = false;
  }
}

function renderRegistry(data) {
  const items = data.items || [];
  const el = $("registryList");
  if (!items.length) {
    el.innerHTML = `<p class="hint">没有匹配的注册记录。先点上方“注册到演示注册表”。</p>`;
    return;
  }
  el.innerHTML = items.map((item) => {
    const manifest = item.manifest || {};
    const limits = manifest.limits || {};
    return `<div class="component-card"><span>${escapeHtml(item.name || "")}</span>` +
      `<strong>v${escapeHtml(item.version || "")}</strong>` +
      `<small>${escapeHtml(item.registry_id || "")}<br>` +
      `注册时间：${escapeHtml(item.registered_at || "—")}<br>` +
      `单方上限：${limits.max_items_per_party ? fmt(limits.max_items_per_party) + " 条" : "—"}</small></div>`;
  }).join("");
}

async function loadRegistry() {
  const name = $("registryName").value.trim();
  const version = $("registryVersion").value.trim();
  const query = new URLSearchParams();
  if (name) query.set("name", name);
  if (version) query.set("version", version);
  try {
    const response = await fetch(`/api/component/registry?${query.toString()}`, { cache: "no-store" });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
    renderRegistry(data);
    toast(`查询到 ${data.count} 条注册记录`);
  } catch (error) {
    $("registryList").innerHTML = `<p class="hint">查询失败：${escapeHtml(error.message)}</p>`;
    toast(`注册查询失败：${error.message}`);
  }
}

async function copyCurl() {
  const text = $("registerExample").textContent;
  try {
    await navigator.clipboard.writeText(text);
    toast("注册命令已复制");
  } catch (_) {
    toast("浏览器未允许剪贴板");
  }
}

function download() {
  if (!state.manifest) return;
  const clean = { ...state.manifest };
  delete clean.registry;
  delete clean.selected_version;
  delete clean.available_versions;
  const blob = new Blob([JSON.stringify(clean, null, 2)], { type: "application/json" });
  const link = document.createElement("a");
  link.href = URL.createObjectURL(blob);
  link.download = `component-${state.name}-${state.version}.json`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

async function boot() {
  $("componentSelect").addEventListener("change", (event) => {
    load(event.target.value).catch((error) => toast(`切换组件失败：${error.message}`));
  });
  $("versionSelect").addEventListener("change", (event) => {
    load(state.name, event.target.value).catch((error) => toast(`切换版本失败：${error.message}`));
  });
  $("refreshBtn").addEventListener("click", () => load(state.name, state.version));
  $("downloadBtn").addEventListener("click", download);
  $("registerBtn").addEventListener("click", register);
  $("copyCurlBtn").addEventListener("click", copyCurl);
  $("registryQueryBtn").addEventListener("click", loadRegistry);
  $("registryName").addEventListener("keydown", (event) => {
    if (event.key === "Enter") loadRegistry();
  });
  $("registryVersion").addEventListener("keydown", (event) => {
    if (event.key === "Enter") loadRegistry();
  });
  try {
    await loadComponents();
    const fromUrl = new URLSearchParams(window.location.search).get("name") || "";
    const known = state.components.some((item) => item.name === fromUrl);
    const initial = known ? fromUrl : (state.components[0] || {}).name || "ptpsi-qin3";
    await load(initial);
    await loadRegistry();
  } catch (error) {
    toast(`读取组件清单失败：${error.message}`);
  }
}

boot();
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
  const policy = Array.isArray(constraints.error_policy) ? constraints.error_policy
    : (Array.isArray((data.limits || {}).error_policy) ? data.limits.error_policy : []);
  const policyHtml = policy.length
    ? `<h3 style="margin-top:18px">超限与错误策略</h3><ul class="hint" style="margin:8px 0 0 18px">` +
      policy.map((item) => `<li>${escapeHtml(item)}</li>`).join("") + `</ul>`
    : "";
  $("ioContent").innerHTML =
    `<h3>输入与初始化参数</h3><p class="hint">${escapeHtml(inputs.sets && inputs.sets.items ? inputs.sets.items.description : "")}</p>` +
    `<p class="hint">约束：参与方 ${escapeHtml(constraints.parties || "—")} 个；` +
    `位长 ${escapeHtml(constraints.hash_bits || constraints.input_bits || "—")} bit；` +
    `单方运营上限 ${constraints.max_items_per_party ? fmt(constraints.max_items_per_party) + " 条" : "—"}；` +
    `硬上限 ${constraints.hard_max_items_per_party ? fmt(constraints.hard_max_items_per_party) + " 条" : "—"}；` +
    capacityText + `。超限时按下方策略拒绝启动。</p>` + policyHtml +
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

function renderVersions(data) {
  const versions = data.versions || [];
  const el = $("versionHistory");
  if (!versions.length) {
    el.innerHTML = `<p class="hint">清单未提供版本记录。</p>`;
    return;
  }
  const current = data.selected_version || data.version;
  const rows = versions.map((item) => {
    const active = item.version === current;
    return `<tr><td><code>${escapeHtml(item.version || "")}</code></td>` +
      `<td>${active ? `<span style="color:var(--cyan)">当前</span>` : escapeHtml(item.status || "legacy")}</td>` +
      `<td>${escapeHtml(item.changes || "")}</td></tr>`;
  }).join("");
  el.innerHTML =
    `<table class="manifest-table"><thead><tr><th>版本</th><th>状态</th><th>变更</th></tr></thead><tbody>${rows}</tbody></table>` +
    `<p class="hint">平台按版本选择组件；旧版本保留清单用于兼容与回滚。</p>`;
}

function renderPrivacy(data) {
  const privacy = data.privacy || {};
  const network = data.network || {};
  const tsec = network.transport_security || {};
  const deployment = data.deployment || {};
  const resultScope = privacy.result_scope ||
    ((data.outputs || {}).result_scope || {}).const || "交集基数 / ⊥";
  const transport = tsec.tls_min
    ? `TLS ${tsec.tls_min}+；双向固定 ${tsec.mutual ? "是" : "否"}；明文口仅回环 ${tsec.plaintext_loopback_only ? "是" : "否"}`
    : (tsec.note || privacy.transport || "未声明");
  const items = [
    ["明文交换", privacy.plaintext_exchange === false ? "否" : (privacy.plaintext_exchange ? "是" : "清单未声明")],
    ["控制面收到集合", privacy.control_plane_receives_sets === false ? "否" : "见模式说明"],
    ["结果范围", resultScope],
    ["中继可见", privacy.relay_sees || (network.relay && network.relay.sees) || "未使用"],
    ["兼容转发", privacy.relay_mode || "未使用"],
    ["暂存清理", privacy.staged_cleanup || "运行进入终态后删除本角色暂存"],
    ["传输安全", transport],
    ["部署形态", (deployment.mode || []).join(" / ") || "—"],
  ];
  $("privacyContent").innerHTML =
    `<div class="component-grid">` +
    items.map(([label, value]) => card(label, String(value))).join("") +
    `</div>` +
    (privacy.note ? `<p class="hint">${escapeHtml(privacy.note)}</p>` : "");
}

function renderPsi2pEvidence(data) {
  const records = data.records || [];
  const ok = records.filter((item) => item.passed).length;
  const firstTls = (records.find((item) => item.tls_version) || {}).tls_version || "TLSv1.2+";
  const cipher = (records.find((item) => item.cipher) || {}).cipher || "—";
  const mutual = records.length > 0 && records.every((item) => item.mutual);
  const loopback = records.length > 0 && records.every((item) => item.plaintext_loopback_only);
  const cleared = records.length > 0 && records.every((item) => item.staged_cleared);
  const envelope = records.length > 0 && records.every((item) => item.upload_envelope);
  $("evidenceSummary").innerHTML = [
    card("通过", `${ok}/${records.length || data.groups}`, "两方节点端到端"),
    card("规模", `${fmt((data.size || {}).a)} × ${fmt((data.size || {}).b)}`, `交集 ${fmt(data.common)}；k=40 通过 / k=60 拒绝`),
    card("链路", firstTls, cipher),
    card("上传", envelope ? "信封加密" : "待确认", "AES-256-CTR + HMAC-SHA256"),
    card("互认", mutual ? "双向证书固定" : "未全部通过", loopback ? "明文口仅回环" : "回环限制未确认"),
    card("清理", cleared ? "运行后已删除" : "待确认", "两节点各自删除暂存"),
    card("生成时间", data.generated_at || "—", "与三方 8×100 分开统计"),
  ].join("");
  const rows = records.map((item) => {
    const color = item.passed ? "var(--cyan)" : "#ffb3b3";
    return `<tr><td>${escapeHtml(item.transport)}</td>` +
      `<td>${escapeHtml(`${item.size_a}/${item.size_b}`)}</td>` +
      `<td>${escapeHtml(item.common)}</td><td>${escapeHtml(item.threshold)}</td>` +
      `<td>${escapeHtml(item.expected)} → ${escapeHtml(item.decision)}</td>` +
      `<td>${item.intersection == null ? "⊥" : escapeHtml(item.intersection)}</td>` +
      `<td>${item.wall_s == null ? "—" : escapeHtml(Number(item.wall_s).toFixed(2) + "s")}</td>` +
      `<td>${escapeHtml(item.tls_version || "—")}</td>` +
      `<td>${item.upload_envelope ? "密文" : "明文"}</td>` +
      `<td>${item.mutual ? "是" : "否"} / ${item.plaintext_loopback_only ? "是" : "否"}</td>` +
      `<td>${item.staged_cleared ? "已删除" : "未确认"}</td>` +
      `<td style="color:${color}">${item.passed ? "PASS" : "FAIL"}</td></tr>`;
  }).join("");
  $("evidenceTable").innerHTML =
    `<table class="manifest-table"><thead><tr><th>模式</th><th>A/B 条数</th><th>交集</th><th>k</th>` +
    `<th>期望 → 实际</th><th>输出</th><th>耗时</th><th>TLS</th><th>上传</th><th>双向/回环</th><th>暂存</th><th>结果</th></tr></thead><tbody>${rows}</tbody></table>`;
  $("evidenceNote").textContent = data.note || "";
}

async function loadEvidence(name) {
  const value = String(name || "");
  const query = value && value !== "ptpsi-qin3" ? `?name=${encodeURIComponent(value)}` : "";
  let data;
  try {
    const response = await fetch(`/api/component/evidence${query}`, { cache: "no-store" });
    data = await response.json();
    if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
  } catch (error) {
    $("evidenceLabel").textContent = "验收证据";
    $("evidenceSummary").innerHTML = card("验收报告", "读取失败", error.message);
    $("evidenceTable").innerHTML = "";
    $("evidenceNote").textContent = "组件清单已加载，但证据接口暂时不可用。";
    return;
  }
  $("evidenceLabel").textContent = data.kind === "psi2p-tls"
    ? "验收证据 · 两方 TLS 100 × 100"
    : "验收证据 · 8 组 × 100 条";
  if (!data.ok) {
    $("evidenceSummary").innerHTML = card("验收报告", "未生成", data.hint || data.error || "");
    $("evidenceTable").innerHTML = "";
    $("evidenceNote").textContent = data.hint || data.error || "先运行对应验收脚本生成报告。";
    return;
  }
  if (data.kind === "psi2p-tls") {
    renderPsi2pEvidence(data);
    return;
  }
  const clearedCount = (data.records || []).filter((item) => item.staged_cleared).length;
  $("evidenceSummary").innerHTML = [
    card("通过", `${data.passed}/${data.groups}`, "真实分布式节点上的端到端回归"),
    card("规模", `${fmt(data.size)} 条/方`, `共 ${data.groups} 组；${data.physical_nodes || 2} 台物理节点`),
    card("拓扑", data.topology_mode || "—", data.probe_ok ? "节点互通预检通过" : "预检未通过"),
    card("同居角色", data.co_located || "—", "物理机与协议角色的对应关系"),
    card("暂存清理", `${clearedCount}/${(data.records || []).length}`, "运行终态后节点删除本角色暂存"),
    card("生成时间", data.generated_at || "—", data.mode ? `mode=${data.mode}` : ""),
  ].join("");
  const rows = (data.records || []).map((item) => {
    const ok = item.passed ? "PASS" : "FAIL";
    const color = item.passed ? "var(--cyan)" : "#ffb3b3";
    return `<tr><td>${escapeHtml(item.group)}</td><td>${escapeHtml(item.scenario)}</td>` +
      `<td>${escapeHtml(item.sizes ? `${item.sizes.a}/${item.sizes.b}/${item.sizes.c}` : "—")}</td>` +
      `<td>${escapeHtml(item.common)}</td><td>${escapeHtml(item.threshold)}</td>` +
      `<td>${escapeHtml(item.expected)} → ${escapeHtml(item.decision)}</td>` +
      `<td>${item.intersection_size == null ? "—" : escapeHtml(item.intersection_size)}</td>` +
      `<td>${item.wall_s == null ? "—" : escapeHtml(Number(item.wall_s).toFixed(2) + "s")}</td>` +
      `<td>${item.staged_cleared ? "已删除" : "未确认"}</td>` +
      `<td style="color:${color}">${ok}</td></tr>`;
  }).join("");
  $("evidenceTable").innerHTML =
    `<table class="manifest-table"><thead><tr><th>组</th><th>场景</th><th>A/B/C 条数</th><th>交集</th>` +
    `<th>门限 k</th><th>期望 → 实际</th><th>输出</th><th>耗时</th><th>暂存</th><th>结果</th></tr></thead><tbody>${rows}</tbody></table>`;
  $("evidenceNote").textContent = data.note || "";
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
  renderVersions(data);
  renderPrivacy(data);
  renderManifest(data);
  const select = $("versionSelect");
  const versions = data.available_versions || [];
  select.innerHTML = versions.map((item) => `<option value="${escapeHtml(item)}">${escapeHtml(item)}</option>`).join("");
  select.value = state.version;
  $("componentSelect").value = state.name;
  $("registryName").value = state.name;
  setUrl(state.name);
  await loadEvidence(state.name);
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
  $("packageBtn").addEventListener("click", () => {
    const name = state.name || "ptpsi-qin3";
    window.location.href = `/api/component/package?name=${encodeURIComponent(name)}`;
  });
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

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
  maxItems: 1048576,
  scenario: "",
  pubkey: "",
  pubkeyFingerprint: "",
  envelopeAlg: "",
  pubkeyReady: false,
  raw: null,
  table: null,
  pack: null,
  loadSeq: 0,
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

function dedupeItems(values) {
  const items = [];
  const seen = new Set();
  for (const raw of values) {
    const value = String(raw == null ? "" : raw).trim();
    if (!value || seen.has(value)) continue;
    seen.add(value);
    items.push(value);
    if (items.length > state.maxItems) {
      throw new Error(`单方去重后超过 ${fmt(state.maxItems)} 条，请先抽样`);
    }
  }
  return items;
}

function parseItems(text) {
  return dedupeItems(String(text).split(/\r?\n/));
}

function splitDelimitedLine(line, delimiter) {
  const cells = [];
  let current = "";
  let quoted = false;
  for (let index = 0; index < line.length; index += 1) {
    const char = line[index];
    if (char === '"') {
      if (quoted && line[index + 1] === '"') {
        current += '"';
        index += 1;
      } else {
        quoted = !quoted;
      }
    } else if (char === delimiter && !quoted) {
      cells.push(current);
      current = "";
    } else {
      current += char;
    }
  }
  cells.push(current);
  return cells.map((cell) => cell.trim());
}

function consistentDelimiter(lines, delimiter) {
  const widths = lines.slice(0, 6).map((line) => splitDelimitedLine(line, delimiter).length);
  return widths.length > 1 && widths[0] > 1 && widths.every((width) => width === widths[0]);
}

function parseTable(text, name) {
  const clean = String(text).replace(/^\uFEFF/, "");
  const lines = clean.split(/\r?\n/).filter((line) => line.trim());
  let delimiter = "";
  if (/\.tsv$/i.test(name) || consistentDelimiter(lines, "\t")) {
    delimiter = "\t";
  } else if (/\.csv$/i.test(name) || consistentDelimiter(lines, ",")) {
    delimiter = lines.some((line) => line.includes(",")) ? "," : "";
  }
  const rows = lines.map((line) => (delimiter ? splitDelimitedLine(line, delimiter) : [line.trim()]));
  const columns = Math.max(1, ...rows.map((row) => row.length));
  return { delimiter, rows, columns };
}

function headerLikely(row) {
  if (!Array.isArray(row) || !row.length) return false;
  const joined = row.join(" ").toLowerCase();
  if (!/(uid|user|phone|email|name|key|item|element|id|用户|编号|手机|身份|元素)/i.test(joined)) return false;
  return row.some((cell) => /[A-Za-z\u4e00-\u9fa5]/.test(cell) && !/\d/.test(cell));
}

async function hashItems(items) {
  const hashes = new Array(items.length);
  for (let index = 0; index < items.length; index += 1) {
    hashes[index] = window.sha256Hex(items[index]).slice(0, 32);
    if (index % 4000 === 3999) await new Promise((resolve) => setTimeout(resolve, 0));
  }
  return hashes;
}

function sampleLetter(role) {
  return { 0: "A", 1: "B", 2: "C" }[Number(role)] || "A";
}

function updateSampleLink() {
  const link = $("sampleLink");
  if (!link) return;
  link.href = `/static/samples/agent/${state.scenario || "med"}_${sampleLetter(state.role)}.txt`;
}

function participantLink() {
  return `${location.origin}/participant?role=${state.role}&scenario=${encodeURIComponent(state.scenario || "med")}`;
}

function updateParticipantLink() {
  const link = $("participantLink");
  if (link) link.href = participantLink();
}

async function loadPublicKey() {
  const el = $("cryptoStatus");
  if (el) setStatus(el, "正在读取本节点公钥…");
  try {
    const response = await fetch("/api/node/pubkey", { cache: "no-store" });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
    state.pubkey = String(data.key || "");
    state.pubkeyFingerprint = String(data.fingerprint || "");
    state.envelopeAlg = String(data.alg || "");
    state.pubkeyReady = Boolean(state.pubkey && window.AgentEnvelope && window.AgentEnvelope.ready());
    if (!state.pubkeyReady) throw new Error("浏览器加密组件不可用");
    if (el) {
      setStatus(
        el,
        `密文上传已启用 · ${state.envelopeAlg} · 公钥指纹 ${state.pubkeyFingerprint.slice(0, 24)}… · 明文不会离开浏览器`,
        "ok",
      );
    }
  } catch (error) {
    state.pubkey = "";
    state.pubkeyReady = false;
    if (el) setStatus(el, `密文上传不可用：${error.message}`, "bad");
  }
}

function renderCipherPreview(envelope) {
  const preview = $("cipherPreview");
  if (!preview || !envelope) return;
  const ct = String(envelope.ct || "");
  preview.textContent = `[密文信封] v${envelope.v || "?"} · ${envelope.alg || "?"} · ${envelope.aad || ""}\nct ${ct.length} 字符\n${ct.slice(0, 160)}…`;
  preview.classList.remove("hidden");
}

function renderFacts() {
  const info = state.status || {};
  const rows = [
    `<li><b>节点</b><br>${escapeHtml(info.node || "—")}${info.hostname ? ` · ${escapeHtml(info.hostname)}` : ""}</li>`,
    `<li><b>对外地址</b><br>${escapeHtml(info.advertise_host || "未设置 PSI_ADVERTISE_HOST")}</li>`,
    `<li><b>本节点角色</b><br>${(info.roles || [0, 1, 2]).map((role) => `P${role}`).join(" · ")}</li>`,
    `<li><b>真实后端</b><br>${info.binary_exists ? "已就绪" : "未找到可执行二进制"}${info.port_base ? ` · 端口基址 ${escapeHtml(info.port_base)}` : ""}</li>`,
    `<li><b>单方上限</b><br>${fmt(state.maxItems)} 条（运营容量 2^${escapeHtml(info.capacity_n_log || 20)}）</li>`,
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
  updateSampleLink();
  updateParticipantLink();
  renderCrypto();
  updateResultPanel();
}

function renderCrypto() {
  $("stageBtn").disabled = !state.file || !state.pubkeyReady;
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
  if ($("stagedAuto")) $("stagedAuto").textContent = "";
  const preview = $("cipherPreview");
  if (preview) {
    preview.textContent = "";
    preview.classList.add("hidden");
  }
  renderCrypto();
}

function renderColumnSelect(preferredColumn = 0, preferredSkip = null) {
  const table = state.table;
  const field = $("columnField");
  const select = $("columnSelect");
  const skip = $("skipHeader");
  if (!table || !table.delimiter) {
    field.classList.add("hidden");
    select.innerHTML = "";
    skip.checked = false;
    return;
  }
  const header = table.rows[0] || [];
  select.innerHTML = Array.from({ length: table.columns }, (_, index) => {
    const label = header[index] ? `第 ${index + 1} 列 · ${header[index]}` : `第 ${index + 1} 列`;
    return `<option value="${index}">${escapeHtml(label)}</option>`;
  }).join("");
  select.value = String(Math.min(Math.max(0, preferredColumn), table.columns - 1));
  skip.checked = preferredSkip == null ? headerLikely(header) : Boolean(preferredSkip);
  field.classList.remove("hidden");
}

function itemsFromTable() {
  const table = state.table;
  if (!table) return [];
  const column = Number($("columnSelect").value || 0);
  const skipHeader = table.delimiter && $("skipHeader").checked;
  const rows = table.rows.slice(skipHeader ? 1 : 0);
  const values = rows.map((row) => (table.delimiter ? row[column] : row[0]));
  return dedupeItems(values);
}

async function loadText(text, name, options = {}) {
  const seq = ++state.loadSeq;
  state.raw = { text, name };
  state.table = parseTable(text, name);
  const previousColumn = options.preserve ? Number($("columnSelect").value || 0) : 0;
  const previousSkip = options.preserve ? $("skipHeader").checked : null;
  renderColumnSelect(previousColumn, previousSkip);
  const items = itemsFromTable();
  if (!items.length) throw new Error("没有识别到有效元素，请检查文件内容或列选择");
  state.file = null;
  state.staged = null;
  $("stagedBox").classList.add("hidden");
  $("stageBtn").disabled = true;
  $("nodePreview").textContent = `正在本地哈希 ${fmt(items.length)} 条…`;
  const hashes = await hashItems(items);
  if (seq !== state.loadSeq) return;
  const column = Number($("columnSelect").value || 0);
  const skipHeader = state.table.delimiter && $("skipHeader").checked;
  state.file = { name, items, hashes, column, skipHeader };
  const source = state.table.delimiter
    ? `${name} · 第 ${column + 1} 列${skipHeader ? " · 已跳过表头" : ""}`
    : name;
  $("nodePreview").textContent =
    `${items.slice(0, 5).join("\n")}${items.length > 5 ? "\n…" : ""}\n\n` +
    `共 ${fmt(items.length)} 条 · ${source} · 浏览器本地已哈希，等待提交。`;
  renderCrypto();
  setStatus($("stageStatus"), `已读取 ${fmt(items.length)} 条，明文仍只在浏览器内存中。`, "ok");
  if (options.autoStage) {
    if (!state.pubkeyReady) throw new Error("节点公钥尚未就绪，请稍后点击“提交本角色密文”");
    await stage();
  }
}

async function rebuildFromRaw() {
  if (!state.raw) return;
  try {
    await loadText(state.raw.text, state.raw.name, { preserve: true });
  } catch (error) {
    $("nodePreview").textContent = error.message;
    setStatus($("stageStatus"), `读取失败：${error.message}`, "bad");
    renderCrypto();
  }
}

async function loadFile(file) {
  if (!file) {
    $("nodePreview").textContent = "文件只在浏览器内存中读取；不会上传明文。";
    return;
  }
  $("nodePreview").textContent = "正在读取并本地哈希…";
  try {
    await loadText(await file.text(), file.name);
  } catch (error) {
    $("nodePreview").textContent = error.message;
    setStatus($("stageStatus"), `读取失败：${error.message}`, "bad");
    renderCrypto();
  }
}

async function stage() {
  if (!state.file) return;
  if (!state.pubkeyReady) {
    setStatus($("stageStatus"), "节点公钥未就绪，不能上传。", "bad");
    return;
  }
  const button = $("stageBtn");
  button.disabled = true;
  setStatus($("stageStatus"), "正在本地生成密文信封并提交到本节点…");
  try {
    const plaintext = state.file.hashes.join("\n");
    const roleBinding = `node-p${state.role}`;
    const envelope = await window.AgentEnvelope.seal(plaintext, roleBinding, state.pubkey);
    renderCipherPreview(envelope);
    const response = await fetch("/api/node/stage", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        role: state.role,
        envelope,
        scenario: state.scenario,
        ttl: 1800,
      }),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
    await showStaged(data, `本节点已密文接收并暂存 ${fmt(data.count)} 条本方哈希；控制台会自动发现 staged_id。`);
  } catch (error) {
    setStatus($("stageStatus"), `提交失败：${error.message}`, "bad");
  } finally {
    renderCrypto();
  }
}

async function showStaged(data, message) {
  state.staged = data;
  $("stagedId").textContent = data.staged_id;
  $("stagedMeta").textContent =
    `节点 ${data.node || ""} · P${state.role} · ${fmt(data.count)} 条 · ` +
    `摘要 ${data.digest || "—"} · 密文上传 · ${data.expires_in ? `${Math.round(data.expires_in / 60)} 分钟内有效` : ""}` +
    ` · ${data.upload?.alg || state.envelopeAlg || "密文上传"}`;
  $("stagedBox").classList.remove("hidden");
  setStatus($("stageStatus"), message, "ok");
  await copyStaged(true);
}

async function loadEnvelopeFile(file) {
  state.pack = null;
  $("importBtn").disabled = true;
  $("envelopePreview").classList.add("hidden");
  if (!file) {
    setStatus($("importStatus"), "等待选择 envelope.json。");
    return;
  }
  try {
    const data = JSON.parse(await file.text());
    if (!data || typeof data !== "object" || !data.envelope || typeof data.envelope !== "object") {
      throw new Error("不是有效的密文包：缺少 envelope 字段");
    }
    const role = Number(data.role);
    if (![0, 1, 2].includes(role)) throw new Error("密文包的 role 必须是 P0/P1/P2");
    state.pack = data;
    const lines = [
      `密文包：${file.name}`,
      `角色：P${role} · 场景：${data.scenario || "未标注"} · 条数：${fmt(data.count || "—")}`,
      `摘要：${data.digest || "—"}`,
      `公钥指纹：${data.public_key_fingerprint || "未标注"}`,
      "文件只包含密文信封；导入后节点才会解封并暂存本角色哈希。",
    ];
    $("envelopePreview").textContent = lines.join("\n");
    $("envelopePreview").classList.remove("hidden");
    $("importBtn").disabled = role !== state.role;
    if (role !== state.role) {
      setStatus($("importStatus"), `该密文包属于 P${role}，当前页面是 P${state.role}；请切换角色或换文件。`, "warn");
    } else {
      setStatus($("importStatus"), `已读取 P${role} 密文包，点击“导入密文包”提交到本节点。`, "ok");
    }
  } catch (error) {
    setStatus($("importStatus"), `密文包读取失败：${error.message}`, "bad");
  }
}

async function importEnvelope() {
  const pack = state.pack;
  if (!pack) return;
  const role = Number(pack.role);
  if (role !== state.role) {
    setStatus($("importStatus"), `密文包是 P${role}，当前页面是 P${state.role}；请切换角色。`, "bad");
    return;
  }
  const button = $("importBtn");
  button.disabled = true;
  setStatus($("importStatus"), "正在把密文包提交到本节点；节点只解封本角色哈希…");
  try {
    const response = await fetch("/api/node/stage", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        role,
        envelope: pack.envelope,
        scenario: pack.scenario || state.scenario,
        ttl: Number(pack.ttl) || 1800,
      }),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
    setStatus($("importStatus"), `密文包已导入；节点暂存 ${fmt(data.count)} 条本角色哈希。`, "ok");
    state.pack = null;
    $("envelopeFile").value = "";
    await showStaged(data, `密文包已导入并暂存 ${fmt(data.count)} 条本方哈希；控制台会自动发现 staged_id。`);
  } catch (error) {
    setStatus($("importStatus"), `密文包导入失败：${error.message}`, "bad");
  } finally {
    button.disabled = !state.pack || Number(state.pack.role) !== state.role;
  }
}

async function writeClipboard(text) {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch (_) { /* fall back below */ }
  try {
    const area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    const ok = document.execCommand("copy");
    area.remove();
    return ok;
  } catch (_) {
    return false;
  }
}

async function copyStaged(auto = false) {
  const value = state.staged ? state.staged.staged_id : "";
  if (!value) return;
  const ok = await writeClipboard(value);
  if (auto) {
    $("stagedAuto").textContent = ok
      ? "已自动复制，可直接粘贴到控制台。"
      : "浏览器未允许自动复制，请点击下面的按钮。";
    if (ok) toast("staged_id 已自动复制");
    return;
  }
  toast(ok ? "staged_id 已复制，发给控制台即可" : `复制失败，请手动复制：${value}`);
}

async function copyPageLink() {
  const ok = await writeClipboard(location.href);
  toast(ok ? "本页链接已复制，可发给参与方" : `复制失败，请手动复制：${location.href}`);
}

async function copyParticipantLink() {
  const url = participantLink();
  const ok = await writeClipboard(url);
  toast(ok ? "参与方一键上传链接已复制" : `复制失败，请手动复制：${url}`);
}

async function usePaste() {
  const text = $("pasteArea").value;
  if (!text.trim()) {
    setStatus($("stageStatus"), "粘贴区是空的，请先粘贴元素。", "warn");
    return;
  }
  try {
    await loadText(text, "pasted.txt");
  } catch (error) {
    $("nodePreview").textContent = error.message;
    setStatus($("stageStatus"), `读取失败：${error.message}`, "bad");
    renderCrypto();
  }
}

async function useSampleAndStage() {
  const button = $("sampleStageBtn");
  button.disabled = true;
  setStatus($("stageStatus"), "正在下载本角色样例并在浏览器本地处理…");
  try {
    const response = await fetch($("sampleLink").href, { cache: "no-store" });
    if (!response.ok) throw new Error(`样例下载失败：HTTP ${response.status}`);
    const text = await response.text();
    const name = `${state.scenario || "med"}_${sampleLetter(state.role)}.txt`;
    await loadText(text, name, { autoStage: true });
    $("pasteArea").value = text;
  } catch (error) {
    setStatus($("stageStatus"), `样例上传失败：${error.message}`, "bad");
  } finally {
    button.disabled = false;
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

function clearInputs() {
  state.loadSeq += 1;
  state.raw = null;
  state.table = null;
  state.file = null;
  $("nodeFile").value = "";
  $("pasteArea").value = "";
  $("columnField").classList.add("hidden");
  $("columnSelect").innerHTML = "";
  $("skipHeader").checked = false;
  $("nodePreview").textContent = "文件只在浏览器内存中读取；不会上传明文。";
  setStatus($("stageStatus"), "等待拖入文件、选择文件或粘贴内容。");
  state.pack = null;
  $("envelopeFile").value = "";
  $("importBtn").disabled = true;
  $("envelopePreview").classList.add("hidden");
  setStatus($("importStatus"), "等待选择 envelope.json。");
  resetStage();
  renderCrypto();
}

function setUploadMode(mode) {
  const offline = mode === "offline";
  $("browserPane").classList.toggle("hidden", offline);
  $("offlinePane").classList.toggle("hidden", !offline);
  $("modeBrowserBtn").classList.toggle("active", !offline);
  $("modeOfflineBtn").classList.toggle("active", offline);
  $("modeBrowserBtn").setAttribute("aria-selected", String(!offline));
  $("modeOfflineBtn").setAttribute("aria-selected", String(offline));
}

async function boot() {
  $("roleSelect").addEventListener("change", (event) => {
    state.role = Number(event.target.value);
    updateSampleLink();
    updateParticipantLink();
    renderCrypto();
    clearInputs();
  });
  $("modeBrowserBtn").addEventListener("click", () => setUploadMode("browser"));
  $("modeOfflineBtn").addEventListener("click", () => setUploadMode("offline"));
  $("nodeFile").addEventListener("change", (event) => loadFile(event.target.files && event.target.files[0]));
  $("envelopeFile").addEventListener("change", (event) =>
    loadEnvelopeFile(event.target.files && event.target.files[0])
  );
  $("importBtn").addEventListener("click", importEnvelope);
  $("stageBtn").addEventListener("click", stage);
  $("clearBtn").addEventListener("click", clearInputs);
  $("copyBtn").addEventListener("click", () => copyStaged(false));
  $("pasteBtn").addEventListener("click", usePaste);
  $("sampleStageBtn").addEventListener("click", useSampleAndStage);
  $("copyPageBtn").addEventListener("click", copyPageLink);
  $("copyParticipantBtn").addEventListener("click", copyParticipantLink);
  $("columnSelect").addEventListener("change", rebuildFromRaw);
  $("skipHeader").addEventListener("change", rebuildFromRaw);
  $("pasteArea").addEventListener("keydown", (event) => {
    if ((event.ctrlKey || event.metaKey) && event.key === "Enter") {
      event.preventDefault();
      usePaste();
    }
  });
  const dropZone = $("dropZone");
  ["dragenter", "dragover"].forEach((name) => {
    dropZone.addEventListener(name, (event) => {
      event.preventDefault();
      dropZone.classList.add("drag");
    });
  });
  ["dragleave", "dragend"].forEach((name) => {
    dropZone.addEventListener(name, () => dropZone.classList.remove("drag"));
  });
  dropZone.addEventListener("drop", (event) => {
    event.preventDefault();
    dropZone.classList.remove("drag");
    const file = event.dataTransfer && event.dataTransfer.files && event.dataTransfer.files[0];
    if (file) loadFile(file);
  });
  const envelopeDrop = $("envelopeDrop");
  if (envelopeDrop) {
    ["dragenter", "dragover"].forEach((name) => {
      envelopeDrop.addEventListener(name, (event) => {
        event.preventDefault();
        envelopeDrop.classList.add("drag");
      });
    });
    ["dragleave", "dragend"].forEach((name) => {
      envelopeDrop.addEventListener(name, () => envelopeDrop.classList.remove("drag"));
    });
    envelopeDrop.addEventListener("drop", (event) => {
      event.preventDefault();
      envelopeDrop.classList.remove("drag");
      const file = event.dataTransfer && event.dataTransfer.files && event.dataTransfer.files[0];
      if (file) loadEnvelopeFile(file);
    });
  }
  $("queryResultBtn").addEventListener("click", queryResult);
  $("runIdInput").addEventListener("keydown", (event) => {
    if (event.key === "Enter") queryResult();
  });
  const requestedRun = new URLSearchParams(location.search).get("run_id");
  if (requestedRun) $("runIdInput").value = requestedRun;
  const requestedScenario = new URLSearchParams(location.search).get("scenario");
  if (requestedScenario) state.scenario = requestedScenario;
  const requestedUpload = new URLSearchParams(location.search).get("upload");
  setUploadMode(requestedUpload === "offline" ? "offline" : "browser");
  updateSampleLink();
  updateParticipantLink();
  try {
    const response = await fetch("/api/node/status", { cache: "no-store" });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
    state.status = data;
    state.maxItems = Number(data.max_items_per_party || 1048576);
    state.resultExport = data.result_export !== false;
    applyRoles();
    renderFacts();
    await loadPublicKey();
  } catch (error) {
    setStatus($("nodeBanner"), `读取节点状态失败：${error.message}`, "bad");
  }
}

boot();

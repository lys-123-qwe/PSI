(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const ROLE_LABEL = {
    alice: { name: "Alice", desc: "数据方 A（接收方）", chip: "Alice · 数据方 A（接收方）" },
    bob: { name: "Bob", desc: "数据方 B（发起方）", chip: "Bob · 数据方 B（发起方）" },
  };
  const MAX_ITEMS = 1 << 20;

  const state = {
    role: "alice",
    node: null,
    fileText: "",
    fileLabel: "",
    staged: null,
    busy: false,
  };

  function parseRole() {
    const value = (new URLSearchParams(location.search).get("role") || "alice").toLowerCase();
    return value === "bob" ? "bob" : "alice";
  }

  function normalizeLines(text) {
    const out = [];
    const seen = new Set();
    for (const raw of String(text || "").split(/\r?\n/)) {
      const item = raw.trim();
      if (!item || item.startsWith("#")) continue;
      if (seen.has(item)) continue;
      seen.add(item);
      out.push(item);
      if (out.length > MAX_ITEMS) break;
    }
    return out;
  }

  function detectMode(lines) {
    const chosen = $("modeSelect").value;
    if (chosen !== "auto") return chosen;
    const allInts = lines.length > 0 && lines.every((item) => /^(0|[1-9][0-9]{0,9})$/.test(item) && Number(item) <= 0xffffffff);
    return allInts ? "raw" : "sha256_u32";
  }

  function currentText() {
    return state.fileText || $("nodeText").value || "";
  }

  function renderPreview() {
    const lines = normalizeLines(currentText());
    const mode = detectMode(lines);
    const modeText = mode === "raw" ? "整数原值" : "SHA-256 → 32 bit";
    const head = lines.slice(0, 8).map((item) => "  " + item).join("\n");
    const more = lines.length > 8 ? `\n  … 其余 ${lines.length - 8} 条` : "";
    $("preview").textContent = lines.length
      ? `去重后 ${lines.length.toLocaleString()} 条 · 编码：${modeText}\n${head}${more}`
      : "文件只在当前浏览器里读取；不会上传到调度台。";
    $("stageBtn").disabled = state.busy || lines.length === 0;
    if (lines.length > MAX_ITEMS) {
      $("stageStatus").className = "node-status bad";
      $("stageStatus").textContent = `单方最多 ${MAX_ITEMS.toLocaleString()} 条；请先抽样。`;
      $("stageBtn").disabled = true;
    }
  }

  function status(text, kind) {
    const box = $("stageStatus");
    box.className = "node-status" + (kind ? " " + kind : "");
    box.innerHTML = text;
  }

  async function loadNode() {
    try {
      const response = await fetch("/api/psi2p", { cache: "no-store" });
      const data = await response.json();
      state.node = data.node || {};
      const binary = data.binary || {};
      $("nodeChip").innerHTML = `本节点 <b>${escapeHtml(state.node.name || "unknown")}</b>`;
      if (binary.available) {
        $("nodeBanner").className = "node-status ok";
        $("nodeBanner").textContent = `本节点就绪：${state.node.name} · 两方 PSI 二进制可用（${binary.path}）`;
      } else {
        $("nodeBanner").className = "node-status warn";
        $("nodeBanner").textContent = `本节点在线，但两方 PSI 二进制未就绪：${binary.hint || binary.path || "未找到 alice"}`;
      }
    } catch (error) {
      $("nodeBanner").className = "node-status bad";
      $("nodeBanner").textContent = "读取本节点状态失败：" + error.message;
    }
  }

  function escapeHtml(value) {
    return String(value).replace(/[&<>"']/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]));
  }

  async function stage() {
    if (state.busy) return;
    const text = currentText();
    const lines = normalizeLines(text);
    if (!lines.length) {
      status("请先选择文件或粘贴内容。", "bad");
      return;
    }
    if (lines.length > MAX_ITEMS) {
      status(`单方最多 ${MAX_ITEMS.toLocaleString()} 条；请先抽样。`, "bad");
      return;
    }
    state.busy = true;
    $("stageBtn").disabled = true;
    status(`正在写入本节点…（${lines.length.toLocaleString()} 条）`);
    try {
      const response = await fetch("/api/psi2p/node/stage", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          role: state.role,
          text,
          mode: detectMode(lines),
          label: state.fileLabel || "pasted",
        }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
      state.staged = data;
      $("stagedId").textContent = data.stage_id;
      $("stagedMeta").textContent = `角色 ${data.role} · ${Number(data.count).toLocaleString()} 条 · 节点 ${data.node} · 30 分钟内有效，运行后立即删除`;
      $("stagedBox").classList.remove("hidden");
      status("已写入本节点。把 stage_id 交给调度台；计算结束后本节点会自动删除暂存。", "ok");
    } catch (error) {
      status("上传失败：" + error.message, "bad");
    } finally {
      state.busy = false;
      renderPreview();
    }
  }

  async function discard() {
    if (!state.staged) return;
    try {
      const response = await fetch("/api/psi2p/node/discard", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ stage_id: state.staged.stage_id }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
      state.staged = null;
      $("stagedBox").classList.add("hidden");
      status("暂存已销毁；需要重跑请重新上传。", "ok");
    } catch (error) {
      status("销毁失败：" + error.message, "bad");
    }
  }

  async function copyText(text) {
    // navigator.clipboard only exists in a secure context; the demo is often
    // opened over plain http on a lab IP, so keep an execCommand fallback.
    if (navigator.clipboard && window.isSecureContext) {
      try {
        await navigator.clipboard.writeText(text);
        return true;
      } catch (_) {
        /* fall through */
      }
    }
    const area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.top = "-1000px";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    area.setSelectionRange(0, text.length);
    let ok = false;
    try {
      ok = document.execCommand("copy");
    } catch (_) {
      ok = false;
    }
    document.body.removeChild(area);
    return ok;
  }

  function selectStagedId() {
    const node = $("stagedId");
    if (!node || !node.textContent || node.textContent === "—") return;
    const range = document.createRange();
    range.selectNodeContents(node);
    const selection = window.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
  }

  async function copyId() {
    if (!state.staged) return;
    const value = state.staged.stage_id;
    const ok = await copyText(value);
    const button = $("copyBtn");
    if (ok) {
      status("stage_id 已复制。", "ok");
      if (button) {
        const label = button.textContent;
        button.textContent = "已复制 ✓";
        button.disabled = true;
        setTimeout(() => {
          button.textContent = label;
          button.disabled = false;
        }, 1500);
      }
      return;
    }
    selectStagedId();
    status("浏览器不允许自动复制，已帮你全选，按 Ctrl+C 即可。", "warn");
  }

  function fillSample() {
    const base = state.role === "alice" ? 100000 : 100050;
    $("nodeText").value = Array.from({ length: 100 }, (_, index) => String(base + index)).join("\n");
    state.fileText = "";
    state.fileLabel = "";
    renderPreview();
  }

  function clearAll() {
    state.fileText = "";
    state.fileLabel = "";
    $("nodeText").value = "";
    $("nodeFile").value = "";
    $("stagedBox").classList.add("hidden");
    state.staged = null;
    status("已清空。");
    renderPreview();
  }

  function onFile(event) {
    const file = event.target.files && event.target.files[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {
      state.fileText = String(reader.result || "");
      state.fileLabel = file.name;
      $("nodeText").value = "";
      renderPreview();
      status(`已读取 ${file.name}（${(file.size / 1024).toFixed(1)} KB）。点击上传后才会写入本节点。`);
    };
    reader.onerror = () => status("读取文件失败。", "bad");
    reader.readAsText(file, "utf-8");
  }

  function init() {
    state.role = parseRole();
    const label = ROLE_LABEL[state.role];
    $("roleChip").className = "role-chip" + (state.role === "bob" ? " bob" : "");
    $("roleChip").innerHTML = `<b>${label.name}</b> · ${label.desc}`;
    document.title = `PSI Lab · 两方求交 · ${label.name} 上传`;
    $("sampleBtn").addEventListener("click", fillSample);
    $("clearBtn").addEventListener("click", clearAll);
    $("stageBtn").addEventListener("click", stage);
    $("copyBtn").addEventListener("click", copyId);
    $("stagedId").addEventListener("click", selectStagedId);
    $("discardBtn").addEventListener("click", discard);
    $("nodeFile").addEventListener("change", onFile);
    $("nodeText").addEventListener("input", () => {
      state.fileText = "";
      state.fileLabel = "";
      renderPreview();
    });
    $("modeSelect").addEventListener("change", renderPreview);
    renderPreview();
    loadNode();
  }

  init();
})();

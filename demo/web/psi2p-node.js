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
    pubkey: null,
    pubkeyError: "",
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
      : "文件只在当前浏览器里读取；上传前会先用节点公钥加密。";
    $("stageBtn").disabled = state.remoteUploadRequired || state.busy || lines.length === 0;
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

  function renderUploadFact() {
    const box = $("uploadFact");
    if (!box) return;
    if (!window.isSecureContext || window.location.protocol !== "https:") {
      box.innerHTML = "<b>上传通道</b><br>当前不是 HTTPS，浏览器端加密不可用。请改用节点的 HTTPS 地址打开本页。";
      return;
    }
    if (!window.PsiEnvelope || !window.PsiEnvelope.ready()) {
      box.innerHTML = "<b>上传通道</b><br>浏览器没有可用的 WebCrypto，无法完成信封加密。请换用较新的 Chrome / Edge。";
      return;
    }
    if (!state.pubkey) {
      box.innerHTML = "<b>上传通道</b><br>HTTPS（TLS）已启用；正在读取节点上传公钥…";
      return;
    }
    const fingerprint = String(state.pubkey.fingerprint || "").slice(0, 16);
    box.innerHTML = `<b>上传通道</b><br>HTTPS（TLS）+ 应用层信封加密：浏览器生成一次性 AES-256 密钥与 HMAC 密钥，正文用 AES-256-CTR 加密并做 HMAC-SHA256 完整性校验，密钥用节点公钥 RSA-OAEP 封装；节点收到的是密文。公钥指纹 ${fingerprint}…`;
  }

  async function loadPubkey() {
    try {
      const response = await fetch("/api/psi2p/node/pubkey", { cache: "no-store" });
      const data = await response.json();
      if (!response.ok || !data.key) throw new Error(data.error || `HTTP ${response.status}`);
      state.pubkey = data;
      state.pubkeyError = "";
    } catch (error) {
      state.pubkey = null;
      state.pubkeyError = error.message;
    }
    renderUploadFact();
    renderPreview();
  }

  async function loadNode() {
    try {
      const response = await fetch("/api/psi2p", { cache: "no-store" });
      const data = await response.json();
      state.node = data.node || {};
      const binary = data.binary || {};
      if (!binary.available) {
        try {
          const probe = await fetch(`/api/psi2p/probe?role=${state.role}`, { cache: "no-store" });
          const target = await probe.json();
          const url = new URL(target.url);
          if (probe.ok && target.ok && target.binary && url.protocol === "https:" &&
              url.origin !== window.location.origin) {
            url.pathname = "/psi2p/node";
            url.search = new URLSearchParams({ role: state.role }).toString();
            const link = document.createElement("a");
            link.href = url.href;
            link.textContent = `打开 ${ROLE_LABEL[state.role].name} 的 HTTPS 上传页`;
            const banner = $("nodeBanner");
            banner.className = "node-status warn";
            state.remoteUploadRequired = true;
            banner.replaceChildren("当前页面由调度台提供，请在对应节点上传文件。 ", link);
            $("stageBtn").disabled = true;
            return;
          }
        } catch (_) {
          // Keep the local node diagnostics if the configured node cannot be reached.
        }
      }
      const tls = data.tls || {};
      const tlsLine = tls.enabled
        ? `\n节点间链路：TLS 1.2+ · 证书指纹 ${String(tls.fingerprint || "").slice(0, 16)}…（执行时与对端互相固定校验）`
        : `\n节点间链路未加密：${tls.reason || "未生成节点证书"}`;
      const uploadFact = $("uploadFact");
      if (uploadFact) renderUploadFact();
      $("nodeChip").innerHTML = `本节点 <b>${escapeHtml(state.node.name || "unknown")}</b>`;
      if (binary.available) {
        $("nodeBanner").className = "node-status " + (tls.enabled ? "ok" : "warn");
        $("nodeBanner").textContent = `本节点就绪：${state.node.name} · 两方 PSI 二进制可用（${binary.path}）` + tlsLine;
      } else {
        $("nodeBanner").className = "node-status warn";
        $("nodeBanner").textContent = `本节点在线，但两方 PSI 二进制未就绪：${binary.hint || binary.path || "未找到 alice"}` + tlsLine;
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
    if (state.remoteUploadRequired || state.busy) return;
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
    if (!window.PsiEnvelope || !window.PsiEnvelope.ready()) {
      status("当前页面无法在浏览器端加密。请用 HTTPS 地址打开本页（或 localhost）后重试。", "bad");
      return;
    }
    if (!state.pubkey) await loadPubkey();
    if (!state.pubkey) {
      status("节点上传公钥不可用：" + (state.pubkeyError || "未知原因"), "bad");
      return;
    }
    state.busy = true;
    $("stageBtn").disabled = true;
    status(`正在本机加密并上传…（${lines.length.toLocaleString()} 条）`);
    try {
      const envelope = await window.PsiEnvelope.seal(text, state.role, state.pubkey.key);
      const response = await fetch("/api/psi2p/node/stage", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          role: state.role,
          envelope,
          mode: detectMode(lines),
          label: state.fileLabel || "pasted",
        }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
      state.staged = data;
      $("stagedId").textContent = data.stage_id;
      $("stagedMeta").textContent = `角色 ${data.role} · ${Number(data.count).toLocaleString()} 条 · 节点 ${data.node} · 信封加密 ${data.encrypted ? "已启用" : "未启用"} · 30 分钟内有效，运行后立即删除`;
      $("stagedBox").classList.remove("hidden");
      status("已在本机用 AES-256-CTR + HMAC-SHA256 加密后上传；节点收到密文，校验完整性后才解密，并只把 32 位哈希写入暂存。把 stage_id 交给调度台；计算结束后本节点会自动删除暂存。", "ok");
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
    loadPubkey();
    loadNode();
  }

  init();
})();

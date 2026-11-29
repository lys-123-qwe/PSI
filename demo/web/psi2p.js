(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const state = {
    config: null,
    nodes: { alice: null, bob: null },
    staged: { alice: null, bob: null },
    result: null,
    busy: false,
    timer: null,
    startedAt: 0,
  };

  const esc = (value) => String(value == null ? "" : value).replace(/[&<>"']/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]));

  function banner(text, kind) {
    const box = $("runBanner");
    box.className = "banner" + (kind ? " " + kind : "");
    box.innerHTML = text;
  }

  function sampleBanner(text, kind) {
    const box = $("sampleBanner");
    box.className = "banner" + (kind ? " " + kind : "");
    box.innerHTML = text;
  }

  async function probe(role, url) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 8000);
    try {
      const response = await fetch(url.replace(/\/$/, "") + "/api/psi2p", { cache: "no-store", signal: controller.signal });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const data = await response.json();
      return {
        ok: true,
        url,
        node: (data.node && data.node.name) || "unknown",
        binary: !!(data.binary && data.binary.available),
        path: (data.binary && data.binary.path) || "",
      };
    } catch (error) {
      return { ok: false, url, error: error.name === "AbortError" ? "超时" : error.message };
    } finally {
      clearTimeout(timer);
    }
  }

  async function loadConfig() {
    const response = await fetch("/api/psi2p/config", { cache: "no-store" });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    state.config = await response.json();
    $("port").value = state.config.port || 19100;
    $("threads").value = state.config.threads || 8;
  }

  async function refreshNodes() {
    for (const role of ["alice", "bob"]) {
      const dot = $(role === "alice" ? "dotAlice" : "dotBob");
      const meta = $(role === "alice" ? "metaAlice" : "metaBob");
      dot.className = "dot";
      meta.textContent = "正在探测 " + role + " 节点…";
    }
    if (!state.config) await loadConfig();
    const alice = await probe("alice", state.config.alice.url);
    const bob = await probe("bob", state.config.bob.url);
    state.nodes.alice = alice;
    state.nodes.bob = bob;
    renderNode("alice", alice);
    renderNode("bob", bob);
    updateRunBtn();
  }

  function renderNode(role, info) {
    const dot = $(role === "alice" ? "dotAlice" : "dotBob");
    const meta = $(role === "alice" ? "metaAlice" : "metaBob");
    const link = $(role === "alice" ? "linkAlice" : "linkBob");
    if (!info) return;
    dot.className = "dot " + (info.ok ? "ok" : "bad");
    if (info.ok) {
      meta.innerHTML = `节点 <b>${esc(info.node)}</b> · ${esc(info.url)}<br />两方 PSI 二进制：${info.binary ? "就绪" : "未就绪"}`;
      link.href = info.url.replace(/\/$/, "") + `/psi2p/node?role=${role}`;
      link.textContent = `打开 ${role === "alice" ? "Alice" : "Bob"} 上传页 →`;
    } else {
      meta.innerHTML = `${esc(info.url)}<br /><span style="color:var(--red)">不可达：${esc(info.error)}</span>`;
    }
  }

  function updateRunBtn() {
    const ready = state.nodes.alice && state.nodes.alice.ok && state.nodes.bob && state.nodes.bob.ok;
    $("runBtn").disabled = state.busy || !ready || !state.staged.alice || !state.staged.bob;
  }

  function setCheck(role, text, kind) {
    const box = $(role === "alice" ? "checkAlice" : "checkBob");
    box.className = "check" + (kind ? " " + kind : "");
    box.innerHTML = text;
  }

  async function verifyStage(role) {
    const input = $(role === "alice" ? "stageAlice" : "stageBob");
    const id = input.value.trim();
    state.staged[role] = null;
    updateRunBtn();
    if (!id) {
      setCheck(role, "等待填写。");
      return;
    }
    if (!/^[A-Za-z0-9_.-]{1,80}$/.test(id)) {
      setCheck(role, "stage_id 格式不对。", "bad");
      return;
    }
    const node = state.nodes[role];
    if (!node || !node.ok) {
      setCheck(role, "对应节点不可达，无法核对。", "bad");
      return;
    }
    setCheck(role, "正在向节点核对…");
    try {
      const response = await fetch(node.url.replace(/\/$/, "") + "/api/psi2p/node/staged?id=" + encodeURIComponent(id), { cache: "no-store" });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
      if (data.role !== role) throw new Error(`这个 stage_id 属于 ${data.role}，不能填在 ${role} 这里`);
      state.staged[role] = data;
      setCheck(role, `有效：${Number(data.count).toLocaleString()} 条 · 节点 ${esc(data.node)} · 30 分钟内有效，运行后立即删除`, "ok");
    } catch (error) {
      setCheck(role, "核对失败：" + esc(error.message) + "（每个 stage_id 运行一次后即失效）", "bad");
    } finally {
      updateRunBtn();
    }
  }

  function startTimer() {
    state.startedAt = performance.now();
    clearInterval(state.timer);
    state.timer = setInterval(() => {
      const elapsed = (performance.now() - state.startedAt) / 1000;
      banner(`<span class="spin"></span>正在运行两方协议… ${elapsed.toFixed(1)}s（两节点建立 P2P 通道并交换密码学消息）`);
    }, 100);
  }

  function stopTimer() {
    clearInterval(state.timer);
    state.timer = null;
  }

  async function run() {
    if (state.busy) return;
    if (!state.staged.alice || !state.staged.bob) {
      banner("需要先核对双方 stage_id。", "warn");
      return;
    }
    const port = Number($("port").value || 0);
    const threads = Number($("threads").value || 0);
    if (!(port >= 1 && port <= 65535)) {
      banner("端口必须在 1..65535。", "bad");
      return;
    }
    state.busy = true;
    updateRunBtn();
    $("resultPanel").classList.add("hidden");
    startTimer();
    try {
      const response = await fetch("/api/psi2p/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          alice_url: state.config.alice.url,
          bob_url: state.config.bob.url,
          alice_stage: state.staged.alice.stage_id,
          bob_stage: state.staged.bob.stage_id,
          transport: $("transport").value,
          port,
          threads,
        }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
      state.result = data;
      renderResult(data);
      if (data.ok) {
        banner("两方求交完成；两个节点已删除各自的暂存文件。", "ok");
      } else {
        banner("运行未完成：" + esc(data.error || "未知错误"), "bad");
      }
    } catch (error) {
      banner("运行失败：" + esc(error.message), "bad");
    } finally {
      stopTimer();
      state.busy = false;
      updateRunBtn();
    }
  }

  function renderResult(data) {
    $("resultPanel").classList.remove("hidden");
    $("resultBig").textContent = data.ok ? Number(data.intersection).toLocaleString() : "—";
    const cleanup = data.cleanup || {};
    $("resultSub").textContent = data.ok
      ? `Alice ${Number(data.input_a).toLocaleString()} 条 · Bob ${Number(data.input_b).toLocaleString()} 条 · 精确 PSI（无门限）`
      : (data.error || "运行失败");
    const cells = [
      ["协议", data.protocol || "BlazingFastPSI"],
      ["传输", data.transport === "relay" ? "盲中继" : "P2P 直连"],
      ["调度台总耗时", `${Number(data.elapsed_s || 0).toFixed(2)}s`],
      ["Alice 节点", `${stateText(data.alice && data.alice.state)} · ${data.alice && data.alice.elapsed_s != null ? Number(data.alice.elapsed_s).toFixed(2) + "s" : "—"}`],
      ["Bob 节点", `${stateText(data.bob && data.bob.state)} · ${data.bob && data.bob.elapsed_s != null ? Number(data.bob.elapsed_s).toFixed(2) + "s" : "—"}`],
      ["暂存清理", (cleanup.alice_staged_cleared && cleanup.bob_staged_cleared) ? "两节点已删除" : "待确认"],
    ];
    $("metricGrid").innerHTML = cells.map(([label, value]) =>
      `<div class="metric"><span>${esc(label)}</span><b>${esc(value)}</b></div>`).join("");
    const privacy = data.privacy || {};
    const received = Array.isArray(privacy.control_plane_received) ? privacy.control_plane_received : [];
    $("privacyList").innerHTML = [
      `<li><b>收到</b>：${received.map(esc).join("、") || "stage_id / 状态 / 交集基数"}</li>`,
      `<li><b>没有收到</b>：任何一方的文件、元素或明文哈希（控制面是否收到集合：${privacy.control_plane_received_sets ? "是" : "否"}）</li>`,
      `<li><b>中继</b>：${data.transport === "relay" ? `只转发字节，不解析（inspected=${privacy.relay_plaintext_inspected}，logged=${privacy.relay_payload_logged}）` : "未使用"}</li>`,
      `<li><b>暂存</b>：协议进程退出后，各节点删除自己的暂存文件（本页不保留任何输入）</li>`,
    ].join("");
  }

  function stateText(value) {
    return { completed: "完成", failed: "失败", running: "运行中", starting: "启动中" }[value] || "—";
  }

  async function stageSample(role, text) {
    const node = state.nodes[role];
    const response = await fetch(node.url.replace(/\/$/, "") + "/api/psi2p/node/stage", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ role, text, mode: "raw", label: "console-sample" }),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
    return data;
  }

  async function loadSample() {
    if (state.busy) return;
    if (!state.nodes.alice || !state.nodes.alice.ok || !state.nodes.bob || !state.nodes.bob.ok) {
      sampleBanner("两台节点都要在线才能生成样例。", "bad");
      return;
    }
    state.busy = true;
    $("sampleBtn").disabled = true;
    sampleBanner("正在分别写入两个节点…");
    try {
      const aliceText = Array.from({ length: 100 }, (_, i) => String(100000 + i)).join("\n");
      const bobText = Array.from({ length: 100 }, (_, i) => String(100050 + i)).join("\n");
      const a = await stageSample("alice", aliceText);
      const b = await stageSample("bob", bobText);
      $("stageAlice").value = a.stage_id;
      $("stageBob").value = b.stage_id;
      await Promise.all([verifyStage("alice"), verifyStage("bob")]);
      sampleBanner("样例已分别写入 Alice / Bob 节点，stage_id 已填入。现在点“开始两方求交”。", "ok");
    } catch (error) {
      sampleBanner("生成样例失败：" + esc(error.message), "bad");
    } finally {
      state.busy = false;
      $("sampleBtn").disabled = false;
      updateRunBtn();
    }
  }

  function conclusionText() {
    const data = state.result;
    if (!data) return "还没有运行结果。";
    return [
      "两方隐私求交（BlazingFastPSI，精确 PSI）",
      `结果：交集基数 ${data.intersection}（Alice ${data.input_a} 条，Bob ${data.input_b} 条）`,
      `传输：${data.transport === "relay" ? "盲中继" : "P2P 直连"}；调度台总耗时 ${Number(data.elapsed_s || 0).toFixed(2)}s`,
      `隐私边界：调度台只收到 stage_id、条数、状态和交集基数；未收到任何一方的集合或明文哈希。`,
      `暂存清理：${data.cleanup && data.cleanup.alice_staged_cleared && data.cleanup.bob_staged_cleared ? "两节点均已删除" : "见节点状态"}`,
      "说明：两方精确 PSI 不返回交集元素，也没有门限 k；门限演示见三方 Qin-3 版本。",
    ].join("\n");
  }

  async function copyConclusion() {
    try {
      await navigator.clipboard.writeText(conclusionText());
      banner("结论已复制。", "ok");
    } catch (_) {
      banner("复制失败，请手动选择结果文字。", "bad");
    }
  }

  function exportJson() {
    if (!state.result) return;
    const blob = new Blob([JSON.stringify(state.result, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = `psi2p-result-${Date.now()}.json`;
    anchor.click();
    setTimeout(() => URL.revokeObjectURL(url), 2000);
  }

  function resetForRerun() {
    state.result = null;
    state.staged.alice = null;
    state.staged.bob = null;
    $("stageAlice").value = "";
    $("stageBob").value = "";
    setCheck("alice", "上一轮的 stage_id 已被使用并销毁，请重新上传。", "bad");
    setCheck("bob", "上一轮的 stage_id 已被使用并销毁，请重新上传。", "bad");
    $("resultPanel").classList.add("hidden");
    $("resultBig").textContent = "—";
    banner("请两位参与方重新在各自上传页提交数据。", "warn");
    updateRunBtn();
  }

  function init() {
    let timer = null;
    for (const role of ["alice", "bob"]) {
      const input = $(role === "alice" ? "stageAlice" : "stageBob");
      input.addEventListener("input", () => {
        clearTimeout(timer);
        timer = setTimeout(() => verifyStage(role), 450);
      });
      input.addEventListener("blur", () => verifyStage(role));
    }
    $("runBtn").addEventListener("click", run);
    $("recheckBtn").addEventListener("click", refreshNodes);
    $("sampleBtn").addEventListener("click", loadSample);
    $("copyBtn").addEventListener("click", copyConclusion);
    $("exportBtn").addEventListener("click", exportJson);
    $("againBtn").addEventListener("click", resetForRerun);
    $("transport").addEventListener("change", () => {
      banner($("transport").value === "relay"
        ? "盲中继模式：协议字节只经过中继转发，不解析、不落盘。"
        : "P2P 直连：Bob 节点直接连接 Alice 节点的协议端口。");
    });
    loadConfig().then(refreshNodes).catch((error) => {
      banner("读取两方配置失败：" + esc(error.message), "bad");
    });
  }

  init();
})();

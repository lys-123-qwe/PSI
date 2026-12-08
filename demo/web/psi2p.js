(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const state = {
    config: null,
    nodes: { alice: null, bob: null },
    staged: { alice: null, bob: null },
    autoStage: { alice: null, bob: null },
    consumed: new Set(),
    discovering: false,
    discoveryTimer: null,
    result: null,
    busy: false,
    timer: null,
    startedAt: 0,
  };

  const STAGE_AUTO_AGE = 1800;
  const DISCOVERY_INTERVAL = 2500;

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

  async function probe(role) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 8000);
    try {
      const response = await fetch("/api/psi2p/probe?role=" + encodeURIComponent(role), { cache: "no-store", signal: controller.signal });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const data = await response.json();
      if (!data.ok) return { ok: false, url: data.url || "", error: data.error || "节点不可达" };
      return data;
    } catch (error) {
      return { ok: false, url: "", error: error.name === "AbortError" ? "超时" : error.message };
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
    renderMpcCapabilities();
    syncGSEngine();
  }

  function renderMpcCapabilities() {
    const caps = (state.config && state.config.mpc) || {};
    const remote = Boolean(caps.remote);
    const select = $("gsProtocol");
    const hint = $("mpcCapability");
    const semi = select.querySelector('option[value="semi2k"]');
    const emulate = select.querySelector('option[value="emulate"]');
    const mpcOption = $("gsEngine").querySelector('option[value="mpc"]');
    const engineHint = $("gsEngineHint");
    if (semi) semi.disabled = !caps.semi2k;
    if (emulate) emulate.disabled = !caps.emulate;
    if (mpcOption) {
      mpcOption.disabled = !caps.available;
      mpcOption.textContent = caps.available
        ? (remote
          ? `MPC：官方 F-count-SPDZ.mpc（转发到 ${caps.remote_console || "远端"} 执行）`
          : "MPC：官方 F-count-SPDZ.mpc（变长桶，验证隐私链路）")
        : "MPC：官方 F-count-SPDZ.mpc（当前控制台未就绪）";
    }
    if (engineHint) {
      engineHint.className = "check " + (caps.available ? "ok" : "bad");
      engineHint.textContent = remote
        ? `本机没有 MP-SPDZ，但已连上远端控制台 ${caps.remote_console}：选 MPC 后 F-count 会在那台 Linux 上执行，本机只负责调度。`
        : (caps.available
          ? `MP-SPDZ 已就绪（${caps.protocol_default || "semi2k"}）：把 GS 引擎切到 MPC 即可跑 F-count 电路。`
          : `当前控制台没有 MP-SPDZ 二进制（找 ${caps.mp_spdz || "~/TPSST/MP-SPDZ"}/emulate.x 或 semi2k-party.x），所以下拉里只剩 SHA-256。要跑 MPC：打开 LYS 服务器上的 http://59.70.82.96:8787/psi2p，或在本机 WSL 里设置 PSI_MP_SPDZ。`);
    }
    if (!caps.available) {
      hint.className = "check bad";
      hint.textContent = caps.error || `MP-SPDZ 不可用：控制台所在机器 ${caps.mp_spdz || "~/TPSST/MP-SPDZ"} 下没有 emulate.x / semi2k-party.x。请把控制台跑在 Linux（或 WSL）上，并设置 PSI_MP_SPDZ。`;
      return;
    }
    hint.className = "check " + (caps.semi2k ? "ok" : "warn");
    hint.textContent = remote
      ? `远端 semi2k 已就绪（${caps.remote_console}，MP-SPDZ ${caps.mp_spdz || ""}）：MPC 请求会转发过去执行。`
      : (caps.semi2k
        ? `semi2k 已就绪（${caps.mp_spdz}）：可选真两方；F-count 使用官方 F-count-SPDZ.mpc 的变长桶结构。`
        : `只有 emulate.x（${caps.mp_spdz}）：当前只能单进程验证电路，不含网络；编译 semi2k-party.x 后可切换真两方。`);
  }

  function syncGSEngine() {
    const mpc = $("gsEngine").value === "mpc";
    $("gsProtocolField").classList.toggle("hidden", !mpc);
    refreshGsPlan();
  }

  let planTimer = null;

  function schedulePlan() {
    clearTimeout(planTimer);
    planTimer = setTimeout(refreshGsPlan, 250);
  }

  async function refreshGsPlan() {
    const box = $("thresholdCheck");
    const raw = $("threshold").value.trim();
    if (!/^\d+$/.test(raw) || Number(raw) < 1) {
      box.className = "check";
      box.textContent = "填写 k 后这里显示 ℓ、p、τ 和“保证通过 / 保证拒绝 / 模糊区”。";
      $("gsRoundsCheck").className = "check";
      $("gsRoundsCheck").textContent = "轮数只影响统计置信度，不改变门限 k 的含义。";
      return;
    }
    const engine = ($("gsEngine") && $("gsEngine").value) || "hash";
    const roundsRaw = $("gsRounds").value.trim();
    const query = new URLSearchParams({ k: raw, engine });
    if (/^\d+$/.test(roundsRaw)) query.set("rounds", roundsRaw);
    try {
      const response = await fetch("/api/psi2p/params?" + query.toString(), { cache: "no-store" });
      const plan = await response.json();
      if (!response.ok) throw new Error(plan.error || `HTTP ${response.status}`);
      const bands = plan.bands || {};
      const conf = plan.confidence || {};
      const pct = (value) => `${(Number(value) * 100).toFixed(1)}%`;
      const strict = Number(conf.false_accept_max) <= 0.05 && Number(conf.false_reject_max) <= 0.10;
      box.className = "check " + (strict ? "ok" : "warn");
      box.innerHTML =
        `ℓ=${plan.ell} · p=${plan.p} · τ=${plan.tau}/${plan.rounds}` +
        `<br />保证：交集 ≥ <b>${bands.accept_at_least}</b> 时高概率通过；交集 ≤ <b>${bands.reject_at_most}</b> 时高概率只回 ⊥。` +
        `<br /><span style="color:#e0a800">${bands.reject_at_most} &lt; 交集 &lt; ${bands.accept_at_least} 是论文的模糊区，通过或 ⊥ 都正常。</span>` +
        `<br />${plan.rounds} 轮时误拒上界 ≤ ${pct(conf.false_reject_max)}，误接受上界 ≤ ${pct(conf.false_accept_max)}。` +
        `<br /><span style="color:var(--muted,#8b9bb4)">演示建议：k 取实际交集的 1/2 以下（稳定通过）或 2 倍以上（稳定拒绝），不要贴在交集附近。</span>`;
      const n = Math.max(
        Number((state.staged.alice || {}).count || 0),
        Number((state.staged.bob || {}).count || 0),
      );
      if (engine === "mpc" && n > 0) {
        const ell = Number(plan.ell) || 1;
        const expected = n / Math.pow(2, ell);
        const estimate = expected + 4 * Math.sqrt(expected) + 4;
        if (estimate > 64) {
          const needBits = Math.ceil(Math.log2(Math.max(1, estimate / 64)));
          const minK = Math.pow(2, Math.max(0, ell + needBits - 2)) + 1;
          box.className = "check bad";
          box.innerHTML +=
            `<br /><b style="color:#ff6b6b">MPC 桶宽预检：约 ${Math.round(estimate).toLocaleString()} 条/桶，超过 F-count 适配层上限 64。</b>` +
            `<br />当前 ${n.toLocaleString()} 条、k=${Number(raw).toLocaleString()}；请把 k 提高到约 ${minK.toLocaleString()} 以上，或改用 SHA-256 引擎。`;
        } else {
          box.innerHTML +=
            `<br /><span style="color:var(--muted,#8b9bb4)">MPC 桶宽预检：约 ${Math.round(estimate)} 条/桶 ≤ 64，可以运行。</span>`;
        }
      }
      $("gsRoundsCheck").className = "check " + (strict ? "ok" : "warn");
      $("gsRoundsCheck").textContent = strict
        ? `当前 ${plan.rounds} 轮：置信够用。`
        : `当前 ${plan.rounds} 轮偏少，严格演示建议 ${plan.rounds_recommended} 轮。`;
    } catch (error) {
      box.className = "check bad";
      box.textContent = "读取 GS 参数失败：" + error.message;
    }
  }

  async function refreshNodes() {
    for (const role of ["alice", "bob"]) {
      const dot = $(role === "alice" ? "dotAlice" : "dotBob");
      const meta = $(role === "alice" ? "metaAlice" : "metaBob");
      dot.className = "dot";
      meta.textContent = "正在探测 " + role + " 节点…";
    }
    if (!state.config) await loadConfig();
    const alice = await probe("alice");
    const bob = await probe("bob");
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
      meta.innerHTML = `节点 <b>${esc(info.node)}</b> · ${esc(info.url)}<br />两方 PSI 二进制：${info.binary ? "就绪" : "未就绪"} · HTTPS 自签证书首次打开需手动信任`;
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
      const response = await fetch("/api/psi2p/staged?role=" + encodeURIComponent(role) + "&id=" + encodeURIComponent(id), { cache: "no-store" });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
      if (data.role !== role) throw new Error(`这个 stage_id 属于 ${data.role}，不能填在 ${role} 这里`);
      state.staged[role] = data;
      setCheck(role, `有效：${Number(data.count).toLocaleString()} 条 · 节点 ${esc(data.node)} · 30 分钟内有效，运行后立即删除`, "ok");
    } catch (error) {
      setCheck(role, "核对失败：" + esc(error.message) + "（每个 stage_id 运行一次后即失效）", "bad");
    } finally {
      renderSides();
      updateRunBtn();
      refreshGsPlan();
    }
  }

  function setAutoHint(text, kind) {
    const box = $("autoStageHint");
    if (!box) return;
    box.className = "check" + (kind ? " " + kind : "");
    box.innerHTML = text;
  }

  function stageAgeText(item) {
    const age = Number(item.age_s || 0);
    if (age < 90) return Math.max(0, Math.round(age)) + " 秒前";
    const minutes = Math.round(age / 60);
    return minutes < 60 ? minutes + " 分钟前" : Math.round(minutes / 60) + " 小时前";
  }

  async function discoverStages() {
    if (state.busy || state.discovering) return;
    state.discovering = true;
    const labels = { alice: "Alice", bob: "Bob" };
    try {
      const results = await Promise.all(["alice", "bob"].map(async (role) => {
        try {
          const response = await fetch(
            "/api/psi2p/staged/live?role=" + encodeURIComponent(role) + "&max_age=" + STAGE_AUTO_AGE,
            { cache: "no-store" }
          );
          const data = await response.json();
          return { role, ok: response.ok && data.ok !== false, data };
        } catch (error) {
          return { role, ok: false, data: { error: error.message } };
        }
      }));
      const notes = [];
      for (const { role, ok, data } of results) {
        const label = labels[role];
        if (!ok) {
          notes.push(`${label} 节点不可达`);
          continue;
        }
        const items = Array.isArray(data.items) ? data.items : [];
        const input = $(role === "alice" ? "stageAlice" : "stageBob");
        const current = input.value.trim();
        const autoId = state.autoStage[role];
        const consumed = state.consumed.has(current);
        if (!items.length) {
          notes.push(`${label} 暂无最近上传`);
          if (current && consumed) {
            setCheck(role, "上一轮的 stage_id 已被使用；新的上传会自动填入。", "warn");
          }
          continue;
        }
        const newest = items[0];
        const canReplace = !current || current === autoId || consumed;
        if (!canReplace) {
          const match = items.find((item) => item.stage_id === current);
          if (match) {
            notes.push(`${label} 手填值有效 · ${Number(match.count).toLocaleString()} 条`);
          } else {
            notes.push(`${label} 保留手填值（节点上有 ${items.length} 份最近上传）`);
          }
          continue;
        }
        if (current !== newest.stage_id) {
          input.value = newest.stage_id;
          state.autoStage[role] = newest.stage_id;
          state.staged[role] = null;
          updateRunBtn();
        }
        const verifiedId = state.staged[role] && state.staged[role].stage_id;
        if (verifiedId !== newest.stage_id) {
          verifyStage(role);
        }
        notes.push(`${label} 已自动填入 · ${Number(newest.count).toLocaleString()} 条 · ${stageAgeText(newest)} · 节点 ${esc(newest.node || "")}`);
      }
      setAutoHint(
        "自动发现：上传后每 2.5 秒检查一次；只同步 stage_id、条数和有效期，不传集合或哈希。" +
        "<br />当前：" + notes.join("；"),
        results.every((item) => item.ok) ? "" : "bad"
      );
    } finally {
      state.discovering = false;
    }
  }

  function startDiscovery() {
    clearInterval(state.discoveryTimer);
    state.discoveryTimer = setInterval(discoverStages, DISCOVERY_INTERVAL);
    discoverStages();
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
    const gsGate = Boolean($("gsGate") && $("gsGate").checked);
    const thresholdRaw = $("threshold").value.trim();
    let threshold = null;
    if (gsGate && !thresholdRaw) {
      banner("pTPSI 需要先填门限 k：GS 用它推导 ℓ、p 和接受阈值 τ。", "bad");
      return;
    }
    if (thresholdRaw) {
      if (!/^\d+$/.test(thresholdRaw) || Number(thresholdRaw) < 1) {
        banner("门限 k 必须是正整数；留空表示不启用门限。", "bad");
        return;
      }
      threshold = Number(thresholdRaw);
    }
    state.busy = true;
    updateRunBtn();
    flowRunning();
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
          threshold,
          gs_gate: gsGate,
          gs_engine: ($("gsEngine") && $("gsEngine").value) || "hash",
          gs_protocol: ($("gsProtocol") && $("gsProtocol").value) || "auto",
          gs_rounds: /^\d+$/.test($("gsRounds").value.trim()) ? Number($("gsRounds").value.trim()) : undefined,
        }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
      state.result = data;
      renderResult(data);
      if (data.ok) {
        if (state.staged.alice) state.consumed.add(state.staged.alice.stage_id);
        if (state.staged.bob) state.consumed.add(state.staged.bob.stage_id);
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
    const gs = data.gs || null;
    const gsRejected = Boolean(gs && !gs.accept);
    const rejected = Boolean(data.ok && data.decision === "reject");
    const hasThreshold = data.threshold != null;
    $("resultBig").textContent = data.ok
      ? (rejected ? "⊥" : Number(data.intersection).toLocaleString())
      : "—";
    $("resultBig").classList.toggle("reject", rejected);
    $("resultCaption").textContent = gsRejected
      ? "GS 概率大小测试未通过，未启动 PSI，只输出 ⊥"
      : (rejected ? "交集未达到门限 k，按协议只输出 ⊥"
        : (hasThreshold ? "交集基数（GS 概率测试已通过）" : "共同元素个数（交集基数）"));
    const cleanup = data.cleanup || {};
    $("resultSub").textContent = data.ok
      ? (gsRejected
          ? `GS ${gs.hits == null ? `MPC 比较位 0（τ=${gs.tau}，ℓ=${gs.ell}）` : `命中 ${gs.hits}/${gs.rounds}（τ=${gs.tau}，ℓ=${gs.ell}，p=${gs.p}）`} · 未通过概率门限${gs.bands ? `（k=${data.threshold}：交集 ≤ ${gs.bands.reject_at_most} 或落在 ${gs.bands.reject_at_most}–${gs.bands.accept_at_least} 模糊区）` : ""}，PSI 未启动`
          : (rejected
            ? `Alice ${Number(data.input_a).toLocaleString()} 条 · Bob ${Number(data.input_b).toLocaleString()} 条 · 交集 < k=${Number(data.threshold).toLocaleString()}，未达到门限，不返回基数`
            : `Alice ${Number(data.input_a).toLocaleString()} 条 · Bob ${Number(data.input_b).toLocaleString()} 条 · ${gs ? `GS ${gs.hits == null ? `MPC 比较位 1` : `${gs.hits}/${gs.rounds} 通过`}（τ=${gs.tau}），` : ""}${hasThreshold ? `交集 ≥ k=${Number(data.threshold).toLocaleString()}` : "精确 PSI"}`))
      : (data.error || "运行失败");
    const tsec = data.transport_security || {};
    const tlsOn = tsec.mode === "tls";
    const cells = [
      ["协议", data.protocol || "BlazingFastPSI"],
      ["门限 k", hasThreshold ? Number(data.threshold).toLocaleString() : "未启用"],
      ["判定", rejected ? "⊥ 未达到" : (gs ? "GS 通过 → PSI" : (hasThreshold ? "≥ k 通过" : "直接返回基数"))],
      ...(gs ? [
        ["GS 参数", `ℓ=${gs.ell} · p=${gs.p} · τ=${gs.tau}/${gs.rounds}`],
        ...(gs.compile_s != null ? [
          ["GS 编译", `${Number(gs.compile_s).toFixed(2)}s`],
          ["GS 在线执行", `${Number(gs.run_s || 0).toFixed(2)}s`],
        ] : []),
        ...(data.mpc_execution ? [["MPC 执行位置", `${data.mpc_execution.console || data.mpc_execution.mode}`]] : []),
        ...(gs.bands ? [["GS 保证区间", `f≥${gs.bands.accept_at_least} 通过 · f≤${gs.bands.reject_at_most} ⊥ · 中间模糊`]] : []),
        ...(gs.confidence ? [["GS 误判上界", `误拒 ≤ ${(Number(gs.confidence.false_reject_max) * 100).toFixed(1)}% · 误接受 ≤ ${(Number(gs.confidence.false_accept_max) * 100).toFixed(1)}%`]] : []),
        ["GS 命中", gs.hits == null ? `MPC 只回比较位 · τ=${gs.tau}` : `${gs.hits}/${gs.rounds} · 估计交集 ${gs.estimated_intersection}`],
        ["GS 引擎", gs.engine === "mp-spdz-fcount" ? gs.protocol : "SHA-256 过滤比对"],
        ...(gs.circuit ? [["F-count 电路", `${gs.circuit} · ${gs.variable_buckets ? "变长桶/index" : "固定宽度"}`]] : []),
      ] : []),
      ["传输", data.transport === "relay" ? "盲中继（只转发 TLS 字节）" : "P2P 直连"],
      ["链路加密", tlsOn
        ? `${tsec.tls_version || "TLSv1.2+"} · ${tsec.cipher || "已握手"}${tsec.mutual ? " · 双向证书固定" : " · 服务器证书固定"}${tsec.plaintext_loopback_only ? " · 明文端口仅回环" : ""}`
        : "明文 TCP"],
      ["端到端总耗时（含节点启动）", `${Number(data.elapsed_s || 0).toFixed(2)}s`],
      ...(data.timings ? [
        ["GS 阶段耗时", `${Number(data.timings.gs_s || 0).toFixed(2)}s`],
        ["PSI 协议耗时", `${Number(data.timings.psi_s || 0).toFixed(2)}s`],
        ["调度/启动开销", `${Number(data.timings.orchestration_s || 0).toFixed(2)}s`],
      ] : []),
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
      `<li><b>中继</b>：${data.transport === "relay" ? `只转发 TLS 字节，不解析（inspected=${privacy.relay_plaintext_inspected}，logged=${privacy.relay_payload_logged}）` : "未使用"}</li>`,
      `<li><b>链路</b>：${tlsOn
        ? `${tsec.tls_version || "TLSv1.2+"}（${tsec.cipher || "已握手"}），${tsec.mutual ? "Alice 与 Bob 互相校验证书指纹" : "Bob 校验 Alice 证书指纹"}；两端先握手再传 PSI 消息`
        : "明文 TCP（仅限完全可信的本机回环调试）"}</li>`,
      `<li><b>暂存</b>：协议进程退出后，各节点删除自己的暂存文件（本页不保留任何输入）</li>`,
    ].join("");
    renderFlow(data);
  }

  function stateText(value) {
    return { completed: "完成", failed: "失败", running: "运行中", starting: "启动中" }[value] || "—";
  }

  function setFlow(step, cls, text) {
    const li = document.querySelector(`#flowSteps li[data-step="${step}"]`);
    if (!li) return;
    li.classList.remove("active", "done");
    if (cls) li.classList.add(cls);
    if (text) {
      const desc = li.querySelector(".desc");
      if (desc) desc.textContent = text;
    }
  }

  function renderSides() {
    for (const [role, id] of [["alice", "sideAliceMeta"], ["bob", "sideBobMeta"]]) {
      const box = $(id);
      if (!box) continue;
      const staged = state.staged[role];
      box.innerHTML = staged
        ? `已暂存 <b>${Number(staged.count).toLocaleString()}</b> 条 · 节点 ${esc(staged.node)}<br />数据只在本机，未同步`
        : "尚未暂存";
    }
  }

  function flowIdle() {
    for (const step of ["encrypt", "channel", "exchange", "result"]) setFlow(step, "", null);
    setFlow("staged", "", "Alice / Bob 各自在本节点选择样本表并暂存；控制面收到 0 份数据。");
    renderSides();
  }

  function flowRunning() {
    setFlow("staged", "done", "两端已完成本地暂存；控制面只持有 stage_id，没有收到任何数据。");
    setFlow("encrypt", "active", "两端正在本机读取暂存并做密码学编码…");
    setFlow("channel", "active", "正在建立节点间 TLS 通道…");
    setFlow("exchange", "", "等待通道就绪后交换协议密文。");
    setFlow("result", "", "等待结果…");
  }

  function renderFlow(data) {
    if (!data) return;
    const tsec = data.transport_security || {};
    const tlsOn = tsec.mode === "tls";
    const gsRejected = Boolean(data.gs && !data.gs.accept);
    const aNode = (data.alice && data.alice.node) || "Alice";
    const bNode = (data.bob && data.bob.node) || "Bob";
    setFlow("staged", "done",
      `Alice ${Number(data.input_a || 0).toLocaleString()} 条 @ ${aNode}；Bob ${Number(data.input_b || 0).toLocaleString()} 条 @ ${bNode}；控制面收到 0 份数据。`);
    if (!data.ok) {
      setFlow("encrypt", "active", "执行未完成：" + (data.error || "节点未返回结果"));
      for (const step of ["channel", "exchange", "result"]) setFlow(step, "", null);
      return;
    }
    setFlow("encrypt", "done", "两端已各自在本机完成密码学编码；明文集合没有离开节点。");
    setFlow("channel", "done", tlsOn
      ? `TLS 通道已建立：${tsec.tls_version || "TLSv1.2+"} · ${tsec.cipher || "已握手"}${tsec.mutual ? " · 双向证书指纹固定" : ""}${tsec.plaintext_loopback_only ? " · 明文端口仅回环" : ""}`
      : "明文 TCP（仅限受信任的本机回环调试）");
    if (gsRejected) {
      setFlow("exchange", "done", "GS 概率大小测试未通过，按协议直接输出 ⊥，没有启动 PSI，也没有交换集合数据。");
      setFlow("result", "done", `结果：⊥（GS 未过门限 k=${Number(data.threshold || 0).toLocaleString()}）；两端暂存按策略保留到 TTL，便于重试。`);
      return;
    }
    setFlow("exchange", "done", "通道中只传输协议密文（OKVS / VOLE / OT 消息），没有集合、元素或明文哈希。");
    const cleared = Boolean(data.cleanup && data.cleanup.alice_staged_cleared && data.cleanup.bob_staged_cleared);
    setFlow("result", "done", data.decision === "reject"
      ? `结果：⊥（交集未达到门限 k=${Number(data.threshold || 0).toLocaleString()}），不返回基数；两端暂存${cleared ? "已删除" : "待确认"}。`
      : `结果：交集基数 ${Number(data.intersection).toLocaleString()}${data.threshold != null ? `（≥ k=${Number(data.threshold).toLocaleString()}）` : ""}；两端暂存${cleared ? "已删除" : "待确认"}。`);
  }

  async function loadSample() {
    if (state.busy) return;
    if (!state.nodes.alice || !state.nodes.alice.ok || !state.nodes.bob || !state.nodes.bob.ok) {
      sampleBanner("两台节点都要在线才能生成样例。", "bad");
      return;
    }
    state.busy = true;
    $("sampleBtn").disabled = true;
    sampleBanner("正在让 Alice / Bob 节点各自在本地生成样例…");
    try {
      const response = await fetch("/api/psi2p/sample", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: "{}",
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
      const a = data.alice;
      const b = data.bob;
      $("stageAlice").value = a.stage_id;
      $("stageBob").value = b.stage_id;
      await Promise.all([verifyStage("alice"), verifyStage("bob")]);
      sampleBanner("样例已由两台节点各自生成（100 条 / 共同 50 条），明文没有经过调度台。现在点“开始两方求交”。", "ok");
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
    const tsec = data.transport_security || {};
    const tlsOn = tsec.mode === "tls";
    return [
      "两方 pTPSI（GS 概率大小测试 + BlazingFastPSI）",
      data.decision === "reject"
        ? `结果：⊥（${data.gs ? (data.gs.hits == null ? `MPC 比较位 0，τ=${data.gs.tau}` : `GS 命中 ${data.gs.hits}/${data.gs.rounds}，τ=${data.gs.tau}`) : `交集 < k=${data.threshold}`}，未达到概率门限，PSI 未启动）`
        : `结果：交集基数 ${data.intersection}（Alice ${data.input_a} 条，Bob ${data.input_b} 条）`,
      data.gs
        ? `GS：ℓ=${data.gs.ell}，p=${data.gs.p}，τ=${data.gs.tau}，${data.gs.hits == null ? `MPC 比较位 ${data.gs.accept ? "1" : "0"}（引擎 ${data.gs.protocol}）` : `命中 ${data.gs.hits}/${data.gs.rounds}，估计交集 ${data.gs.estimated_intersection}`}`
        : `门限：${data.threshold != null ? `k=${data.threshold}` : "未启用"}`,
      data.gs && data.gs.circuit
        ? `F-count 电路：${data.gs.circuit}（官方变长桶/index 适配；${data.gs.protocol}）；只公开 count > τ 的比较位，不公开 count。`
        : `F-count 电路：本次未使用 MPC。`,
      data.gs && data.gs.bands
        ? `GS 保证：交集 ≥ ${data.gs.bands.accept_at_least} 高概率通过；≤ ${data.gs.bands.reject_at_most} 高概率只回 ⊥；中间是论文模糊区（${data.gs.rounds} 轮，误判上界 ${(Number(data.gs.confidence.false_accept_max) * 100).toFixed(1)}%/${(Number(data.gs.confidence.false_reject_max) * 100).toFixed(1)}%）。`
        : `GS 保证：未启用门限。`,
      `传输：${data.transport === "relay" ? "盲中继（只看到 TLS 字节）" : "P2P 直连"}；链路：${tlsOn ? `${tsec.tls_version || "TLSv1.2+"} + ${tsec.cipher || "已握手"} + ${tsec.mutual ? "双向" : "单向"}证书指纹固定` : "明文 TCP"}；端到端总耗时 ${Number(data.elapsed_s || 0).toFixed(2)}s`,
      ...(data.timings ? [
        `耗时拆分：GS ${Number(data.timings.gs_s || 0).toFixed(2)}s + PSI ${Number(data.timings.psi_s || 0).toFixed(2)}s + 调度/启动 ${Number(data.timings.orchestration_s || 0).toFixed(2)}s（总耗时不是纯密码学计算）`,
      ] : []),
      ...(data.mpc_execution ? [
        `MPC 执行位置：${data.mpc_execution.console || data.mpc_execution.mode}（本机没有 MP-SPDZ，只转发请求）`,
      ] : []),
      ...(data.gs && data.gs.compile_s != null ? [
        `GS 分项：MP-SPDZ 编译 ${Number(data.gs.compile_s).toFixed(2)}s + 在线执行 ${Number(data.gs.run_s || 0).toFixed(2)}s（论文对比应看在线执行，不含编译）`,
      ] : []),
      `隐私边界：调度台只收到 stage_id、条数、状态和交集基数；未收到任何一方的集合或明文哈希。`,
      `暂存清理：${data.cleanup && data.cleanup.alice_staged_cleared && data.cleanup.bob_staged_cleared ? "两节点均已删除" : "见节点状态"}`,
      "说明：GS 阶段只在节点计算 ell 位哈希像，控制面不接收元素；GS 不通过时不会启动 PSI。完整 F-count/SPDZ 口径与三方 Qin-3 见性能页。",
    ].join("\n");
  }

  async function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) {
      try {
        await navigator.clipboard.writeText(text);
        return true;
      } catch (_) {
        /* fall through to execCommand */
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

  async function copyConclusion() {
    const ok = await copyText(conclusionText());
    if (ok) {
      banner("结论已复制。", "ok");
    } else {
      banner("浏览器不允许自动复制，请手动选择结果文字。", "bad");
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
    state.autoStage.alice = null;
    state.autoStage.bob = null;
    state.consumed.clear();
    $("stageAlice").value = "";
    $("stageBob").value = "";
    setCheck("alice", "上一轮的 stage_id 已被使用并销毁，请重新上传。", "bad");
    setCheck("bob", "上一轮的 stage_id 已被使用并销毁，请重新上传。", "bad");
    $("resultPanel").classList.add("hidden");
    $("resultBig").textContent = "—";
    banner("请两位参与方重新在各自上传页提交数据。", "warn");
    flowIdle();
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
    $("gsEngine").addEventListener("change", syncGSEngine);
    $("threshold").addEventListener("input", schedulePlan);
    $("gsRounds").addEventListener("input", schedulePlan);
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
    loadConfig().then(refreshNodes).then(startDiscovery).catch((error) => {
      banner("读取两方配置失败：" + esc(error.message), "bad");
    });
    flowIdle();
  }

  init();
})();

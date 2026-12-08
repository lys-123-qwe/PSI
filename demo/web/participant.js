(function () {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const fmt = (value) => Number(value || 0).toLocaleString("zh-CN");
  const LETTER = { 0: "A", 1: "B", 2: "C" };
  const ROLE_FALLBACK = {
    0: { party: "A 方", data: "本方数据" },
    1: { party: "B 方", data: "本方数据" },
    2: { party: "C 方", data: "本方数据" },
  };
  const SCENARIO_FALLBACK = {
    med: { name: "医疗 AI 问诊风险核对", parties: ["患者 / 个人健康档案", "医院 / 电子病历库", "AI 问诊服务 / 规则库"], data: ["个人健康标签", "门诊、用药、过敏记录", "风险与禁忌规则"] },
    gene: { name: "基因位点匹配", parties: ["患者", "医院 / 参考位点库", "科研库 / 标注位点库"], data: ["脱敏变异位点", "医院参考位点", "科研标注位点"] },
    ad: { name: "广告转化归因", parties: ["广告平台", "商家", "支付机构"], data: ["曝光名单", "成交订单", "支付流水"] },
    ride: { name: "拼车路线匹配", parties: ["司机", "乘客", "调度"], data: ["司机轨迹网格", "乘客路线网格", "路网索引"] },
  };

  const ANALYSIS_TEMPLATES = {
    0: {
      template: "med_wearable",
      fields: [
        { key: "sleep_hours", label: "睡眠时长（小时）" },
        { key: "steps", label: "日均步数" },
        { key: "resting_hr", label: "静息心率（bpm）" },
        { key: "night_wakeups", label: "夜醒次数" },
        { key: "sex", label: "性别" },
        { key: "age_band", label: "年龄段", source: "age", transform: "age_band" },
      ],
    },
    1: {
      template: "med_emr",
      fields: [
        { key: "hemoglobin", label: "血红蛋白 Hb（g/L）" },
        { key: "tsh", label: "TSH（mIU/L）" },
        { key: "diagnosis_code", label: "诊断码" },
      ],
    },
    2: {
      template: "med_rules",
      fields: [
        { key: "risk_rule", label: "风险规则" },
        { key: "risk_level", label: "风险等级" },
        { key: "recommended_test", label: "建议检查" },
        { key: "followup_days", label: "随访天数" },
      ],
    },
  };

  const state = {
    role: 0,
    scenarioId: "med",
    scenario: null,
    status: null,
    maxItems: 1048576,
    roleAllowed: true,
    pubkey: "",
    fingerprint: "",
    alg: "",
    pubkeyReady: false,
    raw: null,
    table: null,
    file: null,
    generated: null,
    analysisKeys: [],
    analysisScope: "party",
    revision: 0,
    busy: false,
    loadSeq: 0,
  };

  function toast(message) {
    const el = $("toast");
    if (!el) return;
    el.textContent = message;
    el.classList.add("show");
    clearTimeout(toast._timer);
    toast._timer = setTimeout(() => el.classList.remove("show"), 3000);
  }

  function setStatus(el, text, kind) {
    if (!el) return;
    el.textContent = text;
    el.className = `participant-status${kind ? ` ${kind}` : ""}`;
  }

  function setBanner(text, kind) {
    const el = $("nodeBanner");
    el.textContent = text;
    el.className = `node-status${kind ? ` ${kind}` : ""}`;
  }

  async function fetchJson(url, options) {
    const config = options || {};
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), config.timeoutMs || 20000);
    try {
      const response = await fetch(url, {
        method: config.method || "GET",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: config.body === undefined ? undefined : JSON.stringify(config.body),
        cache: "no-store",
        signal: controller.signal,
      });
      const text = await response.text();
      let data = {};
      try {
        data = text ? JSON.parse(text) : {};
      } catch (_) {
        data = { error: text.slice(0, 300) };
      }
      if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
      return data;
    } catch (error) {
      if (error.name === "AbortError") {
        throw new Error("等待节点响应超时。若控制台已自动出现本次 staged_id，说明上传其实已成功，不用重复提交；否则请改用“只下载 envelope.json”交给管理员导入。");
      }
      throw error;
    } finally {
      clearTimeout(timer);
    }
  }

  function dedupeItems(values) {
    const items = [];
    const seen = new Set();
    for (const raw of values) {
      const value = String(raw == null ? "" : raw).trim();
      if (!value || seen.has(value)) continue;
      seen.add(value);
      items.push(value);
    }
    return items;
  }

  function normalizeHeader(value) {
    return String(value == null ? "" : value).trim().toLowerCase().replace(/[^a-z0-9_]/g, "");
  }

  function headerIndexes(table) {
    const indexes = {};
    if (!table || !table.delimiter || !table.rows.length) return indexes;
    table.rows[0].forEach((cell, index) => {
      const key = normalizeHeader(cell);
      if (key && indexes[key] === undefined) indexes[key] = index;
    });
    return indexes;
  }

  function ageBand(value) {
    const age = Number(value);
    if (!Number.isFinite(age)) return "";
    if (age < 30) return "<30";
    if (age < 40) return "30-39";
    if (age < 50) return "40-49";
    if (age < 60) return "50-59";
    if (age < 70) return "60-69";
    return "70+";
  }

  function analysisTemplate() {
    return ANALYSIS_TEMPLATES[state.role] || ANALYSIS_TEMPLATES[0];
  }

  function analysisFieldIndexes() {
    const table = state.table;
    const indexes = headerIndexes(table);
    const result = new Map();
    for (const field of analysisTemplate().fields) {
      const source = field.source || field.key;
      if (indexes[normalizeHeader(source)] !== undefined) {
        result.set(field.key, { ...field, index: indexes[normalizeHeader(source)] });
      }
    }
    return result;
  }

  function analysisScopeIndex() {
    const indexes = headerIndexes(state.table);
    return indexes.cohort !== undefined ? indexes.cohort : -1;
  }

  function selectedAnalysisDefs() {
    const available = analysisFieldIndexes();
    return state.analysisKeys.map((key) => available.get(key)).filter(Boolean);
  }

  function renderAnalysisFields() {
    const field = $("analysisField");
    const body = $("analysisFields");
    const hint = $("analysisHint");
    if (!field || !body || !hint) return;
    const available = analysisFieldIndexes();
    const scopeIndex = analysisScopeIndex();
    if (!state.table || !state.table.delimiter || !available.size) {
      field.classList.add("hidden");
      body.innerHTML = "";
      state.analysisKeys = [];
      state.analysisScope = "party";
      return;
    }
    const previous = new Set(state.analysisKeys);
    body.innerHTML = "";
    for (const [key, item] of available.entries()) {
      const label = document.createElement("label");
      label.className = "participant-check";
      const input = document.createElement("input");
      input.type = "checkbox";
      input.value = key;
      input.checked = previous.size ? previous.has(key) : true;
      input.addEventListener("change", async () => {
        state.analysisKeys = Array.from(body.querySelectorAll('input[type="checkbox"]'))
          .filter((box) => box.checked)
          .map((box) => box.value);
        resetOutput();
        try {
          await rebuildFromRaw();
        } catch (error) {
          setStatus($("actionStatus"), `分析字段读取失败：${error.message}`, "bad");
          renderActionState();
        }
      });
      label.appendChild(input);
      label.appendChild(document.createTextNode(item.label));
      body.appendChild(label);
    }
    state.analysisKeys = Array.from(body.querySelectorAll('input[type="checkbox"]'))
      .filter((box) => box.checked)
      .map((box) => box.value);
    const cohort = $("cohortFilter");
    if (cohort) {
      cohort.checked = scopeIndex >= 0 && state.analysisScope === "cohort";
      cohort.closest("label").classList.toggle("hidden", scopeIndex < 0);
    }
    hint.textContent = scopeIndex >= 0
      ? "检测到 cohort 列：可只分析 shared 行；该标记不会离开本节点。"
      : "未检测到 cohort 列：将按本方全量记录做聚合画像。";
    field.classList.remove("hidden");
  }

  function recordForRow(row, defs, scopeIndex, scope) {
    const record = {};
    for (const def of defs) {
      const raw = row[def.index] == null ? "" : row[def.index];
      if (def.transform === "age_band") {
        const value = ageBand(raw);
        if (value) record.age_band = value;
      } else if (def.key === "sex") {
        const value = String(raw).trim().toUpperCase();
        if (value) record.sex = value;
      } else if (["sleep_hours", "steps", "resting_hr", "night_wakeups", "hemoglobin", "tsh", "followup_days"].includes(def.key)) {
        const value = Number(String(raw).replace(/,/g, "").trim());
        if (Number.isFinite(value)) record[def.key] = value;
      } else {
        const value = String(raw).trim();
        if (value) record[def.key] = value;
      }
    }
    if (scopeIndex >= 0 && scope === "cohort") {
      const marker = normalizeHeader(row[scopeIndex]);
      if (marker) record.cohort = marker === "shared" || marker === "1" || marker === "true" ? "shared" : "local";
    }
    return record;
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
    const lines = clean.split(/\r?\n/);
    let delimiter = "";
    if (/\.tsv$/i.test(name) || consistentDelimiter(lines, "\t")) {
      delimiter = "\t";
    } else if (/\.csv$/i.test(name) || consistentDelimiter(lines, ",")) {
      delimiter = lines.slice(0, 200).some((line) => line.includes(",")) ? "," : "";
    }
    const rows = [];
    let columns = 1;
    for (const line of lines) {
      if (!line.trim()) continue;
      const row = delimiter ? splitDelimitedLine(line, delimiter) : [line.trim()];
      if (row.length > columns) columns = row.length;
      rows.push(row);
    }
    return { delimiter, rows, columns };
  }

  function headerLikely(row) {
    if (!Array.isArray(row) || !row.length) return false;
    const joined = row.join(" ").toLowerCase();
    if (!/(uid|user|phone|email|name|key|item|element|id|用户|编号|手机|身份|元素|标签|位点)/i.test(joined)) return false;
    return row.some((cell) => /[A-Za-z\u4e00-\u9fa5]/.test(cell) && !/\d/.test(cell));
  }

  function cellPreview(value) {
    const text = String(value == null ? "" : value).trim();
    return text.length > 18 ? `${text.slice(0, 18)}…` : text;
  }

  function roleLetter() {
    return LETTER[state.role] || "A";
  }

  function fallbackScenario() {
    return SCENARIO_FALLBACK[state.scenarioId] || { name: state.scenarioId || "未命名场景", parties: ["A 方", "B 方", "C 方"], data: ["本方数据", "本方数据", "本方数据"] };
  }

  function roleView() {
    const scenario = state.scenario;
    const fallback = fallbackScenario();
    const suffix = roleLetter().toLowerCase();
    const get = (key, listKey) => {
      if (scenario && scenario[key]) return scenario[key];
      if (fallback[listKey]) return fallback[listKey][state.role];
      return ROLE_FALLBACK[state.role].data;
    };
    return {
      party: get(`party_${suffix}`, "parties") || ROLE_FALLBACK[state.role].party,
      data: get(`data_${suffix}`, "data") || ROLE_FALLBACK[state.role].data,
      scenarioName: (scenario && scenario.name) || fallback.name,
    };
  }

  function renderIdentity() {
    const view = roleView();
    $("roleBadge").textContent = `P${state.role} · ${roleLetter()} 方`;
    $("scenarioName").textContent = view.scenarioName;
    $("partyHint").textContent = `${view.party} · 数据：${view.data}。本页只接收本方这一份数据。`;
    $("dataLabel").textContent = view.data;
    document.title = `PSI Lab · P${state.role} ${view.party} 上传`;
    const sampleHint = $("sampleHint");
    if (state.scenarioId === "med") {
      sampleHint.classList.remove("hidden");
      $("sampleLink").href = `/static/samples/agent/med_${roleLetter()}.txt`;
    } else {
      sampleHint.classList.add("hidden");
    }
  }

  function renderActionState() {
    const ready = Boolean(state.file && state.pubkeyReady && !state.busy);
    $("submitBtn").disabled = !ready || !state.roleAllowed;
    $("downloadBtn").disabled = !ready;
    $("submitBtn").textContent = state.busy ? "正在本地加密…" : "生成密文并提交到本节点 →";
  }

  function resetOutput() {
    state.generated = null;
    $("successBox").classList.add("hidden");
    $("stagedId").textContent = "—";
    $("successMeta").textContent = "";
  }

  function resetAll() {
    state.loadSeq += 1;
    state.revision += 1;
    state.raw = null;
    state.table = null;
    state.file = null;
    $("fileInput").value = "";
    $("columnField").classList.add("hidden");
    $("columnSelect").innerHTML = "";
    $("analysisField").classList.add("hidden");
    $("analysisFields").innerHTML = "";
    state.analysisKeys = [];
    state.analysisScope = "party";
    $("skipHeader").checked = false;
    $("preview").textContent = "等待选择文件；这里只显示本机预览。";
    setStatus($("actionStatus"), "等待选择文件。");
    resetOutput();
    renderActionState();
  }

  function updateColumns() {
    const table = state.table;
    const select = $("columnSelect");
    const field = $("columnField");
    if (!table || !table.delimiter || table.columns <= 1) {
      field.classList.add("hidden");
      select.innerHTML = "";
      return;
    }
    const previous = Number(select.value || 0);
    select.innerHTML = "";
    for (let index = 0; index < table.columns; index += 1) {
      const option = document.createElement("option");
      const samples = table.rows.slice(0, 3).map((row) => cellPreview(row[index])).filter(Boolean);
      option.value = String(index);
      option.textContent = `第 ${index + 1} 列${samples.length ? ` · ${samples.join(" / ")}` : ""}`;
      select.appendChild(option);
    }
    select.value = String(Math.min(previous, table.columns - 1));
    field.classList.remove("hidden");
  }

  async function rebuildFromRaw() {
    if (!state.raw || !state.table) return;
    const seq = ++state.loadSeq;
    const table = state.table;
    const column = table.delimiter ? Number($("columnSelect").value || 0) : 0;
    const skipHeader = Boolean(table.delimiter && $("skipHeader").checked);
    const rows = table.rows.slice(skipHeader ? 1 : 0);
    const defs = selectedAnalysisDefs();
    const scopeIndex = analysisScopeIndex();
    const scope = $("cohortFilter") && $("cohortFilter").checked && scopeIndex >= 0 ? "cohort" : "party";
    const items = [];
    const records = [];
    const seen = new Set();
    for (const row of rows) {
      const value = String(table.delimiter ? (row[column] || "") : (row[0] || "")).trim();
      if (!value || seen.has(value)) continue;
      seen.add(value);
      items.push(value);
      if (defs.length || (scope === "cohort" && scopeIndex >= 0)) {
        records.push(recordForRow(row, defs, scopeIndex, scope));
      }
    }
    if (seq !== state.loadSeq) return;
    if (!items.length) throw new Error("没有读到有效元素；请检查列选择或表头设置");
    if (items.length > state.maxItems) {
      throw new Error(`去重后有 ${fmt(items.length)} 条，超过本节点单方上限 ${fmt(state.maxItems)} 条，请先抽样。`);
    }
    state.revision += 1;
    if (state.file) state.file.revision = state.revision;
    const source = table.delimiter
      ? `${state.raw.name} · 第 ${column + 1} 列${skipHeader ? " · 已跳过表头" : ""}`
      : state.raw.name;
    state.analysisScope = scope;
    state.file = {
      name: state.raw.name,
      items,
      records,
      analysisFields: defs.map((item) => item.key),
      analysisScope: scope,
      source,
      revision: state.revision,
    };
    const fieldText = defs.length ? ` · 加密分析字段：${defs.map((item) => item.label).join("、")}` : " · 仅门限 PSI";
    const scopeText = scope === "cohort" ? " · 共同队列标记" : " · 本方全量";
    const preview = `${items.slice(0, 6).join("\n")}${items.length > 6 ? "\n…" : ""}\n\n共 ${fmt(items.length)} 条 · ${source}${fieldText}${scopeText} · 明文仍只在浏览器内存中。`;
    $("preview").textContent = preview;
    setStatus($("actionStatus"), `已读取 ${fmt(items.length)} 条；点击按钮后才会生成密文。`, "ok");
    resetOutput();
    renderActionState();
  }

  async function loadText(text, name) {
    const seq = ++state.loadSeq;
    const table = parseTable(text, name);
    if (seq !== state.loadSeq) return;
    if (!table.rows.length) throw new Error("文件为空");
    state.raw = { text, name };
    state.table = table;
    $("skipHeader").checked = headerLikely(table.rows[0]);
    updateColumns();
    renderAnalysisFields();
    await rebuildFromRaw();
  }

  async function loadFile(file) {
    if (!file) return;
    $("preview").textContent = "正在本地读取文件…";
    try {
      await loadText(await file.text(), file.name);
    } catch (error) {
      state.raw = null;
      state.table = null;
      state.file = null;
      $("preview").textContent = error.message;
      setStatus($("actionStatus"), `读取失败：${error.message}`, "bad");
      renderActionState();
    }
  }

  async function hashItems(items) {
    const hashes = new Array(items.length);
    const started = performance.now();
    for (let index = 0; index < items.length; index += 1) {
      hashes[index] = window.sha256Hex(items[index]).slice(0, 32);
      if (index % 2000 === 1999 || index === items.length - 1) {
        const percent = Math.floor(((index + 1) / items.length) * 100);
        setStatus($("actionStatus"), `正在浏览器本地哈希：${percent}% · 原文明文不会上传`);
        await new Promise((resolve) => setTimeout(resolve, 0));
      }
    }
    return { hashes, elapsed: performance.now() - started };
  }

  async function ensurePayload() {
    if (!state.file) throw new Error("请先选择本方文件");
    if (!state.pubkeyReady || !state.pubkey) throw new Error("本节点公钥尚未就绪");
    if (state.generated && state.generated.revision === state.revision) return state.generated;
    const hashed = await hashItems(state.file.items);
    const records = Array.isArray(state.file.records) ? state.file.records : [];
    const profileFields = Array.isArray(state.file.analysisFields) ? state.file.analysisFields : [];
    let plaintext = hashed.hashes.join("\n");
    if (records.length && profileFields.length) {
      const bundle = {
        v: 3,
        mode: "elements+profile",
        elements: hashed.hashes,
        records: records.map((record, index) => ({ e: hashed.hashes[index], ...record })),
        schema: {
          element: state.file.source,
          template: analysisTemplate().template,
          fields: profileFields,
          scope: state.file.analysisScope || "party",
        },
      };
      plaintext = JSON.stringify(bundle);
    }
    const digest = window.sha256Hex(plaintext).slice(0, 16);
    setStatus($("actionStatus"), records.length && profileFields.length
      ? `已生成 ${fmt(hashed.hashes.length)} 条元素哈希 + ${fmt(profileFields.length)} 个白名单分析字段，正在用节点公钥封装密文…`
      : `已生成 ${fmt(hashed.hashes.length)} 条本方哈希，正在用节点公钥封装密文…`);
    const envelope = await window.AgentEnvelope.seal(plaintext, `node-p${state.role}`, state.pubkey);
    const payload = {
      role: state.role,
      scenario: state.scenarioId,
      ttl: 1800,
      count: hashed.hashes.length,
      digest,
      profile_records: records.length && profileFields.length ? records.length : 0,
      profile_scope: records.length && profileFields.length ? (state.file.analysisScope || "party") : "none",
      profile_fields: records.length && profileFields.length ? profileFields : [],
      source: state.file.source,
      public_key_fingerprint: state.fingerprint,
      created_at: Math.floor(Date.now() / 1000),
      node: location.origin,
      envelope,
      revision: state.revision,
      hash_ms: Math.round(hashed.elapsed),
    };
    state.generated = payload;
    return payload;
  }

  function publicPayload(payload) {
    const copy = { ...payload };
    delete copy.revision;
    delete copy.hash_ms;
    return copy;
  }

  async function submit() {
    if (state.busy) return;
    if (!state.roleAllowed) {
      setStatus($("actionStatus"), `本节点没有配置 P${state.role}，不能直接提交；请改用对应参与方节点，或下载密文包交给管理员。`, "warn");
      return;
    }
    state.busy = true;
    renderActionState();
    resetOutput();
    try {
      const payload = await ensurePayload();
      setStatus($("actionStatus"), "密文已生成，正在提交到本节点…");
      const data = await fetchJson("/api/node/stage", {
        method: "POST",
        timeoutMs: 120000,
        body: {
          role: payload.role,
          envelope: payload.envelope,
          scenario: payload.scenario,
          ttl: payload.ttl,
        },
      });
      $("stagedId").textContent = data.staged_id || "—";
      $("successBox").classList.remove("hidden");
      const profileText = data.profile_available
        ? ` · 聚合画像 ${fmt(data.profile_records || 0)} 行 / ${data.profile_scope || "party"}`
        : " · 仅门限 PSI";
      $("successMeta").textContent =
        `P${state.role} · ${fmt(data.count || payload.count)} 条 · 摘要 ${data.digest || payload.digest}${profileText} · ` +
        `${data.upload && data.upload.alg ? data.upload.alg : state.alg} · ${Math.round((data.expires_in || payload.ttl) / 60)} 分钟内有效`;
      setStatus($("actionStatus"), "已提交到本节点。控制台会自动发现本次上传；若未出现，把 staged_id 交给管理员。", "ok");
      toast("密文已提交，原文明文没有离开浏览器");
    } catch (error) {
      setStatus($("actionStatus"), `提交失败：${error.message}。也可以改用“只下载 envelope.json”。`, "bad");
    } finally {
      state.busy = false;
      renderActionState();
    }
  }

  async function download() {
    if (state.busy) return;
    state.busy = true;
    renderActionState();
    try {
      const payload = await ensurePayload();
      const filename = `envelope-P${state.role}.json`;
      const bundle = publicPayload(payload);
      const blob = new Blob([JSON.stringify(bundle, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = filename;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      setStatus($("actionStatus"), `已下载 ${filename}。把它发给节点管理员，在 /node 的“方式二”导入即可；文件里只有密文。`, "ok");
      toast(`已生成 ${filename}`);
    } catch (error) {
      setStatus($("actionStatus"), `生成密文包失败：${error.message}`, "bad");
    } finally {
      state.busy = false;
      renderActionState();
    }
  }

  async function copyText(text) {
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(text);
        return;
      }
    } catch (_) { /* fall through */ }
    const area = document.createElement("textarea");
    area.value = text;
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    document.execCommand("copy");
    area.remove();
  }

  async function loadConfig() {
    try {
      const data = await fetchJson("/api/config");
      const scenarios = Array.isArray(data.scenarios) ? data.scenarios : [];
      state.scenario = scenarios.find((item) => item.id === state.scenarioId) || null;
    } catch (_) {
      state.scenario = null;
    }
    renderIdentity();
  }

  async function loadNode() {
    try {
      const data = await fetchJson("/api/node/status");
      state.status = data;
      state.maxItems = Number(data.max_items_per_party || 1048576);
      const roles = Array.isArray(data.roles) ? data.roles.map(Number) : [0, 1, 2];
      state.roleAllowed = roles.includes(state.role);
      $("nodeName").textContent = data.node || "本节点";
      $("maxCount").textContent = `${fmt(state.maxItems)} 条 / 方`;
      if (state.roleAllowed) {
        setBanner(`本节点 ${data.node || ""} 已配置 P${state.role}，可以接收本角色密文。`, "ok");
      } else {
        setBanner(`本节点只配置了 ${roles.map((role) => `P${role}`).join("、")}，没有 P${state.role}。请换到对应参与方节点，或下载密文包交给管理员。`, "warn");
      }
    } catch (error) {
      $("nodeName").textContent = "节点状态不可用";
      setBanner(`读取节点状态失败：${error.message}`, "bad");
    }
    renderActionState();
  }

  async function loadPublicKey() {
    try {
      const data = await fetchJson("/api/node/pubkey");
      state.pubkey = String(data.key || "");
      state.fingerprint = String(data.fingerprint || "");
      state.alg = String(data.alg || "RSA-OAEP-256 + AES-256-CTR + HMAC-SHA256");
      state.pubkeyReady = Boolean(state.pubkey && window.AgentEnvelope && window.AgentEnvelope.ready());
      if (!state.pubkeyReady) throw new Error("浏览器加密组件不可用");
      $("algLabel").textContent = state.alg;
      $("fingerprint").textContent = state.fingerprint || "未提供";
      setStatus($("cryptoStatus"), `加密已就绪 · 公钥指纹 ${state.fingerprint.slice(0, 24)}… · 明文不会离开浏览器`, "ok");
    } catch (error) {
      state.pubkey = "";
      state.pubkeyReady = false;
      $("algLabel").textContent = "不可用";
      $("fingerprint").textContent = "不可用";
      setStatus($("cryptoStatus"), `节点公钥不可用：${error.message}`, "bad");
    }
    renderActionState();
  }

  function bindEvents() {
    $("fileInput").addEventListener("change", (event) => loadFile(event.target.files && event.target.files[0]));
    $("submitBtn").addEventListener("click", submit);
    $("downloadBtn").addEventListener("click", download);
    $("resetBtn").addEventListener("click", resetAll);
    $("copyBtn").addEventListener("click", async () => {
      const stagedId = $("stagedId").textContent.trim();
      if (!stagedId || stagedId === "—") return;
      await copyText(stagedId);
      toast("staged_id 已复制");
    });
    $("columnSelect").addEventListener("change", async () => {
      resetOutput();
      try {
        await rebuildFromRaw();
      } catch (error) {
        setStatus($("actionStatus"), `列读取失败：${error.message}`, "bad");
        renderActionState();
      }
    });
    $("skipHeader").addEventListener("change", async () => {
      resetOutput();
      try {
        renderAnalysisFields();
        await rebuildFromRaw();
      } catch (error) {
        setStatus($("actionStatus"), `表头读取失败：${error.message}`, "bad");
        renderActionState();
      }
    });
    const cohort = $("cohortFilter");
    if (cohort) {
      cohort.addEventListener("change", async () => {
        resetOutput();
        try {
          await rebuildFromRaw();
        } catch (error) {
          setStatus($("actionStatus"), `共同队列标记读取失败：${error.message}`, "bad");
          renderActionState();
        }
      });
    }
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
  }

  async function boot() {
    const query = new URLSearchParams(location.search);
    const role = Number(query.get("role"));
    state.role = [0, 1, 2].includes(role) ? role : 0;
    const rawScenario = (query.get("scenario") || "med").trim().toLowerCase();
    const cleanScenario = rawScenario.replace(/[^a-z0-9_-]/g, "");
    state.scenarioId = ["med", "gene", "ad", "ride"].includes(cleanScenario) ? cleanScenario : "med";
    const cleanUrl = new URL(location.href);
    cleanUrl.searchParams.set("role", String(state.role));
    cleanUrl.searchParams.set("scenario", state.scenarioId);
    history.replaceState(null, "", cleanUrl);
    bindEvents();
    renderIdentity();
    renderActionState();
    await Promise.all([loadConfig(), loadNode(), loadPublicKey()]);
    renderIdentity();
  }

  boot();
})();

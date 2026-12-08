"""Personal health agent demo orchestration, LLM call and in-memory audit log.

The module deliberately keeps the PSI result as the only data that reaches the
LLM in privacy-on mode.  The privacy-off mode is a synthetic-data-only
contrast, not a production path.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone

from scenarios import SCENARIOS

MAX_RUNS = 20
MAX_QUESTION = 300
EVIDENCE = [
    {
        "title": "成人睡眠时长与健康：AASM/SRS 共识建议",
        "source": "AASM/SRS 2015",
        "note": "成人通常建议 7–9 小时，个体需求有差异。",
    },
    {
        "title": "WHO 身体活动与久坐行为指南",
        "source": "WHO 2020",
        "note": "规律身体活动有助于整体健康，减少久坐。",
    },
    {
        "title": "中国成人失眠诊断与治疗指南",
        "source": "中华医学会神经病学分会",
        "note": "持续睡眠问题或明显疲劳应就医评估，不建议仅依赖自助建议。",
    },
    {
        "title": "中国居民膳食指南（2022）",
        "source": "中国营养学会",
        "note": "均衡饮食、规律作息和适量活动是健康管理的基础。",
    },
    {
        "title": "WHO 血红蛋白界值与贫血诊断",
        "source": "WHO 2011",
        "note": "血红蛋白低于年龄和性别对应界值时提示贫血风险，需结合病史和实验室检查评估。",
    },
    {
        "title": "成人甲状腺功能减退症诊治指南",
        "source": "中华医学会内分泌学分会",
        "note": "TSH 升高提示需要复查甲状腺功能，并结合 FT4、症状和病史判断。",
    },
]

FIELD_LABELS = {
    "sleep_hours": "睡眠时长",
    "steps": "步数",
    "resting_hr": "静息心率",
    "night_wakeups": "夜醒次数",
    "hemoglobin": "血红蛋白",
    "tsh": "TSH",
    "diagnosis_code": "诊断编码",
    "diagnosis_name": "诊断名称",
    "medication": "用药",
    "risk_rule": "风险规则",
    "risk_level": "风险等级",
    "recommended_test": "推荐检查",
    "followup_days": "随访天数",
    "suppressed_cells": "抑制单元格数",
    "min_cell": "最小统计单元",
    "patient_id": "患者编号",
    "age_band": "年龄段",
    "age": "年龄",
    "sex": "性别",
    "cohort": "队列标记",
    "sleep_lt_6": "睡眠不足 6 小时",
    "steps_lt_4000": "步数不足 4000",
    "resting_hr_gt_75": "静息心率高于 75",
    "night_wakeups_gt_2": "夜醒超过 2 次",
    "hemoglobin_lt_120": "血红蛋白低于 120",
    "tsh_gt_4_2": "TSH 高于 4.2",
    "high_risk": "高风险规则",
}

VALUE_LABELS = {
    "FATIGUE_SLEEP_HR": "疲劳-睡眠-心率高风险规则",
    "FATIGUE_LIFESTYLE": "疲劳-生活方式规则",
    "sleep_study": "睡眠监测",
    "lifestyle": "生活方式干预",
}


def _humanize_text(value) -> str:
    text = str(value or "")
    if not text:
        return text
    for source in sorted(FIELD_LABELS, key=len, reverse=True):
        text = re.sub(r"\b" + re.escape(source) + r"\b", FIELD_LABELS[source], text, flags=re.IGNORECASE)
    for source, target in VALUE_LABELS.items():
        text = text.replace(source, target)
    text = re.sub(r"\bhigh\b", "高", text, flags=re.IGNORECASE)
    text = re.sub(r"\bmedium\b", "中", text, flags=re.IGNORECASE)
    text = re.sub(r"\blow\b", "低", text, flags=re.IGNORECASE)
    return text


_RUNS: dict[str, dict] = {}
_RUNS_LOCK = threading.Lock()


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _run_id() -> str:
    return "agent-" + time.strftime("%Y%m%d%H%M%S") + "-" + uuid.uuid4().hex[:6]


def _truthy(value) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def _integer(value, name: str, default: int, low: int, high: int) -> int:
    if value is None or value == "":
        return default
    try:
        result = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} 必须是整数") from None
    if result < low or result > high:
        raise ValueError(f"{name} 必须在 {low}–{high} 之间")
    return result


def _text(value, limit: int = 240) -> str:
    text = str(value or "").replace("\x00", " ").strip()
    return text[:limit]


def _normalize(payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise ValueError("请求体必须是 JSON 对象")
    scenario_id = _text(payload.get("scenario", "med"), 20) or "med"
    if scenario_id != "med":
        raise ValueError("首版只支持 med 场景")
    question = _text(payload.get("question"), MAX_QUESTION)
    if not question:
        question = "最近总是疲劳，帮我看看睡眠和运动有没有关系？"
    if payload.get("privacy_layer") is False:
        raise ValueError("Agent 控制台不支持无隐私层模式；数据只能由各参与方节点密文上传")
    for forbidden in ("envelopes", "set_a", "set_b", "set_c", "raw_demo", "sets"):
        if payload.get(forbidden) is not None:
            raise ValueError("控制台不再接收文件、明文或哈希集合；请填写三方 staged_id")
    mode = _text(payload.get("mode", "distributed"), 20).lower() or "distributed"
    if mode != "distributed":
        raise ValueError("Agent 只支持 distributed 真实三方模式")
    transport = _text(payload.get("transport", "direct"), 20).lower() or "direct"
    if transport != "direct":
        raise ValueError("Agent 只支持 direct 直传模式；控制台不接收三方集合")
    threshold = _integer(payload.get("threshold"), "threshold", 2, 1, 1000000)
    raw_capacity = payload.get("capacity_n_log", payload.get("n_log", "auto"))
    if raw_capacity in (None, "", "auto"):
        capacity_n_log = "auto"
    else:
        capacity_n_log = _integer(raw_capacity, "capacity_n_log", 8, 1, 20)
    staged = payload.get("staged")
    if not isinstance(staged, dict):
        raise ValueError("请先完成 P0/P1/P2 三方参与方上传并填写 staged_id")
    staged_ids: dict[int, str] = {}
    for role in (0, 1, 2):
        item = staged.get(str(role), staged.get(role))
        if not isinstance(item, dict):
            raise ValueError(f"缺少 P{role} 的 staged_id")
        staged_id = _text(item.get("id"), 80)
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", staged_id):
            raise ValueError(f"P{role} 的 staged_id 格式不正确")
        staged_ids[role] = staged_id
    return {
        "scenario_id": scenario_id,
        "question": question,
        "privacy_layer": True,
        "mode": mode,
        "transport": transport,
        "threshold": threshold,
        "capacity_n_log": capacity_n_log,
        "staged": staged_ids,
    }


def _audit(
    actor: str,
    action: str,
    data_scope: str,
    purpose: str,
    computation: str,
    output: str,
    permission: str,
    risk: str = "low",
    revocable: bool = True,
    extra: dict | None = None,
) -> dict:
    entry = {
        "ts": _now(),
        "actor": actor,
        "action": action,
        "data_scope": data_scope,
        "purpose": purpose,
        "computation": computation,
        "output": output,
        "permission": permission,
        "risk": risk,
        "revocable": revocable,
    }
    if extra:
        entry.update(extra)
    return entry


def _codex_llm_config() -> dict:
    """Best-effort read of the local Codex apiyi provider.

    This is opt-in via PSI_AGENT_LLM_USE_CODEX_CONFIG=1.  The value never
    leaves the server process and is never written to logs or responses.
    """
    path = os.path.expanduser("~/.codex/config.toml")
    if not os.path.isfile(path):
        return {}
    section = ""
    result: dict[str, str] = {}
    try:
        with open(path, "r", encoding="utf-8") as handle:
            for raw in handle:
                line = raw.strip()
                if line.startswith("[") and line.endswith("]"):
                    section = line[1:-1].strip()
                    continue
                match = re.match(r'^([A-Za-z0-9_.-]+)\s*=\s*"(.*)"\s*$', line)
                if not match:
                    continue
                key, value = match.group(1), match.group(2)
                if section == "model_providers.apiyi":
                    if key == "base_url":
                        result["base_url"] = value
                    elif key in {"experimental_bearer_token", "api_key"}:
                        result["api_key"] = value
                elif section == "" and key == "model":
                    result["model"] = value
    except OSError:
        return {}
    return result


_LLM_ENV_LOADED = False


def _load_llm_env_file() -> None:
    """Load demo/llm.env once so IDE, CLI and systemd share one config."""
    global _LLM_ENV_LOADED
    if _LLM_ENV_LOADED:
        return
    _LLM_ENV_LOADED = True
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "llm.env")
    if not os.path.isfile(path):
        return
    try:
        with open(path, "r", encoding="utf-8") as handle:
            for raw in handle:
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                key = key.strip()
                value = value.strip().strip('"').strip("'")
                if key and key not in os.environ:
                    os.environ[key] = value
    except OSError:
        return


def _env_int(name: str, default: int, low: int, high: int) -> int:
    try:
        return _integer(os.environ.get(name), name, default, low, high)
    except ValueError:
        return default


def llm_config() -> dict:
    _load_llm_env_file()
    config = {
        "base_url": os.environ.get("PSI_AGENT_LLM_BASE_URL", "https://api.apiyi.com/v1"),
        "api_key": os.environ.get("PSI_AGENT_LLM_API_KEY", ""),
        "model": os.environ.get("PSI_AGENT_LLM_MODEL", "gpt-5.4-mini"),
        "max_tokens": _env_int("PSI_AGENT_LLM_MAX_TOKENS", 1600, 256, 16000),
        "timeout_s": _env_int("PSI_AGENT_LLM_TIMEOUT", 45, 5, 180),
    }
    if not config["api_key"] and _truthy(os.environ.get("PSI_AGENT_LLM_USE_CODEX_CONFIG")):
        local = _codex_llm_config()
        config["base_url"] = local.get("base_url") or config["base_url"]
        config["api_key"] = local.get("api_key") or config["api_key"]
        config["model"] = local.get("model") or config["model"]
    return config


def llm_status() -> dict:
    """Report whether an LLM key is available, never the key itself."""
    config = llm_config()
    source = "none"
    if os.environ.get("PSI_AGENT_LLM_API_KEY"):
        source = "env"
    elif config["api_key"]:
        source = "codex-config"
    return {
        "configured": bool(config["api_key"]),
        "model": config["model"],
        "base_url": config["base_url"],
        "source": source,
        "max_tokens": config["max_tokens"],
        "timeout_s": config["timeout_s"],
        "codex_config_enabled": _truthy(os.environ.get("PSI_AGENT_LLM_USE_CODEX_CONFIG")),
    }


def _post_chat(config: dict, body: dict) -> str:
    url = config["base_url"].rstrip("/") + "/chat/completions"
    request = urllib.request.Request(
        url,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": "Bearer " + config["api_key"],
            "Accept": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=config.get("timeout_s", 60)) as response:
        data = json.loads(response.read().decode("utf-8"))
    choices = data.get("choices") or []
    if not choices:
        raise RuntimeError("LLM 返回没有 choices")
    content = (choices[0].get("message") or {}).get("content")
    if isinstance(content, list):
        content = "".join(
            str(part.get("text", "")) if isinstance(part, dict) else str(part)
            for part in content
        )
    if not isinstance(content, str) or not content.strip():
        raise RuntimeError("LLM 返回内容为空")
    return content


def _parse_json_content(content: str) -> dict:
    text = content.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("LLM 没有返回 JSON 对象")
    data = json.loads(text[start:end + 1])
    if not isinstance(data, dict):
        raise ValueError("LLM JSON 不是对象")
    return data


def _prompt_messages(cfg: dict, psi_result: dict | None,
                     profiles: list[dict] | None = None) -> list[dict]:
    payload = {
        "privacy_layer": True,
        "question": cfg["question"],
        "scenario": "医疗 AI 问诊风险核对",
        "allowed_evidence": EVIDENCE,
    }
    decision = (psi_result or {}).get("decision")
    intersection_size = (psi_result or {}).get("intersection_size") if decision == "accept" else None
    payload["psi"] = {
        "decision": decision,
        "intersection_size": intersection_size,
        "threshold": (psi_result or {}).get("threshold"),
        "n_log": (psi_result or {}).get("n_log"),
        "mode": (psi_result or {}).get("mode"),
        "sizes": (psi_result or {}).get("sizes"),
    }
    payload["party_profiles"] = profiles or []
    payload["field_labels"] = FIELD_LABELS
    payload["profile_boundary"] = {
        "mode": "node-local-aggregate",
        "scope": "party-local or synthetic cohort marker",
        "raw_rows_received": 0,
        "identifiers_received": False,
        "min_cell": 50,
    }
    n_values = [p.get("n") for p in (profiles or []) if isinstance(p.get("n"), int)]
    single_subject = bool(n_values) and max(n_values) <= 400
    payload["subject_mode"] = "single-subject-time-series" if single_subject else "cohort"
    payload["note"] = (
        "你收到的是三方节点本地计算的去标识化聚合统计，不是原始睡眠、活动、病历或用药记录；"
        "不能做个体诊断，也不能声称看过原始病历。未达到门限时交集大小和聚合画像都不返回。"
    )
    if single_subject:
        payload["note"] += (
            " 当前输入是同一个人的连续记录（每方 n 条/天），不是多个人组成的队列；"
            "必须写“这 N 条记录/这 N 天”，禁止写“群体”“40% 的个体”。"
        )
    else:
        payload["note"] += " 当前输入是多主体聚合画像，可以写“群体”。"
    payload["note"] += (
        " 抑制计数必须逐方引用 party_profiles[*].suppressed_cells 的实际值，"
        "禁止自行合并或编造“每方 N 个”；交叉计数必须写出 fields 中的两个字段名。"
        " 所有字段名必须使用 field_labels 中的中文名称，禁止输出 sleep_hours、resting_hr、"
        "steps、tsh、suppressed_cells、recommended_test、followup_days 等内部字段名；"
        "规则代码、检查代码和风险等级也要用中文名称。"
    )
    schema = {
        "ds": {"summary": "数据分析结论", "metrics": {"可见数据": "..."}},
        "de": {"summary": "医学证据结论", "citations": [{"title": "必须来自 allowed_evidence", "source": "..."}]},
        "hc": {"summary": "健康教练建议", "actions": ["不超过 4 条"]},
    }
    system = (
        "你是个人健康 Agent 演示中的协调器。你不能做临床诊断，不能声称看过原始病历，"
        "不能编造论文或指南。只根据用户提供的聚合统计给出健康管理建议；"
        "数字只能来自输入 JSON，禁止编造。输入是单一个体连续记录时必须用“记录/天”，"
        "不得写成“群体/个体”；字段名必须使用 field_labels 的中文名称，"
        "禁止出现 snake_case 字段名或英文代码；持续或严重症状必须建议就医。"
        "只输出一个 JSON 对象，不要 Markdown，不要额外解释。"
    )
    user = (
        "请生成 DS、DE、HC 三个 Agent 的输出。DE 的 citations 只能从 allowed_evidence 选择；"
        "如果无法匹配，就返回空数组。JSON 结构：" + json.dumps(schema, ensure_ascii=False) +
        "\n输入：" + json.dumps(payload, ensure_ascii=False)
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def _call_llm(cfg: dict, psi_result: dict | None,
              profiles: list[dict] | None = None) -> tuple[dict, dict]:
    config = llm_config()
    meta = {
        "provider": "apiyi",
        "model": config["model"],
        "fallback": False,
        "latency_ms": None,
    }
    if not config["api_key"]:
        meta["fallback"] = True
        meta["error"] = "未配置 LLM API Key"
        return _fallback_agents(cfg, psi_result, profiles), meta
    started = time.time()
    body = {
        "model": config["model"],
        "messages": _prompt_messages(cfg, psi_result, profiles),
        "temperature": 0.2,
        "max_tokens": config["max_tokens"],
        "response_format": {"type": "json_object"},
    }

    def _attempt(payload: dict) -> str:
        try:
            return _post_chat(config, payload)
        except urllib.error.HTTPError as exc:
            if exc.code not in {400, 422}:
                raise
            retry = dict(payload)
            retry.pop("response_format", None)
            return _post_chat(config, retry)

    try:
        data = None
        last_error = None
        for attempt in range(2):
            try:
                content = _attempt(body)
                data = _parse_json_content(content)
                break
            except Exception as exc:  # noqa: BLE001 - one controlled retry
                last_error = exc
                if attempt == 0:
                    body["max_tokens"] = min(16000, int(body["max_tokens"]) * 2)
                    continue
                raise last_error
        agents = _normalize_agents(data)
        meta["latency_ms"] = int((time.time() - started) * 1000)
        return agents, meta
    except Exception as exc:  # noqa: BLE001 - demo must degrade gracefully
        meta["fallback"] = True
        meta["latency_ms"] = int((time.time() - started) * 1000)
        meta["error"] = (type(exc).__name__ + ": " + str(exc))[:180]
        return _fallback_agents(cfg, psi_result, profiles), meta


def _match_evidence(title: str) -> dict | None:
    wanted = _text(title, 160).lower()
    if not wanted:
        return None
    for item in EVIDENCE:
        current = item["title"].lower()
        if wanted in current or current in wanted:
            return dict(item)
    return None


def _normalize_agents(data: dict) -> dict:
    result = {}
    for key in ("ds", "de", "hc"):
        section = data.get(key) if isinstance(data.get(key), dict) else {}
        summary = _humanize_text(_text(section.get("summary"), 1200))
        if not summary:
            raise ValueError(f"LLM 输出缺少 {key}.summary")
        result[key] = {"summary": summary}
    ds = data.get("ds") if isinstance(data.get("ds"), dict) else {}
    metrics = ds.get("metrics") if isinstance(ds.get("metrics"), dict) else {}
    result["ds"]["metrics"] = {
        _humanize_text(_text(k, 40)): _humanize_text(_text(v, 120))
        for k, v in list(metrics.items())[:6]
    }
    de = data.get("de") if isinstance(data.get("de"), dict) else {}
    citations = []
    for item in (de.get("citations") or [])[:3]:
        title = item.get("title") if isinstance(item, dict) else item
        matched = _match_evidence(str(title or ""))
        if matched:
            citations.append(matched)
        else:
            fallback = dict(EVIDENCE[0])
            fallback["note"] = "模型引用未在预置清单中，已替换为可核验条目。"
            citations.append(fallback)
    result["de"]["citations"] = citations
    hc = data.get("hc") if isinstance(data.get("hc"), dict) else {}
    result["hc"]["actions"] = [
        _humanize_text(_text(item, 180))
        for item in (hc.get("actions") or [])[:4]
        if _text(item, 180)
    ]
    return result


def _profile_map(profiles: list[dict] | None) -> dict[int, dict]:
    result: dict[int, dict] = {}
    for item in profiles or []:
        if not isinstance(item, dict):
            continue
        try:
            role = int(item.get("role"))
        except (TypeError, ValueError):
            continue
        if item.get("available", True):
            result[role] = item
    return result


def _metric(profile: dict, group: str, key: str) -> dict:
    value = (profile.get(group) or {}).get(key)
    return value if isinstance(value, dict) else {}


def _fmt_pct(value) -> str:
    try:
        return f"{float(value):.1f}%"
    except (TypeError, ValueError):
        return "—"


def _fmt_num(value, digits: int = 2) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "—"
    text = f"{number:,.{digits}f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


def _fmt_signed(value, digits: int = 2) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "—"
    return ("+" if number >= 0 else "-") + _fmt_num(abs(number), digits)


def _trend_text(profile: dict, specs: list[tuple[str, str, int]]) -> str:
    trends = profile.get("trends") or {}
    parts = []
    for key, label, digits in specs:
        item = trends.get(key)
        if not isinstance(item, dict):
            continue
        unit = str(item.get("unit") or "")
        parts.append(
            f"{label} {_fmt_num(item.get('first'), digits)}→{_fmt_num(item.get('second'), digits)}"
            f"{unit}（{_fmt_signed(item.get('delta'), digits)}）"
        )
    if not parts:
        return ""
    return f"这 {int(profile.get('n') or 0)} 条记录的后半程相对前半程：" + "；".join(parts) + "。"


def _profile_ds(profile_map: dict[int, dict], threshold: int) -> tuple[str, dict]:
    lines: list[str] = []
    metrics: dict[str, str] = {"可见数据": "三方节点本地聚合画像", "门限": str(threshold)}
    p0 = profile_map.get(0, {})
    p1 = profile_map.get(1, {})
    p2 = profile_map.get(2, {})
    if p0:
        sleep = _metric(p0, "metrics", "sleep_hours")
        sleep_low = _metric(p0, "metrics", "sleep_lt_6")
        steps = _metric(p0, "metrics", "steps")
        steps_low = _metric(p0, "metrics", "steps_lt_4000")
        heart = _metric(p0, "metrics", "resting_hr")
        heart_high = _metric(p0, "metrics", "resting_hr_gt_75")
        lines.append(
            f"P0 可穿戴 {int(p0.get('n') or 0):,} 条：睡眠均值 {_fmt_num(sleep.get('mean'))}h，"
            f"睡眠<6h 占 {_fmt_pct(sleep_low.get('pct'))}；日均步数 {_fmt_num(steps.get('mean'), 0)}，"
            f"步数<4,000 占 {_fmt_pct(steps_low.get('pct'))}；静息心率均值 {_fmt_num(heart.get('mean'))} bpm，"
            f"心率>75 占 {_fmt_pct(heart_high.get('pct'))}。"
        )
        metrics.update({
            "P0 记录数": f"{int(p0.get('n') or 0):,}",
            "P0 睡眠均值": f"{_fmt_num(sleep.get('mean'))} h",
            "P0 睡眠<6h": _fmt_pct(sleep_low.get('pct')),
            "P0 步数均值": _fmt_num(steps.get('mean'), 0),
            "P0 心率均值": f"{_fmt_num(heart.get('mean'))} bpm",
        })
        corr = p0.get("correlations") or {}
        if corr.get("sleep_hours__steps") is not None:
            value = corr["sleep_hours__steps"]
            metrics["P0 睡眠-步数相关"] = f"r={value}"
            direction = "正相关" if float(value) > 0.1 else ("负相关" if float(value) < -0.1 else "接近无相关")
            lines.append(f"P0 记录层面睡眠与步数呈{direction}（r={value}），只能说明趋势，不能推断个人因果。")
        trend_line = _trend_text(p0, [
            ("sleep_hours", "睡眠", 2),
            ("steps", "步数", 0),
            ("resting_hr", "静息心率", 1),
            ("night_wakeups", "夜醒", 1),
        ])
        if trend_line:
            lines.append(trend_line)
    if p1:
        hb = _metric(p1, "metrics", "hemoglobin")
        hb_low = _metric(p1, "metrics", "hemoglobin_lt_120")
        tsh = _metric(p1, "metrics", "tsh")
        tsh_high = _metric(p1, "metrics", "tsh_gt_4_2")
        lines.append(
            f"P1 化验 {int(p1.get('n') or 0):,} 条：Hb 均值 {_fmt_num(hb.get('mean'))} g/L，"
            f"Hb<120 占 {_fmt_pct(hb_low.get('pct'))}；TSH 均值 {_fmt_num(tsh.get('mean'))} mIU/L，"
            f"TSH>4.2 占 {_fmt_pct(tsh_high.get('pct'))}。"
        )
        trend_line = _trend_text(p1, [("hemoglobin", "Hb", 1), ("tsh", "TSH", 2)])
        if trend_line:
            lines.append(trend_line)
        metrics.update({
            "P1 记录数": f"{int(p1.get('n') or 0):,}",
            "P1 Hb<120": _fmt_pct(hb_low.get('pct')),
            "P1 TSH>4.2": _fmt_pct(tsh_high.get('pct')),
        })
    if p2:
        high = _metric(p2, "metrics", "high_risk")
        lines.append(
            f"P2 规则 {int(p2.get('n') or 0):,} 条：高风险规则命中占 {_fmt_pct(high.get('pct'))}。"
        )
        metrics.update({
            "P2 记录数": f"{int(p2.get('n') or 0):,}",
            "P2 高风险规则": _fmt_pct(high.get('pct')),
        })
    if not lines:
        lines.append("三方没有提供可分析的聚合字段；只能确认门限结论。")
    metrics["原始记录"] = "未接收"
    metrics["分析口径"] = "群体相关，不是个体诊断"
    return " ".join(lines), metrics


def _pct(profile: dict, key: str) -> float:
    try:
        return float(_metric(profile, "metrics", key).get("pct") or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _profile_findings(profile_map: dict[int, dict]) -> list[dict[str, str]]:
    """Turn aggregate metrics into explainable, non-diagnostic signals."""
    findings: list[dict[str, str]] = []
    p0 = profile_map.get(0, {})
    p1 = profile_map.get(1, {})
    p2 = profile_map.get(2, {})
    if p0:
        sleep_low = _pct(p0, "sleep_lt_6")
        steps_low = _pct(p0, "steps_lt_4000")
        if sleep_low >= 30:
            findings.append({"key": "sleep", "label": f"睡眠<6h 占 {_fmt_pct(sleep_low)}"})
        if steps_low >= 30:
            findings.append({"key": "activity", "label": f"步数<4,000 占 {_fmt_pct(steps_low)}"})
    if p1:
        hb_low = _pct(p1, "hemoglobin_lt_120")
        tsh_high = _pct(p1, "tsh_gt_4_2")
        if hb_low >= 10:
            findings.append({"key": "anemia", "label": f"Hb<120 占 {_fmt_pct(hb_low)}"})
        if tsh_high >= 5:
            findings.append({"key": "thyroid", "label": f"TSH>4.2 占 {_fmt_pct(tsh_high)}"})
    if p2:
        high_risk = _pct(p2, "high_risk")
        if high_risk >= 50:
            findings.append({"key": "high_risk", "label": f"高风险规则占 {_fmt_pct(high_risk)}"})
    return findings


def _fallback_agents(cfg: dict, psi_result: dict | None,
                     profiles: list[dict] | None = None) -> dict:
    question = cfg.get("question") or ""
    lower = question.lower()
    wants_sleep = any(key in lower for key in ("睡眠", "失眠", "入睡", "熬夜", "睡"))
    wants_exercise = any(key in lower for key in ("运动", "活动", "锻炼", "步数", "久坐"))
    decision = (psi_result or {}).get("decision")
    profile_map = _profile_map(profiles)
    if decision == "accept":
        count = (psi_result or {}).get("intersection_size")
        if profile_map:
            ds_summary, ds_metrics = _profile_ds(profile_map, int((psi_result or {}).get("threshold") or 0))
            ds_summary = (
                f"隐私层返回：共同风险标签 {count} 条，门限 k={(psi_result or {}).get('threshold')}，结论 accept。"
                + ds_summary
            )
        else:
            ds_summary = (
                f"隐私层只返回聚合结果：共同风险标签 {count} 条，门限 k={(psi_result or {}).get('threshold')}，"
                "结论为 accept。三方没有提供白名单分析字段，DS Agent 只能确认规模和门限，不能做趋势分析。"
            )
            ds_metrics = {
                "可见数据": "聚合结果",
                "交集条数": count,
                "门限": (psi_result or {}).get("threshold"),
                "结论": "accept",
                "原始记录": "未接收",
                "分析能力": "未提供分析字段",
            }
    else:
        ds_summary = (
            f"隐私层只返回门限结论：未达到 k={(psi_result or {}).get('threshold')}，协议输出 ⊥。"
            "聚合画像被保留在节点侧，未释放给控制台或 Agent。"
        )
        ds_metrics = {
            "可见数据": "门限结论",
            "交集大小": "⊥",
            "门限": (psi_result or {}).get("threshold"),
            "结论": "reject",
            "原始记录": "未接收",
        }
    citations = []
    findings = _profile_findings(profile_map)
    finding_keys = {item["key"] for item in findings}
    if wants_sleep or "sleep" in finding_keys:
        citations.extend([dict(EVIDENCE[0]), dict(EVIDENCE[2])])
    if wants_exercise or "activity" in finding_keys:
        citations.append(dict(EVIDENCE[1]))
    if "anemia" in finding_keys:
        citations.append(dict(EVIDENCE[4]))
    if "thyroid" in finding_keys:
        citations.append(dict(EVIDENCE[5]))
    if "high_risk" in finding_keys:
        citations.append(dict(EVIDENCE[3]))
    if not citations:
        citations = [dict(EVIDENCE[0]), dict(EVIDENCE[1])]
    unique = []
    seen = set()
    for item in citations:
        if item["title"] in seen:
            continue
        seen.add(item["title"])
        unique.append(item)
    citations = unique
    focus = []
    if wants_sleep:
        focus.append("睡眠时长与入睡时间")
    if wants_exercise:
        focus.append("日常活动量与久坐时间")
    focus_text = "、".join(focus) if focus else "作息、活动与症状变化"
    actions = [f"连续记录 1–2 周的{focus_text}，形成可带到门诊的趋势记录。"]
    if wants_sleep:
        actions.append("固定起床时间，避免长期熬夜；成年人通常建议每晚 7–9 小时睡眠。")
    if wants_exercise:
        actions.append("从每周 3 次、每次 20–30 分钟的轻度活动开始，逐步增加，避免突然加量。")
    if "sleep" in finding_keys:
        actions.append("共同队列睡眠不足比例偏高，建议优先开展睡眠卫生教育，并对持续失眠者安排睡眠门诊评估。")
    if "activity" in finding_keys:
        actions.append("共同队列低活动比例偏高，建议分层设定每周活动目标，并记录久坐时长。")
    if "anemia" in finding_keys:
        actions.append("Hb<120 比例提示贫血筛查信号，建议结合铁代谢、饮食和慢性失血史安排复查。")
    if "thyroid" in finding_keys:
        actions.append("TSH>4.2 比例提示甲状腺复查信号，建议联合 FT4 和症状记录进行复核。")
    if "high_risk" in finding_keys:
        actions.append("高风险规则占比较高，建议按风险等级安排随访优先级，而不是只做统一宣教。")
    actions.append("如果疲劳持续或加重，或伴随胸闷、心悸、明显体重变化、持续失眠，尽快就医。")
    finding_text = "；".join(item["label"] for item in findings) if findings else ""
    return {
        "ds": {"summary": ds_summary, "metrics": ds_metrics},
        "de": {
            "summary": (
                (f"本地规则 + 聚合证据检索：共同队列显示 {finding_text}。围绕“{_text(question, 60)}”，"
                 "睡眠、活动、贫血和甲状腺因素都可能与持续疲劳相关；这些是群体信号，不能据此做个体诊断。")
                if findings else
                (f"本地规则：围绕“{_text(question, 60)}”检索到的证据只支持一般性结论——"
                 "睡眠、活动和疲劳可能相关，但单次聚合结果不足以判断原因；持续疲劳需要结合病史和检查。")
            ),
            "citations": citations,
        },
        "hc": {
            "summary": (
                f"根据聚合画像，共同队列主要信号为：{finding_text}。建议按信号分层管理：先做生活方式与睡眠干预，同时对贫血、甲状腺和高风险人群安排针对性复查。"
                if findings else
                f"先从{focus_text}做两周记录，再根据趋势调整；如果疲劳持续或加重，建议就医。"
            ),
            "actions": actions,
        },
    }


CONTRAST_FIELDS = [
    {
        "party": "患者 / 个人健康档案",
        "node": "P0",
        "fields": [
            {"label": "睡眠时长", "value": "5.1 h（近 7 天均值）"},
            {"label": "入睡时间", "value": "01:40（近 7 天中位数）"},
            {"label": "静息心率", "value": "78 bpm"},
            {"label": "日均步数", "value": "3,120 步"},
            {"label": "用药记录", "value": "未记录"},
            {"label": "过敏史", "value": "青霉素"},
        ],
    },
    {
        "party": "医院 / 电子病历库",
        "node": "P1",
        "fields": [
            {"label": "门诊记录", "value": "2026-10 乏力待查"},
            {"label": "检验结果", "value": "血红蛋白 118 g/L"},
            {"label": "诊断标签", "value": "睡眠障碍风险 / 贫血待排"},
            {"label": "近 30 天用药", "value": "铁剂"},
            {"label": "过敏史", "value": "青霉素"},
        ],
    },
    {
        "party": "AI 问诊服务 / 规则库",
        "node": "P2",
        "fields": [
            {"label": "风险规则", "value": "疲劳 + 睡眠 < 6h + 静息心率 > 75"},
            {"label": "规则命中", "value": "3 条"},
            {"label": "建议复查", "value": "血常规 / 甲状腺功能"},
        ],
    },
]


def _contrast_field_count() -> int:
    return sum(len(party["fields"]) for party in CONTRAST_FIELDS)


def _contrast_agents(cfg: dict) -> dict:
    total = _contrast_field_count()
    return {
        "ds": {
            "summary": (
                f"无隐私层对照：DS 直接读取 {total} 个原始字段，"
                "可以看到睡眠 5.1h、静息心率 78bpm、日均 3120 步、门诊乏力待查、铁剂用药和青霉素过敏。"
                "这些明细足以还原个人健康画像。"
            ),
            "metrics": {
                "可见数据": "原始明细",
                "字段数": str(total),
                "睡眠": "5.1 h",
                "静息心率": "78 bpm",
            },
        },
        "de": {
            "summary": "睡眠不足、活动量偏低与持续疲劳可能相关；贫血待排和铁剂用药需要结合复查判断。",
            "citations": [dict(EVIDENCE[0]), dict(EVIDENCE[1]), dict(EVIDENCE[2])],
        },
        "hc": {
            "summary": "无隐私层时建议会引用具体个人记录；有隐私层时只能得到共同风险标签数或 ⊥。",
            "actions": [
                "先复查血常规和甲状腺功能，排除贫血、甲状腺问题。",
                "连续两周记录睡眠、步数和白天疲劳评分。",
                "如果出现胸闷、心悸或明显体重变化，尽快就医。",
            ],
        },
    }


def contrast(payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise ValueError("请求体必须是 JSON 对象")
    question = _text(payload.get("question"), MAX_QUESTION)
    if not question:
        question = "最近总是疲劳，帮我看看睡眠和运动有没有关系？"
    threshold = _integer(payload.get("threshold"), "threshold", 2, 1, 1000000)
    for forbidden in ("staged", "envelopes", "set_a", "set_b", "set_c", "sets"):
        if payload.get(forbidden) is not None:
            raise ValueError("无隐私层对照只使用内置合成数据，不接收任何参与方数据")
    if payload.get("privacy_layer") is not False:
        raise ValueError("该接口只用于 privacy_layer=false 的合成对照")
    run_id = _run_id()
    started = time.time()
    total = _contrast_field_count()
    audit = [
        _audit(
            "DS Agent", "read_raw",
            "患者睡眠/活动/心率、医院门诊/用药/过敏、AI 风险规则",
            question, "无隐私层：Agent 直接读取三方原始明细",
            f"看到 {total} 个原始字段，可还原个人健康画像",
            "无隐私层 · 数据被直接拿走", risk="high", revocable=False,
        ),
        _audit(
            "DE Agent", "read_raw",
            "医院病历标签、检验结果、用药与过敏记录",
            question, "无隐私层：检索时携带原始病历上下文",
            "证据检索会暴露具体疾病与用药", "无隐私层 · 高风险", risk="high", revocable=False,
        ),
        _audit(
            "Orchestrator", "output",
            "三方原始明细", question, "Agent 协作输出",
            "结论可包含具体睡眠时长、心率、门诊、用药和过敏信息",
            "无隐私层 · 结果不可撤销", risk="high", revocable=False,
        ),
    ]
    agents = _contrast_agents({"question": question})
    response = {
        "run_id": run_id,
        "ts": _now(),
        "privacy_layer": False,
        "mode": "contrast",
        "synthetic": True,
        "question": question,
        "scenario": {
            "id": "med",
            "name": SCENARIOS["med"]["name"],
            "party_a": SCENARIOS["med"]["party_a"],
            "party_b": SCENARIOS["med"]["party_b"],
            "party_c": SCENARIOS["med"]["party_c"],
            "threshold_label": SCENARIOS["med"]["threshold_label"],
        },
        "psi": {
            "decision": "not_run",
            "intersection_size": None,
            "threshold": threshold,
            "mode": "contrast",
            "parties": 3,
            "protocol": "未运行 PSI（无隐私层对照）",
        },
        "contrast": {
            "raw_visible": CONTRAST_FIELDS,
            "raw_field_count": total,
            "with_privacy": {
                "label": "有隐私层",
                "raw_fields": 0,
                "visible": "共同风险标签 3 条（示例，达到 k=2）或 ⊥",
                "source": "Qin-3 三方概率门限 PSI",
            },
            "without_privacy": {
                "label": "没有隐私层",
                "raw_fields": total,
                "visible": f"三方原始健康字段 {total} 个（合成）",
                "source": "控制台 / Agent 直接读取",
            },
        },
        "agents": agents,
        "audit": audit,
        "llm": {"provider": "builtin", "model": "local-contrast-template", "fallback": True, "latency_ms": 0},
        "latency_ms": int((time.time() - started) * 1000),
        "disclaimer": "无隐私层对照只使用内置合成数据，不接收任何真实上传；仅用于说明隐私层的价值。",
    }
    summary = {
        "run_id": run_id,
        "ts": response["ts"],
        "privacy_layer": False,
        "decision": "not_run",
        "intersection_size": None,
        "threshold": threshold,
        "revoked": False,
        "llm_fallback": True,
        "audit_count": len(audit),
    }
    with _RUNS_LOCK:
        _RUNS[run_id] = {"summary": summary, "audit": audit}
        if len(_RUNS) > MAX_RUNS:
            oldest = sorted(_RUNS.items(), key=lambda item: item[1]["summary"]["ts"])[: len(_RUNS) - MAX_RUNS]
            for key, _ in oldest:
                _RUNS.pop(key, None)
    return response


def run_agent(payload: dict, psi_executor, profile_loader=None) -> dict:
    cfg = _normalize(payload)
    run_id = _run_id()
    started = time.time()
    timings = {"profiles_s": 0.0, "psi_s": 0.0, "llm_s": 0.0, "total_s": 0.0}
    audit = []
    audit.append(_audit(
        "Participants", "encrypted_upload",
        "P0/P1/P2 各自的本地文件", cfg["question"],
        "参与方浏览器先做 SHA-256，再用各自节点公钥封装成密文信封",
        "控制台只收到 3 个 staged_id；未收到明文、原始哈希或信封",
        "每个节点只暂存本角色哈希", risk="low",
    ))
    audit.append(_audit(
        "Orchestrator", "authorize",
        "患者健康标签 / 医院病历标签 / AI 风险规则",
        cfg["question"], "任务绑定授权；只允许返回交集条数或 ⊥", "允许执行",
        "任务绑定 · staged_id 运行后失效", risk="low",
    ))
    staged_refs = {str(role): {"id": staged_id} for role, staged_id in cfg["staged"].items()}
    profile_result: dict = {"profiles": [], "boundary": {}}
    profile_error = ""
    profile_started = time.time()
    if profile_loader is not None:
        try:
            loaded = profile_loader(staged_refs, cfg["scenario_id"])
            if isinstance(loaded, dict):
                profile_result = loaded
        except Exception as exc:  # noqa: BLE001 - PSI can still run without profiles
            profile_error = (type(exc).__name__ + ": " + str(exc))[:180]
    timings["profiles_s"] = time.time() - profile_started
    psi_payload = {
        "run_id": run_id,
        "scenario": cfg["scenario_id"],
        "mode": "distributed",
        "transport": cfg["transport"],
        "threshold": cfg["threshold"],
        "capacity_n_log": cfg["capacity_n_log"],
        "staged": staged_refs,
    }
    psi_started = time.time()
    try:
        raw = psi_executor(psi_payload)
    except Exception as exc:  # noqa: BLE001 - surface a concise demo error
        raise ValueError(str(exc)) from None
    timings["psi_s"] = time.time() - psi_started
    if not isinstance(raw, dict) or raw.get("mode") != "distributed":
        raise ValueError("三方编排没有返回 distributed 结果")
    privacy = raw.get("privacy") or {}
    if privacy.get("coordinator_received_sets") is not False:
        raise ValueError("编排结果未证明控制台零集合；拒绝展示")
    decision = str(raw.get("decision") or "reject")
    intersection_size = int(raw.get("intersection_size") or 0) if decision == "accept" else None
    sizes = {
        "a": int(raw.get("size_a") or 0),
        "b": int(raw.get("size_b") or 0),
        "c": int(raw.get("size_c") or 0),
    }
    topology = raw.get("topology") or []
    psi_result = {
        "decision": decision,
        "intersection_size": intersection_size,
        "threshold": int(raw.get("threshold") or cfg["threshold"]),
        "n_log": int(raw.get("n_log") or 0),
        "mode": "distributed",
        "parties": 3,
        "metrics": raw.get("metrics") or {},
        "source": raw.get("source") or "真实 Qin-3 三方概率门限 PSI",
        "protocol": raw.get("protocol") or "myPSI-Qin-3 三方概率门限 PSI",
        "topology": topology,
        "stages": raw.get("stages") or [],
        "sizes": sizes,
        "wall_s": raw.get("wall_s"),
        "transport": cfg["transport"],
    }
    audit.append(_audit(
        "PrivacyLayer", "compute",
        "P0/P1/P2 各自节点内的 32-hex 哈希", cfg["question"],
        "真实 Qin-3 三方概率门限 PSI；控制台不持有集合",
        (f"交集 {intersection_size} 条，达到 k={psi_result['threshold']}" if decision == "accept"
         else f"未达到 k={psi_result['threshold']}，输出 ⊥"),
        "只返回交集条数或 ⊥", risk="low",
        extra={"sizes": sizes},
    ))
    audit.append(_audit(
        "PrivacyLayer", "output",
        "聚合结果", cfg["question"], "count-only 输出",
        (f"count={intersection_size} / threshold={psi_result['threshold']}" if decision == "accept"
         else f"decision=⊥ / threshold={psi_result['threshold']}"),
        "不返回病历、用药、过敏或交集元素", risk="low",
    ))
    released_profiles = []
    if decision == "accept" and not profile_error:
        released_profiles = [
            item for item in (profile_result.get("profiles") or [])
            if isinstance(item, dict) and item.get("available", True)
        ]
    if released_profiles:
        available = sum(1 for item in released_profiles if item.get("available", True))
        audit.append(_audit(
            "ParticipantNodes", "aggregate",
            "P0/P1/P2 各自节点内的白名单分析字段", cfg["question"],
            "各节点本地计算聚合画像；控制台只读取均值、分位、比例、交叉计数和相关系数",
            f"{available} 个节点提供聚合画像；原始行、患者 ID、哈希、信封均未传给控制台",
            "仅聚合统计出域 · 小样本已抑制", risk="low",
            extra={"scope": "cohort/party", "min_cell": 50},
        ))
    elif profile_error:
        audit.append(_audit(
            "ParticipantNodes", "aggregate_error",
            "节点聚合画像", cfg["question"], "读取本地聚合画像失败",
            profile_error, "控制台未收到原始数据", risk="low",
        ))
    llm_started = time.time()
    agents, llm_meta = _call_llm(cfg, psi_result, released_profiles)
    timings["llm_s"] = time.time() - llm_started
    timings["total_s"] = time.time() - started
    audit.append(_audit(
        "HC Agent", "output",
        "聚合结果",
        cfg["question"], "Agent 协作输出",
        "DS / DE / HC 建议已生成",
        "任务绑定 · 仅用于演示", risk="low",
    ))
    scenario = SCENARIOS["med"]
    upload = {
        "mode": "distributed-direct-envelope",
        "parties": 3,
        "participant_upload": "participant browser SHA-256 + node public-key envelope",
        "plaintext_uploaded": False,
        "coordinator_received_sets": False,
        "coordinator_received_hashes": False,
        "coordinator_received_envelopes": False,
        "node_keeps": "本角色 32-hex 哈希 + 白名单分析字段，运行结束后清理",
        "profile_mode": "node-local-aggregate",
        "profiles_released": bool(released_profiles),
        "participant_nodes": [
            {
                "role": int(item.get("role", 0)),
                "node": item.get("node", ""),
                "url": item.get("url", ""),
                "input_count": item.get("input_count"),
            }
            for item in topology
        ],
    }
    response = {
        "run_id": run_id,
        "ts": _now(),
        "privacy_layer": True,
        "question": cfg["question"],
        "scenario": {
            "id": "med",
            "name": scenario["name"],
            "party_a": scenario["party_a"],
            "party_b": scenario["party_b"],
            "party_c": scenario["party_c"],
            "threshold_label": scenario["threshold_label"],
        },
        "psi": psi_result,
        "profiles": released_profiles,
        "profile_boundary": {
            "mode": "node-local-aggregate",
            "released": bool(released_profiles),
            "withheld": bool(decision != "accept" or profile_error or not released_profiles),
            "reason": (
                "decision_reject" if decision != "accept"
                else "profile_error" if profile_error
                else "no_profile_fields" if not released_profiles
                else "released"
            ),
            "raw_rows_to_demo": 0,
            "raw_hashes_to_demo": False,
            "identifiers_in_profiles": False,
            "min_cell": 50,
            "error": profile_error,
            **(profile_result.get("boundary") or {}),
        },
        "upload": upload,
        "agents": agents,
        "audit": audit,
        "llm": llm_meta,
        "timings": {key: round(value, 3) for key, value in timings.items()},
        "latency_ms": int((time.time() - started) * 1000),
        "disclaimer": "本演示只使用合成数据，不构成诊断或治疗建议；持续或严重症状请就医。",
    }
    summary = {
        "run_id": run_id,
        "ts": response["ts"],
        "privacy_layer": True,
        "decision": psi_result.get("decision"),
        "intersection_size": psi_result.get("intersection_size") if psi_result.get("decision") == "accept" else None,
        "threshold": cfg["threshold"],
        "revoked": False,
        "llm_fallback": bool(llm_meta.get("fallback")),
        "audit_count": len(audit),
        "profiles_available": bool(released_profiles),
        "profile_scope": (released_profiles[0].get("scope") if released_profiles else "none"),
    }
    with _RUNS_LOCK:
        _RUNS[run_id] = {"summary": summary, "audit": audit}
        if len(_RUNS) > MAX_RUNS:
            oldest = sorted(_RUNS.items(), key=lambda item: item[1]["summary"]["ts"])[: len(_RUNS) - MAX_RUNS]
            for key, _ in oldest:
                _RUNS.pop(key, None)
    return response


def history(limit: int = 20) -> list[dict]:
    try:
        count = max(1, min(20, int(limit)))
    except (TypeError, ValueError):
        count = 20
    with _RUNS_LOCK:
        runs = [dict(item["summary"]) for item in _RUNS.values()]
    runs.sort(key=lambda item: item.get("ts", ""), reverse=True)
    return runs[:count]


def revoke(run_id: str) -> dict:
    value = _text(run_id, 80)
    if not value:
        raise ValueError("run_id 不能为空")
    with _RUNS_LOCK:
        item = _RUNS.get(value)
        if not item:
            raise ValueError("找不到该运行记录")
        if not item["summary"].get("revoked"):
            item["summary"]["revoked"] = True
            item["audit"].append(_audit(
                "Orchestrator", "revoke",
                "该次运行的全部数据范围", "用户撤销授权",
                "标记权限失效；演示级撤销", "结果不再可用", "已撤销", risk="low",
            ))
        return {"ok": True, "run_id": value, "revoked": True, "audit": item["audit"]}

"""Component manifest and a tiny in-process registry for the PSI demo."""

from __future__ import annotations

import hashlib
import io
import json
import glob
import os
import re
import threading
import time
import zipfile
from copy import deepcopy
from typing import Any

import limits as runtime_limits

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MANIFEST_PATH = os.path.join(ROOT, "component", "component.json")
REGISTRY_PATH = os.path.join(ROOT, "data", "component-registry.json")
REPORT_PATH = os.path.join(ROOT, "data", "batch-report.json")
PSI2P_REPORT_PATH = os.path.join(ROOT, "data", "psi2p-tls-report.json")

_LOCK = threading.Lock()
_CACHE: dict[str, Any] = {"mtime": 0.0, "manifest": None}

REQUIRED = ("name", "version", "protocol", "roles", "inputs", "outputs")


def _load() -> dict[str, Any]:
    try:
        mtime = os.path.getmtime(MANIFEST_PATH)
    except OSError as exc:
        raise RuntimeError(f"组件清单不存在：{MANIFEST_PATH}") from exc
    with _LOCK:
        if _CACHE["manifest"] is not None and _CACHE["mtime"] == mtime:
            return dict(_CACHE["manifest"])
        with open(MANIFEST_PATH, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
        if not isinstance(payload, dict):
            raise RuntimeError("component.json 必须是 JSON 对象")
        missing = [key for key in REQUIRED if key not in payload]
        if missing:
            raise RuntimeError("component.json 缺少字段：" + ", ".join(missing))
        _CACHE["mtime"] = mtime
        _CACHE["manifest"] = payload
        return dict(payload)


def _named_path(name: str) -> str:
    value = str(name or "").strip()
    if not value or value == "ptpsi-qin3":
        return MANIFEST_PATH
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", value):
        raise ValueError("组件名不合法")
    path = os.path.join(os.path.dirname(MANIFEST_PATH), value + ".json")
    if not os.path.isfile(path):
        raise ValueError(f"未知组件 {value}")
    return path


def _read_manifest(path: str) -> dict[str, Any]:
    with open(path, "r", encoding="utf-8") as handle:
        payload = json.load(handle)
    if not isinstance(payload, dict):
        raise RuntimeError(f"{path} 必须是 JSON 对象")
    missing = [key for key in REQUIRED if key not in payload]
    if missing:
        raise RuntimeError(f"{os.path.basename(path)} 缺少字段：" + ", ".join(missing))
    return payload


def list_components() -> list[dict[str, Any]]:
    items = []
    for path in sorted(glob.glob(os.path.join(os.path.dirname(MANIFEST_PATH), "*.json"))):
        try:
            payload = _read_manifest(path)
        except (OSError, ValueError, RuntimeError):
            continue
        if str(payload.get("schema", "")) != "psi-component/v1":
            continue
        items.append({
            "name": payload.get("name"),
            "display_name": payload.get("display_name"),
            "version": payload.get("version"),
            "protocol": payload.get("protocol"),
            "versions": payload.get("versions") or [],
        })
    return items


def manifest(version: str | None = None, name: str | None = None) -> dict[str, Any]:
    if name and str(name).strip() not in {"", "ptpsi-qin3"}:
        payload = deepcopy(_read_manifest(_named_path(str(name))))
        versions = payload.get("versions") or []
        available = [str(item.get("version")) for item in versions if item.get("version")]
        selected = str(version or payload.get("version") or "")
        if selected and available and selected not in available:
            raise ValueError(f"未知组件版本 {selected}；可选：{', '.join(available)}")
        payload["selected_version"] = selected or payload.get("version")
        payload["available_versions"] = available
        payload["registry"] = registry_summary()
        return payload
    payload = _load()
    versions = payload.get("versions") or []
    available = [str(item.get("version")) for item in versions if item.get("version")]
    selected = str(version or payload.get("version") or "")
    if selected and available and selected not in available:
        raise ValueError(f"未知组件版本 {selected}；可选：{', '.join(available)}")
    result = deepcopy(payload)
    result["selected_version"] = selected or result.get("version")
    result["available_versions"] = available
    live_limits = runtime_limits.limits()
    result["limits"] = {**payload.get("limits", {}), **live_limits}
    params = (result.get("inputs") or {}).get("parameters") or {}
    if isinstance(params.get("n_log"), dict):
        params["n_log"]["operational_max"] = live_limits.get("capacity_n_log", params["n_log"].get("operational_max"))
        params["n_log"]["max"] = live_limits.get("binary_supported_n_log", params["n_log"].get("max"))
    inputs = result.get("inputs") or {}
    constraints = inputs.setdefault("constraints", {})
    constraints.update({
        "parties": live_limits.get("max_parties", 3),
        "hash_bits": live_limits.get("hash_bits", 128),
        "max_items_per_party": live_limits.get("max_items_per_party"),
        "hard_max_items_per_party": live_limits.get("hard_max_items_per_party"),
        "capacity_n_log": {
            "min": 8,
            "max": live_limits.get("binary_supported_n_log", 20),
            "operational_max": live_limits.get("capacity_n_log"),
        },
        "error_policy": live_limits.get("error_policy", []),
    })
    result["registry"] = registry_summary()
    return result


def versions(name: str | None = None) -> dict[str, Any]:
    if name and str(name).strip() not in {"", "ptpsi-qin3"}:
        payload = _read_manifest(_named_path(str(name)))
        return {
            "name": payload.get("name"),
            "active": payload.get("version"),
            "versions": payload.get("versions") or [],
        }
    payload = _load()
    return {
        "name": payload.get("name"),
        "active": payload.get("version"),
        "versions": payload.get("versions") or [],
        "components": list_components(),
    }

def _read_registry() -> list[dict[str, Any]]:
    try:
        with open(REGISTRY_PATH, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
    except (OSError, json.JSONDecodeError):
        return []
    items = payload.get("components") if isinstance(payload, dict) else None
    return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []


def _write_registry(items: list[dict[str, Any]]) -> None:
    os.makedirs(os.path.dirname(REGISTRY_PATH), exist_ok=True)
    temp = REGISTRY_PATH + ".tmp"
    with open(temp, "w", encoding="utf-8") as handle:
        json.dump({"updated_at": time.strftime("%Y-%m-%d %H:%M:%S"), "components": items},
                  handle, ensure_ascii=False, indent=2)
    os.replace(temp, REGISTRY_PATH)


def _read_json(path: str) -> dict[str, Any]:
    with open(path, "r", encoding="utf-8") as handle:
        payload = json.load(handle)
    if not isinstance(payload, dict):
        raise RuntimeError(f"{os.path.basename(path)} 必须是 JSON 对象")
    return payload


def _qin3_evidence() -> dict[str, Any]:
    """Return the latest 8x100 Qin-3 acceptance report, without internal paths."""
    try:
        payload = _read_json(REPORT_PATH)
    except (OSError, json.JSONDecodeError, RuntimeError) as exc:
        return {
            "ok": False,
            "kind": "batch",
            "component": "ptpsi-qin3",
            "error": f"未找到验收报告：{exc}",
            "hint": "运行 python demo/scripts/batch_test.py --mode direct 生成 data/batch-report.json",
        }
    records = []
    for item in payload.get("records") or []:
        if not isinstance(item, dict):
            continue
        records.append({
            "group": item.get("group"),
            "scenario": item.get("scenario"),
            "sizes": item.get("sizes"),
            "common": item.get("common"),
            "threshold": item.get("threshold"),
            "expected": item.get("expected"),
            "decision": item.get("decision"),
            "intersection_size": item.get("intersection_size"),
            "wall_s": item.get("wall_s"),
            "staged_cleared": item.get("staged_cleared"),
            "passed": bool(item.get("passed")),
            "problems": item.get("problems") or [],
        })
    probe = payload.get("probe") or {}
    co_located = probe.get("co_located") or []
    co_text = "；".join(
        f"{item.get('node')} 承载 " + "/".join(f"P{role}" for role in (item.get("roles") or []))
        for item in co_located if isinstance(item, dict)
    )
    return {
        "ok": True,
        "kind": "batch",
        "component": "ptpsi-qin3",
        "source": "data/batch-report.json",
        "generated_at": payload.get("generated_at"),
        "mode": payload.get("mode"),
        "groups": payload.get("groups"),
        "size": payload.get("size"),
        "passed": payload.get("passed"),
        "failed": payload.get("failed"),
        "probe_ok": bool(probe.get("ok")),
        "physical_nodes": probe.get("physical_nodes"),
        "topology_mode": probe.get("topology_mode"),
        "co_located": co_text,
        "records": records,
        "note": (
            "真实分布式节点、8 组 × 100 条/方；前 4 组达到门限 accept，后 4 组低于门限 reject。"
            + (f" 物理拓扑：{co_text}。" if co_text else "")
        ),
    }


def _psi2p_evidence() -> dict[str, Any]:
    """Return the two-party TLS end-to-end report, without internal paths."""
    try:
        payload = _read_json(PSI2P_REPORT_PATH)
    except (OSError, json.JSONDecodeError, RuntimeError) as exc:
        return {
            "ok": False,
            "kind": "psi2p-tls",
            "component": "blazingfast-psi-2p",
            "error": f"未找到两方 TLS 验收报告：{exc}",
            "hint": "运行 python demo/scripts/psi2p_tls_check.py --control http://127.0.0.1:8787",
        }
    records = []
    for item in payload.get("records") or []:
        if not isinstance(item, dict):
            continue
        records.append({
            "transport": item.get("transport"),
            "size_a": item.get("size_a"),
            "size_b": item.get("size_b"),
            "common": item.get("common"),
            "threshold": item.get("threshold"),
            "expected": item.get("expected"),
            "decision": item.get("decision"),
            "intersection": item.get("intersection"),
            "wall_s": item.get("wall_s"),
            "tls_version": item.get("tls_version"),
            "cipher": item.get("cipher"),
            "upload_https": bool(item.get("upload_https")),
            "upload_ca": item.get("upload_ca") or "",
            "upload_envelope": bool(item.get("upload_envelope")),
            "upload_alg": item.get("upload_alg") or "",
            "mutual": bool(item.get("mutual")),
            "plaintext_loopback_only": bool(item.get("plaintext_loopback_only")),
            "staged_cleared": bool(item.get("staged_cleared")),
            "passed": bool(item.get("passed")),
            "problems": item.get("problems") or [],
        })
    return {
        "ok": True,
        "kind": "psi2p-tls",
        "component": "blazingfast-psi-2p",
        "source": "data/psi2p-tls-report.json",
        "generated_at": payload.get("generated_at"),
        "mode": payload.get("mode") or "two-party-tls",
        "groups": payload.get("groups", len(records)),
        "size": payload.get("size") or {},
        "common": payload.get("common"),
        "passed": payload.get("passed"),
        "failed": payload.get("failed"),
        "records": records,
        "note": payload.get("note") or (
            "两方 BlazingFastPSI 端到端证据：Alice/Bob 各自暂存，节点间 TLS 双向证书固定；"
            "本组件不返回交集元素，只返回基数或 ⊥。"
        ),
    }


def evidence(name: str = "") -> dict[str, Any]:
    """Dispatch acceptance evidence by component name.

    The two-party and Qin-3 components have different test plans, so returning
    one component's evidence on the other component page would be misleading.
    """
    value = str(name or "").strip()
    if value == "blazingfast-psi-2p":
        return _psi2p_evidence()
    if value in {"", "ptpsi-qin3"}:
        return _qin3_evidence()
    raise ValueError(f"未知组件 {value}")


def _adapter_readme(payload: dict[str, Any]) -> str:
    name = str(payload.get("name") or "")
    version = str(payload.get("version") or "")
    inputs = payload.get("inputs") or {}
    outputs = payload.get("outputs") or {}
    params = inputs.get("parameters") or {}
    constraints = inputs.get("constraints") or {}
    network = payload.get("network") or {}
    deployment = payload.get("deployment") or {}
    versions = payload.get("versions") or []
    lines = [
        f"# {payload.get('display_name') or name} 组件接入包",
        "",
        f"- 组件名：`{name}`",
        f"- 版本：`{version}`",
        f"- 协议：{payload.get('protocol') or '—'}",
        f"- 论文：{(payload.get('paper') or {}).get('venue') or '—'} / {(payload.get('paper') or {}).get('title') or '—'}",
        "",
        "## 输入",
        "",
    ]
    sets = inputs.get("sets") or {}
    if sets:
        lines.append(f"- 集合：{sets.get('type') or 'array'}，共 {sets.get('length') or '—'} 方；"
                     f"{(sets.get('items') or {}).get('description') or ''}")
    for key, value in sorted(params.items()):
        if not isinstance(value, dict):
            continue
        default = value.get("default")
        suffix = "" if default is None else f"，默认 `{default}`"
        lines.append(f"- 参数 `{key}`（{value.get('type') or '—'}{suffix}）：{value.get('description') or ''}")
    lines += ["", "## 输出", ""]
    for key, value in sorted(outputs.items()):
        if isinstance(value, dict):
            lines.append(f"- `{key}`（{value.get('type') or '—'}）：{value.get('description') or ''}")
    lines += ["", "## 约束与报错策略", ""]
    for key in ("parties", "input_bits", "hash_bits", "max_items_per_party", "capacity_n_log"):
        if key in constraints:
            lines.append(f"- `{key}` = `{constraints.get(key)}`")
    for item in constraints.get("error_policy") or []:
        lines.append(f"- {item}")
    lines += ["", "## 网络与隐私", ""]
    for key in ("listen_host", "bind_host_env", "role_host_env", "port_base_env"):
        if key in network:
            lines.append(f"- `{key}` = `{network.get(key)}`")
    transport = (network.get("transport_security") or {})
    if transport:
        lines.append(f"- 传输：TLS {transport.get('tls_min') or '1.2+'}，"
                     f"双向证书固定 {transport.get('mutual')}，明文口仅回环 {transport.get('plaintext_loopback_only')}")
    for key, value in (payload.get("privacy") or {}).items():
        lines.append(f"- `{key}` = `{value}`")
    lines += ["", "## 平台接入步骤", ""]
    lines.append("1. 平台读取 `component.json`，校验 `schema=psi-component/v1` 与必填字段。")
    lines.append("2. 按 `roles` 创建节点，把每一方的数据只投递到该方节点。")
    lines.append("3. 按 `inputs.parameters` 渲染初始化表单，超限时按 `error_policy` 拒绝启动。")
    lines.append("4. 调用清单中 `deployment` 的控制面接口；平台只保存任务状态和结果，不保存各方集合。")
    lines.append("5. 运行进入终态后，节点删除本角色的暂存文件；平台不接收私钥或 `demo/state/`。")
    lines += ["", "## 版本记录", ""]
    for item in versions:
        if isinstance(item, dict):
            lines.append(f"- `{item.get('version')}`（{item.get('status') or '—'}）：{item.get('changes') or ''}")
    lines += ["", "## 验收证据", ""]
    lines.append(f"- 组件页：`/component?name={name}`")
    lines.append(f"- 接口：`/api/component/evidence?name={name}`")
    lines += ["", "## 注意", ""]
    lines.append("- `component.json` 是平台适配层；协议实现在 Linux 原生二进制或节点服务中。")
    lines.append("- 私钥、证书、`demo/state/` 与节点暂存目录不进 Git、不进本接入包。")
    lines.append("- 结果默认只返回交集基数或 ⊥；交集元素是否可见由节点本地开关控制。")
    lines.append("")
    return "\n".join(lines)


def package_zip(name: str = "") -> tuple[str, bytes]:
    """Build a platform-adapter zip: manifest + adapter notes + checksums."""
    value = str(name or "").strip() or "ptpsi-qin3"
    payload = deepcopy(_read_manifest(_named_path(value)))
    version = str(payload.get("version") or "0.0.0")
    files = {
        "component.json": json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8"),
        "ADAPTER.md": _adapter_readme(payload).encode("utf-8"),
    }
    checks = "\n".join(
        f"{hashlib.sha256(blob).hexdigest()}  {filename}"
        for filename, blob in sorted(files.items())
    ) + "\n"
    files["checksums.txt"] = checks.encode("utf-8")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for filename, blob in sorted(files.items()):
            info = zipfile.ZipInfo(filename)
            info.date_time = time.localtime()[:6]
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, blob)
    return f"psi-component-{value}-{version}.zip", buffer.getvalue()


def registry_summary() -> dict[str, Any]:
    items = _read_registry()
    return {
        "count": len(items),
        "path": REGISTRY_PATH,
        "items": [
            {
                "name": item.get("name"),
                "version": item.get("version"),
                "registered_at": item.get("registered_at"),
                "registry_id": item.get("registry_id"),
            }
            for item in items[-10:]
        ],
    }


def registry_query(name: str = "", version: str = "") -> dict[str, Any]:
    """Query the demo registry by component name and/or version."""
    wanted_name = str(name or "").strip()
    wanted_version = str(version or "").strip()
    items = _read_registry()
    if wanted_name:
        items = [item for item in items if str(item.get("name", "")) == wanted_name]
    if wanted_version:
        items = [item for item in items if str(item.get("version", "")) == wanted_version]
    return {
        "count": len(items),
        "query": {"name": wanted_name, "version": wanted_version},
        "items": items,
        "available_names": sorted({str(item.get("name")) for item in _read_registry() if item.get("name")}),
        "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


def register(payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("注册请求必须是 JSON 对象")
    candidate = payload.get("manifest") if isinstance(payload.get("manifest"), dict) else payload
    missing = [key for key in REQUIRED if key not in candidate]
    if missing:
        raise ValueError("组件清单缺少字段：" + ", ".join(missing))
    name = str(candidate.get("name", "")).strip()
    version = str(candidate.get("version", "")).strip()
    if not name or not version:
        raise ValueError("组件 name/version 不能为空")
    digest = hashlib.sha256(
        json.dumps(candidate, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()[:16]
    record = {
        "name": name,
        "version": version,
        "registry_id": f"{name}@{version}:{digest}",
        "registered_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "manifest": candidate,
    }
    with _LOCK:
        items = _read_registry()
        items = [item for item in items if item.get("registry_id") != record["registry_id"]]
        items.append(record)
        _write_registry(items)
    return {
        "registered": True,
        "registry_id": record["registry_id"],
        "name": name,
        "version": version,
        "registry": registry_summary(),
    }

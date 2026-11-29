"""Component manifest and a tiny in-process registry for the PSI demo."""

from __future__ import annotations

import hashlib
import json
import glob
import os
import re
import threading
import time
from copy import deepcopy
from typing import Any

import limits as runtime_limits

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MANIFEST_PATH = os.path.join(ROOT, "component", "component.json")
REGISTRY_PATH = os.path.join(ROOT, "data", "component-registry.json")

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

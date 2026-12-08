"""Run exactly one Qin-3 role on the machine that owns that party's data.

The coordinator never needs to start all three C++ processes on one host.  A
node agent receives one role's own hash file, starts the matching binary, and
exposes only progress/status back to the control plane.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from typing import Any
from urllib import error, request
from urllib.parse import urlsplit

from orchestrator import MAX_FILE_ITEMS, MAX_N_LOG
import health_profile
import upload_crypto

ROOT = os.path.dirname(os.path.abspath(__file__))
DEMO_ROOT = os.path.dirname(ROOT)
NODE_NAME = os.environ.get("PSI_NODE_NAME", "").strip() or socket.gethostname()
ADVERTISE_HOST = os.environ.get("PSI_ADVERTISE_HOST", "").strip()
BIND_HOST = os.environ.get("PSI_BIND_HOST", "").strip()
STAGED_TTL = float(os.environ.get("PSI_STAGE_TTL", "1800"))
_PROBE_OPENER = request.build_opener(request.ProxyHandler({}))


def _node_roles() -> list[int]:
    raw = os.environ.get("PSI_NODE_ROLES", "").strip()
    roles = sorted({int(item) for item in re.split(r"[\s,]+", raw) if item in {"0", "1", "2"}})
    return roles or [0, 1, 2]


ROLES = _node_roles()

_RE_HEX32 = re.compile(r"^[0-9a-f]{32}$")
_RE_RUN_ID = re.compile(r"^[A-Za-z0-9_.-]{1,80}$")
_RE_HOST = re.compile(r"^[A-Za-z0-9_.:-]{1,255}$")
_RE_OFFLINE = re.compile(r"离线计算阶段时间\s*=\s*([\d.]+)s")
_RE_SHARE = re.compile(r"份额收发阶段时间\s*=\s*([\d.]+)s")
_RE_INTER = re.compile(r"交集计算阶段时间\s*=\s*([\d.]+)s")
_RE_TOTAL = re.compile(r"总时间\s*=\s*([\d.]+)s")
_RE_COMM = re.compile(r"Total Comm\s*=\s*([\d.]+)\s*MB")
_RE_SIZE = re.compile(r"mIntersection's size:(\d+)")
_RE_LISTEN = re.compile(r"PSI_LISTEN role=(\d) offset=(\d+) endpoint=(\S+)")

_LOCK = threading.RLock()
_RUNS: dict[str, dict[str, Any]] = {}
_STAGED: dict[str, dict[str, Any]] = {}
_POLLERS: dict[str, threading.Thread] = {}


class NodeBusy(RuntimeError):
    pass


class NodeError(RuntimeError):
    pass


def _now() -> float:
    return time.time()


def _binary() -> str:
    candidates = [
        os.environ.get("MYPSI_BIN", ""),
        os.path.join(DEMO_ROOT, "bin", "myPSI-frontend-patched"),
        os.path.join(DEMO_ROOT, "bin", "frontend"),
        os.path.expanduser("~/psi-demo/myPSI-frontend-patched"),
        os.path.expanduser("~/psi-demo/myPSI-frontend"),
    ]
    for candidate in candidates:
        if candidate and os.path.isfile(candidate):
            return candidate
    return candidates[0] if candidates[0] else ""


def _binary_ready(path: str) -> bool:
    if not path or not os.path.isfile(path):
        return False
    if os.name != "posix":
        return True
    return os.access(path, os.X_OK)


def _local_hosts() -> set[str]:
    """Host names/IPs that mean "this machine" for peer routing.

    A lab VM often reaches its own public address through NAT hairpin, which
    campus firewalls often drop.  When a role runs on the same node as its
    peer, connect over loopback instead of the advertised public address.
    """
    names = {"127.0.0.1", "localhost", socket.gethostname()}
    if ADVERTISE_HOST:
        names.add(ADVERTISE_HOST)
    try:
        names.update(socket.gethostbyname_ex(socket.gethostname())[2])
    except OSError:
        pass
    return {name for name in names if name}


def _peer_host(raw: str, extra: str = "") -> str:
    host = raw.strip()
    local = _local_hosts()
    if extra:
        local.add(extra)
    return "127.0.0.1" if host in local else host


def _normalize_set(raw: Any, label: str = "集合") -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        items = raw.splitlines()
    elif isinstance(raw, list):
        items = raw
    else:
        raise ValueError(f"{label}必须是哈希字符串或字符串数组")
    out: list[str] = []
    seen: set[str] = set()
    for item in items:
        text = str(item).strip().lower()
        if not text:
            continue
        if not _RE_HEX32.fullmatch(text):
            raise ValueError(f"{label}存在非 32 位十六进制哈希")
        if text in seen:
            continue
        seen.add(text)
        out.append(text)
        if len(out) > MAX_FILE_ITEMS:
            raise ValueError(f"{label}最多 {MAX_FILE_ITEMS:,} 条；请先抽样")
    return out


def _parse_upload_text(text: str, role: int) -> tuple[list[str], list[dict[str, Any]], dict[str, Any], str]:
    """Parse a v3 structured upload, with a legacy hash-only fallback.

    v3 is a JSON object sealed by the participant browser/CLI.  It contains
    the same element set used by PSI plus optional allow-listed health fields
    for node-local aggregation.  The control plane never sees this plaintext.
    """
    stripped = str(text or "").strip()
    if not stripped.startswith("{"):
        return _normalize_set(stripped, "本节点集合"), [], {}, "none"
    try:
        payload = json.loads(stripped)
    except json.JSONDecodeError:
        raise ValueError("加密正文不是合法 JSON，也不是换行哈希集合") from None
    if not isinstance(payload, dict):
        raise ValueError("加密正文必须是 JSON 对象")
    version = payload.get("v", payload.get("version", 0))
    if int(version or 0) not in {3} and payload.get("mode") != "elements+profile":
        raise ValueError("不支持的结构化上传版本")
    values = _normalize_set(payload.get("elements"), "本节点集合")
    records = health_profile.normalize_records(payload.get("records") or [], role)
    schema = payload.get("schema") if isinstance(payload.get("schema"), dict) else {}
    scope = str(schema.get("scope") or payload.get("scope") or "party").strip().lower()
    if scope not in {"party", "cohort"}:
        scope = "party"
    if scope == "cohort" and not any(row.get("cohort") == "shared" for row in records):
        scope = "party"
    return values, records, schema, scope


def _cleanup_staged() -> None:
    now = _now()
    with _LOCK:
        expired = [key for key, item in _STAGED.items() if item["expires_at"] <= now]
        for key in expired:
            item = _STAGED.pop(key)
            try:
                os.unlink(item["path"])
            except OSError:
                pass


def _drop_staged(staged_id: str) -> bool:
    """Delete one staged file as soon as its run reaches a terminal state."""
    if not staged_id:
        return False
    with _LOCK:
        item = _STAGED.pop(str(staged_id), None)
    if item is None:
        return False
    try:
        os.unlink(item["path"])
    except OSError:
        pass
    return True


def _stage_dir() -> str:
    """Private per-node staging directory.

    Staged sets are hashes, not plaintext, but they are still party data.  Keep
    them in a 0700 directory owned by the node account instead of dropping
    world-readable files directly into /tmp.
    """
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", NODE_NAME)[:48] or "node"
    path = os.path.join(tempfile.gettempdir(), f"psi-node-{safe}")
    os.makedirs(path, mode=0o700, exist_ok=True)
    if os.name == "posix":
        try:
            os.chmod(path, 0o700)
        except OSError:
            pass
    return path


def _cleanup_runs() -> None:
    cutoff = _now() - 3600.0
    with _LOCK:
        expired = [
            run_id for run_id, run in _RUNS.items()
            if run.get("state") not in {"starting", "running"}
            and (run.get("ended_at") or run.get("started_at") or 0) < cutoff
        ]
        removed = [_RUNS.pop(run_id) for run_id in expired]
    for run in removed:
        shutil.rmtree(run.get("run_dir") or "", ignore_errors=True)


def stage(payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("请求体必须是 JSON 对象")
    role = payload.get("role")
    if role in (None, ""):
        raise ValueError("必须指定本节点角色 role=0/1/2")
    try:
        role = int(role)
    except (TypeError, ValueError):
        raise ValueError("role 必须是 0/1/2") from None
    if role not in (0, 1, 2):
        raise ValueError("role 必须是 0/1/2")
    if role not in ROLES:
        raise ValueError(f"本节点未配置角色 P{role}；当前角色：{', '.join(f'P{item}' for item in ROLES)}")
    if payload.get("set") is not None or payload.get("hashes") is not None:
        raise ValueError("节点不再接受裸哈希集合；请由参与方页面加密成信封后上传")
    envelope = payload.get("envelope")
    if not isinstance(envelope, dict):
        raise ValueError("缺少加密信封；参与方页面会先用本节点公钥封装哈希")
    role_binding = f"node-p{role}"
    try:
        decrypted = upload_crypto.open_upload(envelope, role_binding)
    except ValueError as exc:
        raise ValueError(f"加密信封无效：{exc}") from None
    values, records, schema, profile_scope = _parse_upload_text(decrypted, role)
    if not values:
        raise ValueError("集合为空；至少需要 1 条 32 位十六进制哈希")
    _cleanup_staged()
    staged_id = uuid.uuid4().hex[:20]
    path = os.path.join(_stage_dir(), f"stage-{staged_id}.json")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    fd = os.open(path, flags, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
        json.dump({
            "v": 3,
            "elements": values,
            "records": records,
            "schema": schema,
            "scope": profile_scope,
        }, handle, ensure_ascii=False, separators=(",", ":"))
        handle.write("\n")
    if os.name == "posix":
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    digest = hashlib.sha256("\n".join(values).encode("utf-8")).hexdigest()[:16]
    ttl = float(payload.get("ttl", STAGED_TTL))
    ttl = min(6 * 3600.0, max(60.0, ttl))
    scenario = str(payload.get("scenario", "") or "").strip().lower()
    scenario = re.sub(r"[^a-z0-9_-]", "", scenario)[:20]
    try:
        envelope_version = int(envelope.get("v") or 0)
    except (TypeError, ValueError):
        envelope_version = 0
    upload_meta = {
        "mode": "envelope",
        "version": envelope_version,
        "alg": str(envelope.get("alg") or ""),
        "fingerprint": upload_crypto.agent_public_material().get("fingerprint", ""),
        "plaintext_uploaded": False,
        "node_received": "本角色 32-hex 哈希 + 白名单分析字段" if records else "本角色 32-hex 哈希",
        "profile_mode": "node-local-aggregate" if records else "none",
        "profile_scope": profile_scope if records else "none",
        "profile_fields": health_profile.field_names(role) if records else [],
    }
    with _LOCK:
        _STAGED[staged_id] = {
            "path": path,
            "count": len(values),
            "created_at": _now(),
            "expires_at": _now() + ttl,
            "digest": digest,
            "scenario": scenario,
            "role": role,
            "profile_available": bool(records),
            "profile_scope": profile_scope if records else "none",
            "profile_fields": health_profile.field_names(role) if records else [],
            "profile_records": len(records),
            "upload": upload_meta,
        }
    return {
        "staged": True,
        "staged_id": staged_id,
        "node": NODE_NAME,
        "advertise_host": ADVERTISE_HOST,
        "count": len(values),
        "digest": digest,
        "role": role,
        "scenario": scenario,
        "profile_available": bool(records),
        "profile_scope": profile_scope if records else "none",
        "profile_fields": health_profile.field_names(role) if records else [],
        "profile_records": len(records),
        "expires_in": int(ttl),
        "upload": upload_meta,
    }


def staged_info(staged_id: str) -> dict[str, Any]:
    _cleanup_staged()
    with _LOCK:
        item = _STAGED.get(staged_id)
    if item is None:
        raise ValueError("staged_id 不存在或已过期")
    return {
        "staged_id": staged_id,
        "node": NODE_NAME,
        "count": item["count"],
        "digest": item["digest"],
        "role": item.get("role"),
        "scenario": item.get("scenario", ""),
        "profile_available": bool(item.get("profile_available")),
        "profile_scope": item.get("profile_scope", "none"),
        "profile_fields": list(item.get("profile_fields") or []),
        "profile_records": int(item.get("profile_records") or 0),
        "expires_in": max(0, int(item["expires_at"] - _now())),
        "upload": item.get("upload") or {},
    }


def profile(staged_id: str) -> dict[str, Any]:
    """Return only a node-local aggregate profile for one staged upload."""
    info = staged_info(staged_id)
    if not info.get("profile_available"):
        return {
            "ok": True,
            "available": False,
            "staged_id": staged_id,
            "node": NODE_NAME,
            "role": info.get("role"),
            "scope": "none",
            "reason": "该参与方只上传了 PSI 哈希，未提供白名单分析字段",
        }
    payload = _read_staged(staged_id)
    role = int(info.get("role") or 0)
    scope = str(payload.get("scope") or info.get("profile_scope") or "party")
    result = health_profile.build_profile(payload.get("records") or [], role, scope)
    result.update({
        "ok": True,
        "available": True,
        "staged_id": staged_id,
        "node": NODE_NAME,
        "role": role,
    })
    return result


def list_staged(max_age: float = 300.0) -> list[dict[str, Any]]:
    """List recent staged uploads without exposing any set material.

    The console uses this to discover a participant's new upload and fill the
    matching role automatically.  Only role, count, digest, scenario and expiry
    are returned; the staged hashes never leave the node.
    """
    _cleanup_staged()
    try:
        window = float(max_age)
    except (TypeError, ValueError):
        window = 300.0
    window = max(30.0, min(3600.0, window))
    cutoff = _now() - window
    with _LOCK:
        items = [
            (staged_id, item)
            for staged_id, item in _STAGED.items()
            if float(item.get("created_at") or 0) >= cutoff
        ]
        items.sort(key=lambda pair: float(pair[1].get("created_at") or 0), reverse=True)
        return [
            {
                "staged_id": staged_id,
                "node": NODE_NAME,
                "role": item.get("role"),
                "count": item.get("count"),
                "digest": item.get("digest"),
                "scenario": item.get("scenario", ""),
                "profile_available": bool(item.get("profile_available")),
                "profile_scope": item.get("profile_scope", "none"),
                "profile_fields": list(item.get("profile_fields") or []),
                "profile_records": int(item.get("profile_records") or 0),
                "created_at": int(item.get("created_at") or 0),
                "expires_in": max(0, int(float(item.get("expires_at") or 0) - _now())),
                "upload": item.get("upload") or {},
            }
            for staged_id, item in items
        ]


def _probe_allowed(url: str) -> bool:
    """Optional allow-list for node-to-node self checks.

    The node API is intended for a trusted control plane, but a browser can
    also reach it directly in the self-upload mode.  When PSI_PROBE_ALLOW is
    set (comma-separated URL prefixes), refuse to fetch anything outside it.
    """
    allow = os.environ.get("PSI_PROBE_ALLOW", "").strip()
    if not allow:
        return True
    return any(url.startswith(prefix.strip()) for prefix in allow.split(",") if prefix.strip())


def _probe_peer(role: int, url: str, timeout: float) -> dict[str, Any]:
    parsed = urlsplit(url)
    result: dict[str, Any] = {
        "role": role,
        "url": url,
        "ok": False,
        "elapsed_ms": None,
        "node": "",
        "roles": [],
        "error": "",
    }
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        result["error"] = "目标地址必须是 http(s) URL"
        return result
    if not _probe_allowed(url):
        result["error"] = "目标地址不在 PSI_PROBE_ALLOW 允许范围内"
        return result
    endpoint = url.rstrip("/") + "/api/node/status"
    headers = {"Accept": "application/json"}
    token = token_expected()
    if token:
        headers["X-PSI-Node-Token"] = token
    started = time.perf_counter()
    try:
        req = request.Request(endpoint, headers=headers)
        with _PROBE_OPENER.open(req, timeout=timeout) as response:
            body = response.read(65536).decode("utf-8", "replace")
        payload = json.loads(body)
        if not isinstance(payload, dict):
            raise ValueError("对端返回格式错误")
        result.update(
            ok=True,
            elapsed_ms=round((time.perf_counter() - started) * 1000, 1),
            node=str(payload.get("node") or ""),
            roles=[int(item) for item in (payload.get("roles") or []) if str(item).isdigit()],
        )
    except error.HTTPError as exc:
        result["elapsed_ms"] = round((time.perf_counter() - started) * 1000, 1)
        result["error"] = f"HTTP {exc.code}"
    except (error.URLError, TimeoutError, OSError) as exc:
        result["elapsed_ms"] = round((time.perf_counter() - started) * 1000, 1)
        result["error"] = f"不可达：{exc}"
    except (json.JSONDecodeError, ValueError) as exc:
        result["elapsed_ms"] = round((time.perf_counter() - started) * 1000, 1)
        result["error"] = str(exc)
    return result


def probe(payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("请求体必须是 JSON 对象")
    targets = payload.get("targets")
    if not isinstance(targets, list) or not targets:
        raise ValueError("targets 不能为空")
    if len(targets) > 8:
        raise ValueError("单次最多探测 8 个目标")
    try:
        timeout = float(payload.get("timeout", 3.0))
    except (TypeError, ValueError):
        timeout = 3.0
    timeout = min(10.0, max(0.5, timeout))
    results = []
    seen: set[int] = set()
    for item in targets:
        if not isinstance(item, dict):
            raise ValueError("target 必须是对象")
        try:
            role = int(item.get("role", -1))
        except (TypeError, ValueError):
            raise ValueError("target.role 必须是 0/1/2") from None
        if role not in (0, 1, 2):
            raise ValueError("target.role 必须是 0/1/2")
        if role in seen:
            raise ValueError(f"target.role P{role} 重复")
        seen.add(role)
        url = str(item.get("url", "")).strip()
        if not url:
            raise ValueError("target.url 不能为空")
        results.append(_probe_peer(role, url, timeout))
    return {
        "ok": all(item["ok"] for item in results),
        "node": NODE_NAME,
        "advertise_host": ADVERTISE_HOST,
        "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "targets": results,
    }


def _read_staged(staged_id: str) -> dict[str, Any]:
    info = staged_info(staged_id)
    with _LOCK:
        item = _STAGED[staged_id]
    with open(item["path"], "r", encoding="utf-8") as handle:
        raw = handle.read().strip()
    if raw.startswith("{"):
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            raise ValueError("暂存文件损坏，请重新上传") from None
    else:
        payload = {"v": 2, "elements": [line.strip() for line in raw.splitlines() if line.strip()]}
    values = _normalize_set(payload.get("elements"), "暂存集合")
    if len(values) != info["count"]:
        raise ValueError("暂存集合在读取时发生变化，请重新上传")
    role = int(info.get("role") or 0)
    records = health_profile.normalize_records(payload.get("records") or [], role)
    return {
        "elements": values,
        "records": records,
        "schema": payload.get("schema") if isinstance(payload.get("schema"), dict) else {},
        "scope": str(payload.get("scope") or info.get("profile_scope") or "party"),
    }


def node_status() -> dict[str, Any]:
    binary = _binary()
    ready = _binary_ready(binary)
    size = None
    mtime = None
    if ready:
        try:
            stat = os.stat(binary)
            size = stat.st_size
            mtime = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(stat.st_mtime))
        except OSError:
            pass
    with _LOCK:
        active = [run for run in _RUNS.values() if run.get("state") in {"starting", "running"}]
        staged = len(_STAGED)
    return {
        "ok": True,
        "node": NODE_NAME,
        "hostname": socket.gethostname(),
        "advertise_host": ADVERTISE_HOST,
        "platform": platform.platform(),
        "python": platform.python_version(),
        "binary": binary,
        "binary_exists": ready,
        "binary_size": size,
        "binary_mtime": mtime,
        "patched": str(os.environ.get("MYPSI_PATCHED", "")).lower() in {"1", "true", "yes", "on"},
        "port_base": int(os.environ.get("MYPSI_PORT_BASE", "1200")),
        "roles": ROLES,
        "max_items_per_party": MAX_FILE_ITEMS,
        "capacity_n_log": MAX_N_LOG,
        "active_runs": len(active),
        "staged_sets": staged,
        "result_export": _result_export_enabled(),
        "capabilities": ["stage", "profile", "start", "progress", "cancel", "distributed", "probe", "p0-result"],
        "note": "节点只接收本角色的哈希集合和白名单分析字段；不接收其他角色明文或哈希。",
    }


def _assert_role_free(role: int, port_base: int) -> None:
    with _LOCK:
        for run in _RUNS.values():
            if (
                run.get("role") == role
                and run.get("port_base") == port_base
                and run.get("state") in {"starting", "running"}
            ):
                raise NodeBusy(
                    f"本节点角色 P{role} 端口基址 {port_base} 已有任务 {run.get('run_id')} 在运行"
                )


def _start_reader(run_id: str, proc: subprocess.Popen[str]) -> None:
    def read() -> None:
        stream = proc.stdout
        if stream is not None:
            try:
                for raw in stream:
                    _handle_line(run_id, raw.rstrip("\n"))
            except Exception:
                pass
        try:
            code = proc.wait(timeout=5)
        except Exception:
            code = None
        _finish(run_id, code)

    thread = threading.Thread(target=read, name=f"node-{run_id}", daemon=True)
    thread.start()
    with _LOCK:
        _POLLERS[run_id] = thread


def _handle_line(run_id: str, line: str) -> None:
    updates: dict[str, Any] = {}
    listen = _RE_LISTEN.search(line)
    if listen:
        role = int(listen.group(1))
        offset = int(listen.group(2))
        updates["listening"] = True
        updates["last_listen"] = listen.group(3)
        if (role == 1 and offset == 12) or (role == 2 and offset == 13):
            updates["ready_for_p0"] = True
            updates["message"] = f"P{role} 已监听 {listen.group(3)}，等待 P0 连接"
        elif not updates.get("message"):
            updates["message"] = f"P{role} 已监听 {listen.group(3)}"
    if "this is recvGBF" in line:
        updates["ready_for_p0"] = True
        updates.setdefault("message", "份额交换完成，等待 P0 连接")
    match = _RE_OFFLINE.search(line)
    if match:
        updates.update(stage=2, offline_s=float(match.group(1)),
                       message="离线阶段完成（编码 + OPRF），进入份额收发")
    match = _RE_SHARE.search(line)
    if match:
        updates.update(stage=3, share_s=float(match.group(1)),
                       message="份额收发完成，进入门限比较")
    match = _RE_INTER.search(line)
    if match:
        updates.update(stage=4, intersection_s=float(match.group(1)),
                       message="交集阶段完成，整理输出")
    match = _RE_TOTAL.search(line)
    if match:
        updates["total_s"] = float(match.group(1))
    match = _RE_COMM.search(line)
    if match:
        updates["comm_mb"] = float(match.group(1))
    match = _RE_SIZE.search(line)
    if match:
        updates.update(stage=5, intersection_size=int(match.group(1)), decision="accept",
                       message="已得到结果（达到门限）")
    if "Not reach threshold" in line:
        updates.update(stage=5, decision="reject", message="已得到结果（未达到门限，输出 ⊥）")
    with _LOCK:
        run = _RUNS.get(run_id)
        if run is None:
            return
        run["logs"].append(line)
        if len(run["logs"]) > 400:
            del run["logs"][:200]
        run.update(updates)


def _finish(run_id: str, code: int | None) -> None:
    with _LOCK:
        run = _RUNS.get(run_id)
        if run is None or run.get("state") in {"done", "failed", "cancelled"}:
            return
        run["ended_at"] = _now()
        run["returncode"] = code
        run["elapsed"] = round(run["ended_at"] - run["started_at"], 2)
        done = False
        if run.get("cancelled"):
            state, message = "cancelled", "已取消"
        elif code not in (0, None):
            state, message = "failed", f"后端退出码 {code}"
        elif run.get("role") == 0 and not run.get("decision"):
            state, message = "failed", "P0 退出但未输出 accept/reject，请检查日志"
        else:
            state, message = "done", "完成"
            done = True
        staged_id = str(run.get("staged_id") or "")
    cleared = _drop_staged(staged_id) if staged_id else False
    with _LOCK:
        run = _RUNS.get(run_id)
        if run is None:
            return
        run["state"] = state
        run["message"] = message
        if staged_id:
            run["staged_cleared"] = cleared
        if done and run.get("role") == 0 and run.get("out_file") and os.path.isfile(run["out_file"]):
            try:
                with open(run["out_file"], "r", encoding="utf-8") as handle:
                    hashes = [line.strip() for line in handle if line.strip()]
                run["output_hashes"] = hashes
                run["intersection_digest"] = hashlib.sha256(
                    "\n".join(sorted(hashes)).encode("utf-8")
                ).hexdigest()
                if run.get("decision") == "accept":
                    run["intersection_size"] = len(hashes)
            except OSError:
                run["output_hashes"] = []
                run["intersection_digest"] = ""


def _watchdog(run_id: str, proc: subprocess.Popen[str], timeout: float) -> None:
    deadline = _now() + timeout
    while _now() < deadline:
        if proc.poll() is not None:
            return
        with _LOCK:
            run = _RUNS.get(run_id)
            if run is None or run.get("state") not in {"starting", "running"}:
                return
        time.sleep(0.5)
    with _LOCK:
        run = _RUNS.get(run_id)
        if run is not None and run.get("state") in {"starting", "running"}:
            run["message"] = f"超过 {timeout:.0f}s，节点看门狗终止进程"
            run["timed_out"] = True
    try:
        proc.kill()
    except Exception:
        pass


def start(payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("请求体必须是 JSON 对象")
    _cleanup_runs()
    base_run_id = str(payload.get("run_id", "")).strip() or uuid.uuid4().hex[:16]
    if not _RE_RUN_ID.fullmatch(base_run_id):
        raise ValueError("run_id 只能包含字母、数字、下划线、点和连字符")
    try:
        role = int(payload.get("role", -1))
    except (TypeError, ValueError):
        raise ValueError("role 必须是 0/1/2") from None
    if role not in (0, 1, 2):
        raise ValueError("role 必须是 0/1/2")
    # A physical node can host more than one role (LYS runs P0 and P1).  The
    # coordinator sends the same distributed run id to every role, so keying
    # runs by run_id alone would let P1's reader overwrite P0's record.  Give
    # every role its own run id and return it to the coordinator.
    run_id = f"{base_run_id[:70]}-p{role}"
    if not _RE_RUN_ID.fullmatch(run_id):
        raise ValueError("run_id 只能包含字母、数字、下划线、点和连字符")
    try:
        n_log = int(payload.get("n_log", 10))
    except (TypeError, ValueError):
        raise ValueError("n_log 必须是整数") from None
    if n_log < 8 or n_log > MAX_N_LOG:
        raise ValueError(f"n_log 必须在 8..{MAX_N_LOG} 之间")
    n = 2 ** n_log
    try:
        threshold = int(payload.get("threshold", 1))
    except (TypeError, ValueError):
        raise ValueError("threshold 必须是整数") from None
    if threshold < 1 or threshold > n:
        raise ValueError(f"threshold 必须在 1..{n} 之间")
    try:
        port_base = int(payload.get("port_base", os.environ.get("MYPSI_PORT_BASE", "1200")))
    except (TypeError, ValueError):
        raise ValueError("port_base 必须是整数") from None
    if port_base < 1024 or port_base > 64000:
        raise ValueError("port_base 必须在 1024..64000 之间")
    peers = payload.get("peers") or {}
    if not isinstance(peers, dict):
        raise ValueError("peers 必须是对象")
    peer_hosts: dict[int, str] = {}
    for peer_role in (0, 1, 2):
        host = str(peers.get(str(peer_role), peers.get(peer_role, ""))).strip()
        if not host:
            host = str(payload.get("advertise_host", "")).strip() or "127.0.0.1"
        if not _RE_HOST.fullmatch(host):
            raise ValueError(f"peers[{peer_role}] 不是合法主机名/IP")
        peer_hosts[peer_role] = _peer_host(host, str(payload.get("advertise_host", "")).strip())
    staged_id = str(payload.get("staged_id", "")).strip()
    if staged_id:
        values = _read_staged(staged_id)["elements"]
    else:
        values = _normalize_set(payload.get("set"), "本节点集合")
    if not values:
        raise ValueError("本节点集合为空")
    if len(values) > n:
        raise ValueError(f"集合 {len(values):,} 条超过协议容量 2^{n_log} = {n:,}")
    if threshold > len(values):
        raise ValueError(f"门限 {threshold:,} 超过本节点集合 {len(values):,} 条")
    _assert_role_free(role, port_base)
    binary = _binary()
    if not _binary_ready(binary):
        raise NodeError("MYPSI_BIN 未配置或不是可执行文件；节点无法启动真实协议")

    run_dir = tempfile.mkdtemp(prefix=f"psi-node-{run_id}-")
    in_file = os.path.join(run_dir, f"p{role}.txt")
    with open(in_file, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(values))
        handle.write("\n")
    out_file = os.path.join(run_dir, "intersection.txt") if role == 0 else ""

    env = os.environ.copy()
    env.update({
        "MYPSI_PORT_BASE": str(port_base),
        "MYPSI_ROLE": str(role),
        "MYPSI_HOST_P0": peer_hosts[0],
        "MYPSI_HOST_P1": peer_hosts[1],
        "MYPSI_HOST_P2": peer_hosts[2],
        "MYPSI_BIND_HOST": str(payload.get("bind_host", "")).strip() or BIND_HOST or "0.0.0.0",
        "MYPSI_PATCHED": "1",
        "MYPSI_IN": in_file,
    })
    if out_file:
        env["MYPSI_OUT"] = out_file
    else:
        env.pop("MYPSI_OUT", None)
    lib_path = os.environ.get("MYPSI_LD_LIBRARY_PATH", "")
    if lib_path:
        env["LD_LIBRARY_PATH"] = lib_path

    cmd = [binary, str(role), str(n_log), str(threshold), str(threshold)]
    if binary.lower().endswith(".py"):
        cmd.insert(0, sys.executable)
    cwd = os.path.dirname(os.path.abspath(binary)) or DEMO_ROOT
    timeout = float(payload.get("timeout", os.environ.get("MYPSI_TIMEOUT", "900")))
    try:
        proc = subprocess.Popen(
            cmd, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, bufsize=1,
        )
    except OSError as exc:
        shutil.rmtree(run_dir, ignore_errors=True)
        raise NodeError(f"无法启动后端：{exc}") from exc

    record = {
        "run_id": run_id,
        "role": role,
        "node": NODE_NAME,
        "hostname": socket.gethostname(),
        "advertise_host": ADVERTISE_HOST,
        "pid": proc.pid,
        "state": "running",
        "started_at": _now(),
        "ended_at": None,
        "elapsed": 0.0,
        "input_count": len(values),
        "staged_id": staged_id,
        "staged_cleared": False,
        "n_log": n_log,
        "threshold": threshold,
        "port_base": port_base,
        "peers": {str(key): value for key, value in peer_hosts.items()},
        "bind_host": env["MYPSI_BIND_HOST"],
        "stage": 1,
        "message": f"角色 P{role} 已启动，等待协议阶段",
        "listening": False,
        "ready_for_p0": False,
        "offline_s": None,
        "share_s": None,
        "intersection_s": None,
        "total_s": None,
        "comm_mb": None,
        "decision": None,
        "intersection_size": None,
        "intersection_digest": "",
        "logs": [],
        "out_file": out_file,
        "run_dir": run_dir,
        "cancelled": False,
    }
    with _LOCK:
        _RUNS[run_id] = record
    _start_reader(run_id, proc)
    threading.Thread(target=_watchdog, args=(run_id, proc, timeout), daemon=True).start()
    return {
        "accepted": True,
        "run_id": run_id,
        "role": role,
        "node": NODE_NAME,
        "advertise_host": ADVERTISE_HOST,
        "pid": proc.pid,
        "input_count": len(values),
        "port_base": port_base,
        "ports": {
            "p0_to_p1": port_base + 12,
            "p0_to_p2": port_base + 13,
            "share_a": port_base + 112,
            "share_b": port_base + 113,
        },
        "state": "running",
    }


def status(run_id: str, include_hashes: bool = False) -> dict[str, Any]:
    with _LOCK:
        run = _RUNS.get(run_id)
        if run is None:
            raise ValueError(f"未知 run_id：{run_id}")
        elapsed = (run["ended_at"] or _now()) - run["started_at"]
        payload = {
            key: value for key, value in run.items()
            if key not in {"logs", "out_file", "run_dir", "output_hashes"}
        }
        payload["elapsed"] = round(elapsed, 2)
        payload["log_tail"] = run["logs"][-8:]
        if (
            run.get("role") == 0
            and include_hashes
            and _result_export_enabled()
            and run.get("output_hashes") is not None
        ):
            payload["intersection_hashes"] = list(run["output_hashes"])
            payload["intersection_hashes_redacted"] = False
        elif run.get("role") == 0:
            payload["intersection_hashes_redacted"] = True
        payload["active"] = run.get("state") in {"starting", "running"}
    return payload


def cancel(run_id: str) -> dict[str, Any]:
    with _LOCK:
        run = _RUNS.get(run_id)
        if run is None:
            raise ValueError(f"未知 run_id：{run_id}")
        pid = run.get("pid")
        active = run.get("state") in {"starting", "running"}
        if not active:
            return {
                "cancelled": False,
                "killed": False,
                "run_id": run_id,
                "node": NODE_NAME,
                "state": run.get("state"),
            }
        run["cancelled"] = True
        run["message"] = "正在终止本节点进程…"
    killed = False
    if active and pid:
        try:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                               capture_output=True, check=False)
            else:
                os.kill(int(pid), 15)
            killed = True
        except Exception:
            pass
    return {"cancelled": True, "killed": killed, "run_id": run_id, "node": NODE_NAME}


def cancel_all() -> None:
    with _LOCK:
        run_ids = [
            run_id for run_id, run in _RUNS.items()
            if run.get("state") in {"starting", "running"}
        ]
    for run_id in run_ids:
        try:
            cancel(run_id)
        except Exception:
            pass


def token_expected() -> str:
    return os.environ.get("PSI_NODE_TOKEN", "").strip()


def _result_export_enabled() -> bool:
    """Whether P0 may reveal its local intersection to the node browser.

    The elements stay on the P0 node either way.  This switch only controls
    the node's own result viewer, so an operator can disable even that local
    export without changing the protocol or the coordinator.
    """
    raw = os.environ.get("PSI_NODE_RESULT_EXPORT", "1").strip().lower()
    return raw not in {"0", "false", "off", "no"}


def authorized(headers: Any) -> bool:
    expected = token_expected()
    if not expected:
        return True
    supplied = ""
    try:
        supplied = headers.get("X-PSI-Node-Token", "") or ""
    except Exception:
        supplied = ""
    return str(supplied).strip() == expected

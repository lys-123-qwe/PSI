"""Control plane for a real multi-node Qin-3 run.

The coordinator drives three node agents but never starts a C++ process and,
in direct mode, never receives any party's set.  Each node is sent only its
own role, its own staged set (or its own uploaded set in relay mode), and the
reachable host names of its peers.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from urllib import error, request
from urllib.parse import urlencode, urlsplit

import orchestrator
from orchestrator import MAX_FILE_ITEMS, MAX_N_LOG, _stages_from_metrics
from scenarios import get_scenario

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_FILE = os.path.join(ROOT, "distributed-nodes.json")
EXAMPLE_FILE = os.path.join(ROOT, "distributed-nodes.example.json")

_LOCK = threading.RLock()
_RUN_LOCK = threading.Lock()
_JOB: dict[str, Any] = {}
_CANCEL = threading.Event()
_STATUS_CACHE: dict[str, Any] = {"at": 0.0, "payload": None}
_STATUS_TTL = float(os.environ.get("PSI_DIST_STATUS_TTL", "8"))
_READY_TIMEOUT = float(os.environ.get("PSI_DIST_READY_TIMEOUT", "300"))
_READY_FALLBACK = float(os.environ.get("PSI_DIST_READY_FALLBACK", "180"))
_RUN_TIMEOUT = float(os.environ.get("PSI_DIST_TIMEOUT", "1200"))
_HTTP_TIMEOUT = float(os.environ.get("PSI_NODE_HTTP_TIMEOUT", "8"))

_RE_ROLE = re.compile(r"^[0-2]$")
_OPENER = request.build_opener(request.ProxyHandler({}))


class DistributedError(RuntimeError):
    pass


class NodeUnavailable(DistributedError):
    def __init__(self, node: str, message: str) -> None:
        self.node = node
        super().__init__(message)


class NodeHTTPError(DistributedError):
    def __init__(self, node: str, code: int, message: str) -> None:
        self.node = node
        self.code = code
        super().__init__(message)


def _normalize_url(raw: Any) -> str:
    text = str(raw or "").strip().rstrip("/")
    if not text:
        return ""
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", text):
        text = "http://" + text
    try:
        parsed = urlsplit(text)
    except ValueError:
        return ""
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return ""
    return text


def _node_host(node: dict[str, Any]) -> str:
    explicit = str(node.get("advertise_host", "")).strip()
    if explicit:
        return explicit
    try:
        return urlsplit(node["url"]).hostname or ""
    except ValueError:
        return ""


def _load_config() -> dict[str, Any]:
    path = os.environ.get("PSI_DISTRIBUTED_CONFIG", "").strip() or CONFIG_FILE
    source = path
    if not os.path.isfile(path):
        path = EXAMPLE_FILE
    try:
        with open(path, "r", encoding="utf-8-sig") as handle:
            raw = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        return {
            "configured": False,
            "enabled": False,
            "source": source,
            "error": f"读取分布式节点配置失败：{exc}",
            "nodes": [],
            "roles": [],
            "role_map": {},
            "port_base": 1320,
            "token": "",
        }
    nodes = []
    for item in raw.get("nodes") or []:
        if not isinstance(item, dict):
            continue
        url = _normalize_url(item.get("url"))
        if not url:
            continue
        node = {
            "name": str(item.get("name") or urlsplit(url).hostname or "node"),
            "url": url,
            "advertise_host": str(item.get("advertise_host", "")).strip(),
            "roles": [],
        }
        node["advertise_host"] = _node_host(node)
        for role in item.get("roles") or []:
            try:
                value = int(role)
            except (TypeError, ValueError):
                continue
            if value in (0, 1, 2) and value not in node["roles"]:
                node["roles"].append(value)
        if node["roles"]:
            nodes.append(node)
    role_map: dict[int, dict[str, Any]] = {}
    for node in nodes:
        for role in node["roles"]:
            role_map[role] = node
    enabled = bool(raw.get("enabled", True)) and bool(nodes)
    try:
        port_base = int(raw.get("port_base", os.environ.get("MYPSI_PORT_BASE", "1320")))
    except (TypeError, ValueError):
        port_base = 1320
    if port_base < 1024 or port_base > 64000:
        port_base = 1320
    return {
        "configured": bool(nodes),
        "enabled": enabled,
        "source": source,
        "nodes": nodes,
        "roles": [
            {
                "role": role,
                "node": role_map[role]["name"] if role in role_map else "",
                "url": role_map[role]["url"] if role in role_map else "",
                "advertise_host": role_map[role]["advertise_host"] if role in role_map else "",
            }
            for role in (0, 1, 2)
        ],
        "role_map": role_map,
        "port_base": port_base,
        "token": str(raw.get("token") or os.environ.get("PSI_NODE_TOKEN", "")).strip(),
        "error": "" if all(role in role_map for role in (0, 1, 2)) else "必须为 P0/P1/P2 各配置一个节点",
    }


def config_summary() -> dict[str, Any]:
    cfg = _load_config()
    co_located = [
        {"node": node["name"], "roles": list(node["roles"])}
        for node in cfg["nodes"]
        if len(node["roles"]) > 1
    ]
    physical_nodes = len(cfg["nodes"])
    topology_mode = (
        "3-node" if physical_nodes >= 3 else
        "2-node" if physical_nodes == 2 else
        "single-node" if physical_nodes == 1 else
        "unconfigured"
    )
    return {
        "configured": cfg["configured"],
        "enabled": cfg["enabled"],
        "source": cfg["source"],
        "port_base": cfg["port_base"],
        "physical_nodes": physical_nodes,
        "topology_mode": topology_mode,
        "co_located": co_located,
        "roles": cfg["roles"],
        "nodes": [
            {
                "name": node["name"],
                "url": node["url"],
                "advertise_host": node["advertise_host"],
                "roles": node["roles"],
            }
            for node in cfg["nodes"]
        ],
        "error": cfg["error"],
        "token_required": bool(cfg["token"]),
        "note": "直传模式：浏览器把每个角色的集合只上传给该角色所在节点；控制台只下发任务。",
    }


def probe() -> dict[str, Any]:
    """Ask every node to reach the other nodes over HTTP.

    This checks the real cross-machine path before a run without touching the
    protocol ports (probing those would consume a listener accept and corrupt
    the subsequent Qin-3 handshake).  If node A can fetch node B's status over
    the campus network, the same route/firewall is used by the protocol ports.
    """
    cfg = _load_config()
    summary = config_summary()
    if not cfg["nodes"]:
        return {**summary, "ok": False, "skipped": True, "edges": [],
                "error": "未配置分布式节点", "checked_at": time.strftime("%Y-%m-%d %H:%M:%S")}

    jobs: list[tuple[int, dict[str, Any], list[dict[str, Any]]]] = []
    for from_role in (0, 1, 2):
        node = cfg["role_map"].get(from_role)
        if node is None:
            continue
        targets = []
        for to_role in (0, 1, 2):
            if to_role == from_role:
                continue
            target = cfg["role_map"].get(to_role)
            if target is None or target["name"] == node["name"]:
                continue
            targets.append({"role": to_role, "url": target["url"]})
        if targets:
            jobs.append((from_role, node, targets))

    if not jobs:
        return {**summary, "ok": True, "skipped": True, "edges": [],
                "note": "三个角色都在同一物理节点，没有跨机链路可探测",
                "checked_at": time.strftime("%Y-%m-%d %H:%M:%S")}

    def run_job(job: tuple[int, dict[str, Any], list[dict[str, Any]]]) -> dict[str, Any]:
        from_role, node, targets = job
        try:
            payload = _request_json(node, "/api/node/probe",
                                    {"targets": targets, "timeout": 3.0},
                                    timeout=8.0, token=cfg["token"])
            return {"from_role": from_role, "node": node, "targets": targets,
                    "payload": payload, "error": ""}
        except DistributedError as exc:
            return {"from_role": from_role, "node": node, "targets": targets,
                    "payload": None, "error": str(exc)}

    with ThreadPoolExecutor(max_workers=min(3, len(jobs))) as pool:
        outputs = list(pool.map(run_job, jobs))

    edges: list[dict[str, Any]] = []
    for output in outputs:
        from_role = output["from_role"]
        node = output["node"]
        payload = output.get("payload") or {}
        if output.get("error"):
            for target in output.get("targets") or []:
                to_role = int(target.get("role", -1))
                target_node = cfg["role_map"].get(to_role)
                edges.append({
                    "from_role": from_role,
                    "from_node": node["name"],
                    "to_role": to_role if to_role in (0, 1, 2) else None,
                    "to_node": target_node["name"] if target_node else "",
                    "ok": False,
                    "elapsed_ms": None,
                    "error": output["error"],
                })
            continue
        for item in payload.get("targets") or []:
            to_role = int(item.get("role", -1))
            target_node = cfg["role_map"].get(to_role)
            edges.append({
                "from_role": from_role,
                "from_node": node["name"],
                "to_role": to_role if to_role in (0, 1, 2) else None,
                "to_node": target_node["name"] if target_node else "",
                "ok": bool(item.get("ok")),
                "elapsed_ms": item.get("elapsed_ms"),
                "error": item.get("error", ""),
            })

    return {
        **summary,
        "ok": bool(edges) and all(edge["ok"] for edge in edges),
        "skipped": False,
        "edges": edges,
        "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "note": "节点代理从各自机器访问对端节点 HTTP 状态；协议端口不会在预检阶段被占用。",
    }


def _headers(token: str) -> dict[str, str]:
    headers = {"Content-Type": "application/json; charset=utf-8", "Accept": "application/json"}
    if token:
        headers["X-PSI-Node-Token"] = token
    return headers


def _request_json(node: dict[str, Any], path: str, payload: dict[str, Any] | None = None,
                  timeout: float | None = None, token: str = "") -> dict[str, Any]:
    url = node["url"].rstrip("/") + path
    data = None
    method = "GET"
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        method = "POST"
    req = request.Request(url, data=data, method=method, headers=_headers(token))
    try:
        with _OPENER.open(req, timeout=timeout or _HTTP_TIMEOUT) as response:
            body = response.read().decode("utf-8", "replace")
    except error.HTTPError as exc:
        try:
            body = exc.read().decode("utf-8", "replace")
        except Exception:
            body = ""
        try:
            message = json.loads(body).get("error") or body
        except json.JSONDecodeError:
            message = body or str(exc)
        raise NodeHTTPError(node["name"], int(exc.code), f"{node['name']} 返回 HTTP {exc.code}：{message}") from None
    except (error.URLError, TimeoutError, OSError) as exc:
        raise NodeUnavailable(node["name"], f"{node['name']} 不可达：{exc}") from None
    try:
        result = json.loads(body)
    except json.JSONDecodeError:
        raise NodeHTTPError(node["name"], 502, f"{node['name']} 返回非 JSON：{body[:160]}") from None
    if not isinstance(result, dict):
        raise NodeHTTPError(node["name"], 502, f"{node['name']} 返回格式错误")
    return result


def _probe(node: dict[str, Any], token: str) -> dict[str, Any]:
    try:
        status = _request_json(node, "/api/node/status", timeout=3.0, token=token)
        return {
            "name": node["name"],
            "url": node["url"],
            "advertise_host": node["advertise_host"],
            "roles": node["roles"],
            "reachable": True,
            "ready": bool(status.get("binary_exists")),
            "binary": status.get("binary", ""),
            "binary_exists": bool(status.get("binary_exists")),
            "port_base": status.get("port_base"),
            "max_items_per_party": status.get("max_items_per_party"),
            "active_runs": status.get("active_runs"),
            "staged_sets": status.get("staged_sets"),
            "error": "" if status.get("binary_exists") else "节点可达，但 MYPSI_BIN 未配置",
        }
    except DistributedError as exc:
        return {
            "name": node["name"],
            "url": node["url"],
            "advertise_host": node["advertise_host"],
            "roles": node["roles"],
            "reachable": False,
            "ready": False,
            "binary": "",
            "binary_exists": False,
            "error": str(exc),
        }


def status(force: bool = False) -> dict[str, Any]:
    cfg = _load_config()
    now = time.time()
    with _LOCK:
        cached = _STATUS_CACHE["payload"]
        if not force and cached is not None and now - _STATUS_CACHE["at"] < _STATUS_TTL:
            return cached
    if not cfg["nodes"]:
        payload = {
            **config_summary(),
            "reachable": False,
            "ready": False,
            "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
    else:
        with ThreadPoolExecutor(max_workers=min(4, len(cfg["nodes"]))) as pool:
            probes = list(pool.map(lambda node: _probe(node, cfg["token"]), cfg["nodes"]))
        by_name = {item["name"]: item for item in probes}
        roles = []
        for role in (0, 1, 2):
            node = cfg["role_map"].get(role)
            item = by_name.get(node["name"]) if node else None
            roles.append({
                "role": role,
                "name": ["接收方 P0", "发送方 P1", "发送方 P2"][role],
                "node": node["name"] if node else "",
                "url": node["url"] if node else "",
                "advertise_host": node["advertise_host"] if node else "",
                "reachable": bool(item and item.get("reachable")),
                "ready": bool(item and item.get("ready")),
                "error": (item or {}).get("error", "未配置该角色"),
            })
        payload = {
            **config_summary(),
            "nodes": probes,
            "roles": roles,
            "reachable": all(item.get("reachable") for item in probes),
            "ready": bool(cfg["enabled"] and all(item.get("ready") for item in probes) and not cfg["error"]),
            "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
    with _LOCK:
        _STATUS_CACHE.update(at=now, payload=payload)
    return payload


def live_staged(max_age: float = 300.0) -> dict[str, Any]:
    """Aggregate recent stage metadata from every node.

    The console only needs to know which role uploaded and which staged_id to
    use.  Set contents, hashes and envelopes are never part of this response.
    """
    cfg = _load_config()
    try:
        window = float(max_age)
    except (TypeError, ValueError):
        window = 300.0
    window = max(30.0, min(3600.0, window))
    if not cfg["nodes"]:
        return {
            "ok": False,
            "staged": [],
            "errors": ["未配置分布式节点"],
            "max_age": window,
            "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }

    def fetch(node: dict[str, Any]) -> tuple[list[dict[str, Any]], str]:
        try:
            payload = _request_json(
                node,
                "/api/node/staged?max_age=%d" % int(window),
                timeout=4.0,
                token=cfg["token"],
            )
            rows = payload.get("staged") if isinstance(payload, dict) else []
            result = []
            for row in rows if isinstance(rows, list) else []:
                if not isinstance(row, dict):
                    continue
                item = dict(row)
                item["node_name"] = node["name"]
                item["node_url"] = node["url"]
                result.append(item)
            return result, ""
        except DistributedError as exc:
            return [], str(exc)

    with ThreadPoolExecutor(max_workers=min(4, len(cfg["nodes"]))) as pool:
        outputs = list(pool.map(fetch, cfg["nodes"]))
    staged: list[dict[str, Any]] = []
    errors: list[str] = []
    for rows, message in outputs:
        staged.extend(rows)
        if message:
            errors.append(message)
    staged.sort(key=lambda item: float(item.get("created_at") or 0), reverse=True)
    return {
        "ok": not errors or bool(staged),
        "staged": staged,
        "errors": errors,
        "max_age": window,
        "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


def _role_label(role: int) -> str:
    return {0: "接收方 P0", 1: "发送方 P1", 2: "发送方 P2"}.get(role, f"P{role}")


def _job_set(**fields: Any) -> None:
    with _LOCK:
        _JOB.update(fields)


def _job_snapshot() -> dict[str, Any]:
    with _LOCK:
        return dict(_JOB)


def progress() -> dict[str, Any]:
    snapshot = _job_snapshot()
    if not snapshot or not snapshot.get("active"):
        return {"active": False, "mode": "distributed", "nodes": snapshot.get("nodes", [])}
    started = snapshot.get("started_at") or time.time()
    snapshot["elapsed"] = round(time.time() - started, 2)
    snapshot["percent"] = min(100, max(5, int(snapshot.get("stage", 0)) * 20))
    snapshot["mode"] = "distributed"
    return snapshot


def _node_snapshot(role: int, node: dict[str, Any], status: dict[str, Any]) -> dict[str, Any]:
    return {
        "role": role,
        "role_name": _role_label(role),
        "node": node["name"],
        "url": node["url"],
        "advertise_host": node["advertise_host"],
        "input_count": status.get("input_count"),
        "pid": status.get("pid"),
        "state": status.get("state"),
        "stage": status.get("stage"),
        "message": status.get("message"),
        "elapsed": status.get("elapsed"),
        "listening": bool(status.get("listening")),
        "ready_for_p0": bool(status.get("ready_for_p0")),
        "decision": status.get("decision"),
        "intersection_size": status.get("intersection_size"),
        "staged_cleared": bool(status.get("staged_cleared")),
        "offline_s": status.get("offline_s"),
        "share_s": status.get("share_s"),
        "intersection_s": status.get("intersection_s"),
        "total_s": status.get("total_s"),
        "comm_mb": status.get("comm_mb"),
        "log_tail": status.get("log_tail") or [],
    }


def _poll(role: int, node: dict[str, Any], run_id: str, token: str) -> dict[str, Any]:
    return _request_json(node, "/api/node/run?" + urlencode({"run_id": run_id}), timeout=5.0, token=token)


def _start_role(role: int, node: dict[str, Any], run_id: str, n_log: int, threshold: int,
                port_base: int, peers: dict[str, str], token: str,
                staged_id: str = "", values: list[str] | None = None,
                timeout: float = 900.0) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "run_id": run_id,
        "role": role,
        "n_log": n_log,
        "threshold": threshold,
        "common": threshold,
        "port_base": port_base,
        "peers": peers,
        "advertise_host": node["advertise_host"],
        "timeout": timeout,
    }
    if staged_id:
        payload["staged_id"] = staged_id
    else:
        payload["set"] = "\n".join(values or [])
    return _request_json(node, "/api/node/start", payload, timeout=_HTTP_TIMEOUT, token=token)


def _validate_staged(cfg: dict[str, Any], staged: dict[str, Any],
                     scenario_id: str = "") -> tuple[dict[int, str], dict[int, int]]:
    ids: dict[int, str] = {}
    counts: dict[int, int] = {}
    for role in (0, 1, 2):
        item = staged.get(str(role), staged.get(role))
        if not isinstance(item, dict):
            raise ValueError(f"缺少 P{role} 的 staged 引用")
        expected = cfg["role_map"].get(role)
        if expected is None:
            raise ValueError(f"未配置 P{role} 节点")
        staged_id = str(item.get("id", "")).strip()
        if not staged_id:
            raise ValueError(f"P{role} 缺少 staged id")
        # The node name is only a display label.  The authoritative check is
        # that this staged_id really exists on the node configured for P{role}.
        info = _request_json(expected, "/api/node/staged?" + urlencode({"id": staged_id}),
                             timeout=5.0, token=cfg["token"])
        reported = info.get("role")
        if reported not in (None, ""):
            try:
                reported = int(reported)
            except (TypeError, ValueError):
                raise ValueError(f"P{role} 暂存记录的角色字段非法") from None
            if reported != role:
                raise ValueError(f"P{role} 的 staged_id 实际属于 P{reported}，请检查各方上传的节点")
        stored_scenario = str(info.get("scenario") or "").strip().lower()
        stored_scenario = re.sub(r"[^a-z0-9_-]", "", stored_scenario)
        wanted_scenario = str(scenario_id or "").strip().lower()
        wanted_scenario = re.sub(r"[^a-z0-9_-]", "", wanted_scenario)
        if wanted_scenario and stored_scenario and stored_scenario != wanted_scenario:
            raise ValueError(
                f"P{role} 的 staged_id 属于场景 {stored_scenario}，与本次 {wanted_scenario} 不一致"
            )
        ids[role] = staged_id
        counts[role] = int(info.get("count") or 0)
        if counts[role] <= 0:
            raise ValueError(f"P{role} 暂存集合为空")
    return ids, counts


def inspect_staged(role: Any, staged_id: str) -> dict[str, Any]:
    """Return only non-sensitive metadata for one staged reference."""
    try:
        role_value = int(role)
    except (TypeError, ValueError):
        raise ValueError("role 必须是 0/1/2") from None
    if role_value not in (0, 1, 2):
        raise ValueError("role 必须是 0/1/2")
    value = str(staged_id or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", value):
        raise ValueError("staged_id 格式不正确")
    cfg = _load_config()
    if not cfg["configured"] or not cfg["enabled"]:
        raise DistributedError("未配置分布式节点；请填写 demo/distributed-nodes.json")
    node = cfg["role_map"].get(role_value)
    if node is None:
        raise ValueError(f"未配置 P{role_value} 节点")
    info = _request_json(node, "/api/node/staged?" + urlencode({"id": value}),
                         timeout=5.0, token=cfg["token"])
    reported = info.get("role")
    if reported not in (None, ""):
        try:
            reported = int(reported)
        except (TypeError, ValueError):
            raise ValueError("暂存记录的角色字段非法") from None
        if reported != role_value:
            raise ValueError(f"这个 staged_id 属于 P{reported}，不能填在 P{role_value}")
    count = int(info.get("count") or 0)
    if count <= 0:
        raise ValueError("暂存集合为空")
    return {
        "ok": True,
        "role": role_value,
        "node": node["name"],
        "url": node["url"],
        "count": count,
        "digest": str(info.get("digest") or ""),
        "scenario": str(info.get("scenario") or ""),
        "profile_available": bool(info.get("profile_available")),
        "profile_scope": str(info.get("profile_scope") or "none"),
        "profile_fields": list(info.get("profile_fields") or []),
        "profile_records": int(info.get("profile_records") or 0),
        "expires_in": int(info.get("expires_in") or 0),
        "upload": info.get("upload") or {},
    }


def profiles(staged: dict[str, Any], scenario_id: str = "med") -> dict[str, Any]:
    """Fetch only aggregate profiles from the three participant nodes.

    This is the control-plane boundary for the health Agent.  The returned
    objects contain statistics, never rows, identifiers, hashes or envelopes.
    """
    cfg = _load_config()
    if not cfg["configured"] or not cfg["enabled"]:
        raise DistributedError("未配置分布式节点；请填写 demo/distributed-nodes.json")
    ids, _counts = _validate_staged(cfg, staged, scenario_id)
    items: list[dict[str, Any]] = []
    for role in (0, 1, 2):
        node = cfg["role_map"][role]
        payload = _request_json(
            node,
            "/api/node/profile?" + urlencode({"id": ids[role]}),
            timeout=8.0,
            token=cfg["token"],
        )
        if not isinstance(payload, dict):
            raise DistributedError(f"P{role} 节点返回了非对象画像")
        reported = payload.get("role")
        if reported not in (None, "") and int(reported) != role:
            raise DistributedError(f"P{role} 画像角色不匹配")
        payload = dict(payload)
        payload.setdefault("node", node["name"])
        payload.setdefault("url", node["url"])
        items.append(payload)
    return {
        "ok": True,
        "profiles": items,
        "boundary": {
            "mode": "node-local-aggregate",
            "raw_rows_to_control_plane": 0,
            "raw_hashes_to_control_plane": False,
            "envelopes_to_control_plane": False,
            "identifiers_in_profiles": False,
            "min_cell": 50,
        },
    }


def _capacity(payload: dict[str, Any], sizes: dict[int, int]) -> int:
    if not sizes or min(sizes.values()) <= 0:
        raise ValueError("三方集合都不能为空")
    required = max(8, (max(sizes.values()) - 1).bit_length())
    raw = payload.get("capacity_n_log")
    if raw in (None, "", "auto"):
        n_log = required
    else:
        try:
            n_log = int(raw)
        except (TypeError, ValueError):
            raise ValueError("capacity_n_log 必须是整数或 auto") from None
        if n_log < required:
            raise ValueError(
                f"协议容量 2^{n_log} = {2 ** n_log:,} 小于最大集合 {max(sizes.values()):,} 条；"
                f"至少需要 2^{required}"
            )
    if n_log > MAX_N_LOG:
        raise ValueError(f"协议容量最大 2^{MAX_N_LOG} = {MAX_FILE_ITEMS:,} 条/方")
    return n_log


def _wait_senders(cfg: dict[str, Any], run_ids: dict[int, str], nodes: dict[int, dict[str, Any]],
                  timeout: float) -> tuple[dict[int, dict[str, Any]], bool]:
    deadline = time.time() + timeout
    fallback_at = time.time() + _READY_FALLBACK
    snapshots: dict[int, dict[str, Any]] = {}
    used_fallback = False
    while True:
        if _CANCEL.is_set():
            raise DistributedError("本次分布式运行已被取消")
        for role in (1, 2):
            try:
                raw = _poll(role, nodes[role], run_ids[role], cfg["token"])
            except DistributedError as exc:
                raise DistributedError(f"读取 P{role} 状态失败：{exc}") from None
            snapshots[role] = _node_snapshot(role, nodes[role], raw)
            if raw.get("state") in {"failed", "cancelled"}:
                raise DistributedError(
                    f"P{role} 启动失败：{raw.get('message') or '未知原因'}\n" +
                    "\n".join((raw.get("log_tail") or [])[-4:])
                )
        _job_set(nodes=[snapshots[1], snapshots[2]],
                 message=f"P1/P2 已启动；等待双方份额交换完成（P1 {snapshots[1].get('message') or '启动中'}）")
        if all(snapshots[role].get("ready_for_p0") for role in (1, 2)):
            return snapshots, used_fallback
        if all(snapshots[role].get("state") == "running" for role in (1, 2)) and time.time() >= fallback_at:
            used_fallback = True
            return snapshots, used_fallback
        if time.time() > deadline:
            raise DistributedError(
                f"等待 P1/P2 进入监听超时（{timeout:.0f}s）；请检查节点日志和防火墙端口"
            )
        time.sleep(0.5)


def _wait_receiver(cfg: dict[str, Any], run_ids: dict[int, str], nodes: dict[int, dict[str, Any]],
                   timeout: float) -> dict[str, Any]:
    deadline = time.time() + timeout
    last: dict[str, Any] = {}
    while True:
        if _CANCEL.is_set():
            raise DistributedError("本次分布式运行已被取消")
        try:
            raw = _poll(0, nodes[0], run_ids[0], cfg["token"])
        except DistributedError as exc:
            raise DistributedError(f"读取 P0 状态失败：{exc}") from None
        last = _node_snapshot(0, nodes[0], raw)
        with _LOCK:
            existing = {item.get("role"): item for item in (_JOB.get("nodes") or [])}
        existing[0] = last
        _job_set(nodes=[existing[role] for role in (0, 1, 2) if role in existing],
                 stage=4,
                 message=last.get("message") or "P0 正在执行协议")
        if raw.get("state") in {"done", "failed", "cancelled"}:
            if raw.get("state") != "done":
                raise DistributedError(
                    f"P0 运行失败：{raw.get('message') or '未知原因'}\n" +
                    "\n".join((raw.get("log_tail") or [])[-6:])
                )
            return raw
        if time.time() > deadline:
            raise DistributedError(f"P0 运行超过 {timeout:.0f}s，控制面停止等待")
        time.sleep(0.5)


def _collect_senders(cfg: dict[str, Any], run_ids: dict[int, str], nodes: dict[int, dict[str, Any]],
                     timeout: float = 30.0) -> dict[int, dict[str, Any]]:
    deadline = time.time() + timeout
    out: dict[int, dict[str, Any]] = {}
    while True:
        for role in (1, 2):
            try:
                raw = _poll(role, nodes[role], run_ids[role], cfg["token"])
                out[role] = _node_snapshot(role, nodes[role], raw)
            except DistributedError:
                continue
        if all(out.get(role, {}).get("state") in {"done", "failed", "cancelled"} for role in (1, 2)):
            return out
        if time.time() > deadline:
            return out
        time.sleep(0.4)


def _key_lines(*snapshots: dict[str, Any]) -> list[str]:
    keep = ("阶段时间", "总时间", "Total Comm", "mIntersection", "Not reach threshold", "PSI_")
    lines: list[str] = []
    for snapshot in snapshots:
        for line in snapshot.get("log_tail") or []:
            if any(token in line for token in keep):
                lines.append(f"P{snapshot.get('role')}: {line}")
    return lines[-14:]


def run(payload: dict[str, Any]) -> dict[str, Any]:
    if not _RUN_LOCK.acquire(blocking=False):
        raise DistributedError("当前控制面已有一个分布式任务在运行")
    try:
        return _run(payload)
    finally:
        _RUN_LOCK.release()


def _run(payload: dict[str, Any]) -> dict[str, Any]:
    global _CANCEL
    if not isinstance(payload, dict):
        raise ValueError("请求体必须是 JSON 对象")
    cfg = _load_config()
    if not cfg["configured"] or not cfg["enabled"]:
        raise DistributedError("未配置分布式节点；请填写 demo/distributed-nodes.json")
    if cfg["error"]:
        raise DistributedError(cfg["error"])
    live = status(force=True)
    if not live.get("ready"):
        errors = [f"{item['name']}: {item.get('error') or '未就绪'}" for item in live.get("nodes", [])]
        raise DistributedError("分布式节点未全部就绪：" + "；".join(errors))

    with _LOCK:
        if _JOB.get("active"):
            raise DistributedError("当前控制面已有一个分布式任务在运行")
        _CANCEL = threading.Event()
        _JOB.clear()

    run_id = str(payload.get("run_id", "")).strip() or uuid.uuid4().hex[:16]
    if not re.fullmatch(r"^[A-Za-z0-9_.-]{1,80}$", run_id):
        raise ValueError("run_id 只能包含字母、数字、下划线、点和连字符")
    scenario_id = str(payload.get("scenario", "ad"))
    scenario = get_scenario(scenario_id)
    transport = str(payload.get("transport", "relay")).lower()
    if transport not in {"direct", "relay"}:
        raise ValueError("transport 只能是 direct 或 relay")
    staged = payload.get("staged") or {}
    if staged and transport == "direct":
        staged_ids, sizes = _validate_staged(cfg, staged, scenario_id)
        values: dict[int, list[str]] = {}
    elif transport == "relay":
        cfg_file = orchestrator.validate_config({**payload, "mode": "distributed"})
        values = {0: cfg_file["set_a"], 1: cfg_file["set_b"], 2: cfg_file["set_c"]}
        sizes = {role: len(values[role]) for role in values}
        staged_ids = {0: "", 1: "", 2: ""}
    else:
        raise ValueError("direct 模式需要 staged 引用；如果节点不可直连，请选择 relay")

    n_log = _capacity(payload, sizes)
    n = 2 ** n_log
    try:
        threshold = int(payload.get("threshold", 1))
    except (TypeError, ValueError):
        raise ValueError("threshold 必须是整数") from None
    max_threshold = min(sizes.values())
    if threshold < 1 or threshold > max_threshold:
        raise ValueError(f"门限必须在 1..{max_threshold:,} 之间（三方最小集合）")
    if max(sizes.values()) > MAX_FILE_ITEMS:
        raise ValueError(f"单方最多 {MAX_FILE_ITEMS:,} 条；请先抽样")

    nodes = cfg["role_map"]
    peers = {str(role): nodes[role]["advertise_host"] for role in (0, 1, 2)}
    port_base = cfg["port_base"]
    started_at = time.time()
    _job_set(
        active=True,
        run_id=run_id,
        mode="distributed",
        transport=transport,
        scenario=scenario_id,
        scenario_name=scenario["name"],
        stage=1,
        message="启动 P1/P2 节点代理（每个节点只收到自己的集合）",
        started_at=started_at,
        threshold=threshold,
        n_log=n_log,
        port_base=port_base,
        sizes={"a": sizes[0], "b": sizes[1], "c": sizes[2]},
        nodes=[],
        cancelled=False,
        used_fallback=False,
    )

    run_ids: dict[int, str] = {}
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = {
                role: pool.submit(
                    _start_role, role, nodes[role], run_id, n_log, threshold, port_base,
                    peers, cfg["token"], staged_ids.get(role, ""), values.get(role),
                    _RUN_TIMEOUT,
                )
                for role in (1, 2)
            }
            for role in (1, 2):
                try:
                    response = futures[role].result()
                except DistributedError:
                    raise
                run_ids[role] = str(response.get("run_id") or run_id)
                if not response.get("accepted"):
                    raise DistributedError(f"P{role} 节点拒绝启动")
        _job_set(stage=2, message="P1/P2 已启动，等待跨节点份额交换")
        senders, used_fallback = _wait_senders(cfg, run_ids, nodes, _READY_TIMEOUT)
        _job_set(stage=3, nodes=[senders[1], senders[2]], used_fallback=used_fallback,
                 message="P1/P2 已就绪，启动 P0 接收方")
        response0 = _start_role(
            0, nodes[0], run_id, n_log, threshold, port_base, peers, cfg["token"],
            staged_ids.get(0, ""), values.get(0), _RUN_TIMEOUT,
        )
        if not response0.get("accepted"):
            raise DistributedError("P0 节点拒绝启动")
        run_ids[0] = str(response0.get("run_id") or run_id)
        receiver = _wait_receiver(cfg, run_ids, nodes, _RUN_TIMEOUT)
        others = _collect_senders(cfg, run_ids, nodes)
        all_snapshots = {0: _node_snapshot(0, nodes[0], receiver), **others}
        decision = receiver.get("decision")
        # The control plane never keeps intersection elements.  P0's node
        # retains them locally and exposes only a count + digest to us.
        intersection_digest = str(receiver.get("intersection_digest") or "")
        intersection_size = int(receiver.get("intersection_size") or 0) if decision == "accept" else 0
        metrics = {
            "offline_s": float(receiver.get("offline_s") or 0.0),
            "share_s": float(receiver.get("share_s") or 0.0),
            "intersection_s": float(receiver.get("intersection_s") or 0.0),
            "total_s": float(receiver.get("total_s") or 0.0),
            "comm_mb": round(sum(float(item.get("comm_mb") or 0.0) for item in others.values()), 3),
            "parties": 3,
            "threads": 1,
            "security": "semi-honest",
        }
        metrics["online_s"] = round(max(0.0, metrics["total_s"] - metrics["offline_s"]), 3)
        topology = [
            {
                "role": role,
                "role_name": _role_label(role),
                "node": nodes[role]["name"],
                "url": nodes[role]["url"],
                "advertise_host": nodes[role]["advertise_host"],
                "input_count": all_snapshots[role].get("input_count"),
                "state": all_snapshots[role].get("state"),
                "elapsed": all_snapshots[role].get("elapsed"),
                "offline_s": all_snapshots[role].get("offline_s"),
                "share_s": all_snapshots[role].get("share_s"),
                "intersection_s": all_snapshots[role].get("intersection_s"),
                "total_s": all_snapshots[role].get("total_s"),
                "comm_mb": all_snapshots[role].get("comm_mb"),
                "decision": all_snapshots[role].get("decision"),
                "staged_cleared": bool(all_snapshots[role].get("staged_cleared")),
                "log_tail": all_snapshots[role].get("log_tail") or [],
            }
            for role in (0, 1, 2)
        ]
        _job_set(active=False, stage=5, nodes=topology, message="完成", decision=decision,
                 intersection_size=intersection_size, elapsed=round(time.time() - started_at, 2))
        return {
            "run_id": run_id,
            "mode": "distributed",
            "transport": transport,
            "data_mode": "file",
            "scenario": scenario_id,
            "scenario_name": scenario["name"],
            "n": n,
            "n_log": n_log,
            "threshold": threshold,
            "size_a": sizes[0],
            "size_b": sizes[1],
            "size_c": sizes[2],
            "actual_intersection": intersection_size if decision == "accept" else None,
            "reference_intersection": None,
            "reference_matches_protocol": None,
            "intersection_size": intersection_size,
            "intersection_hashes": [],
            "intersection_digest": intersection_digest,
            "intersection_receiver": "P0 node only",
            "decision": decision or "reject",
            "parties": 3,
            "metrics": metrics,
            "stages": _stages_from_metrics(metrics, live=True),
            "topology": topology,
            "privacy": {
                "per_node_only": True,
                "coordinator_received_sets": transport == "relay",
                "plaintext_exchange": False,
                "coordinator_received_intersection": False,
                "note": (
                    "直传模式：浏览器按角色把集合分别上传到对应节点，控制台只收到 staged 引用、条数和摘要，不接收交集元素。"
                    if transport == "direct" else
                    "兼容转发模式：控制台临时接收哈希并转发到各节点，但仍不保留交集元素；生产环境建议使用直传模式。"
                ),
            },
            "source": "真实分布式 Qin-3：P0/P1/P2 由不同节点代理启动，协议消息在节点之间直接传输",
            "note": (
                scenario["note"] +
                f" 本次为真实分布式：A {sizes[0]:,} / B {sizes[1]:,} / C {sizes[2]:,} 条，"
                f"容量 2^{n_log} = {n:,}；每个节点只持有自己的哈希集合。"
            ),
            "key_lines": _key_lines(*[all_snapshots[role] for role in (0, 1, 2)]),
            "protocol": "myPSI-Qin-3 三方概率门限 PSI（分布式角色 0/1/2）",
            "wall_s": round(time.time() - started_at, 2),
            "used_fallback_ready": used_fallback,
        }
    except Exception:
        for role, node in nodes.items():
            if role in run_ids:
                try:
                    _request_json(node, "/api/node/cancel", {"run_id": run_ids[role]},
                                  timeout=3.0, token=cfg["token"])
                except Exception:
                    pass
        _job_set(active=False, stage=5, cancelled=_CANCEL.is_set(),
                 message="已取消" if _CANCEL.is_set() else "运行失败")
        raise


def cancel() -> dict[str, Any]:
    _CANCEL.set()
    snapshot = _job_snapshot()
    run_id = snapshot.get("run_id")
    if not snapshot.get("active") or not run_id:
        return {"cancelled": False, "message": "当前没有运行中的分布式任务"}
    cfg = _load_config()
    killed = 0
    for role, node in cfg["role_map"].items():
        try:
            _request_json(node, "/api/node/cancel", {"run_id": run_id}, timeout=3.0, token=cfg["token"])
            killed += 1
        except Exception:
            pass
    _job_set(message="正在终止各节点进程…")
    return {"cancelled": True, "nodes": killed, "message": "已向各节点发送取消"}

"""Two-party BlazingFastPSI as a real two-node component.

The adapter keeps the two roles separate:

* ``/api/psi2p/node/stage`` runs on the node that owns a party's data.
* ``/api/psi2p/node/start`` starts only that party's process.
* ``/api/psi2p/run`` is a control plane.  It only exchanges stage ids,
  hosts, ports, status, and the final cardinality.  It never receives either
  party's input set.

The optional relay is a blind TCP forwarder.  It carries the PSI protocol
messages between Bob and Alice and records byte counts, but it never parses
or stores payloads.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any
from urllib import error, request
from urllib.parse import urlsplit

THIRD_PARTY = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "thirdparty", "blazingfast-psi")
sys.path.insert(0, THIRD_PARTY)
from tcp_relay import TcpRelay  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
DEMO = os.path.dirname(HERE)
ROOT = os.path.dirname(DEMO)
THIRD = os.path.join(DEMO, "thirdparty", "blazingfast-psi")
RUNNER = os.path.join(THIRD, "run_psi.py")
MANIFEST_PATH = os.path.join(DEMO, "component", "blazingfast-psi-2p.json")
PIPELINE_PATH = os.path.join(DEMO, "component", "pipeline-psi2p.json")
NODE_CONFIG_PATH = os.path.join(DEMO, "psi2p-nodes.json")
DISTRIBUTED_CONFIG_PATH = os.path.join(DEMO, "distributed-nodes.json")

MAX_ITEMS = 1 << 20
STAGE_TTL = float(os.environ.get("PSI2P_STAGE_TTL", "1800"))
DEFAULT_TIMEOUT = float(os.environ.get("PSI2P_TIMEOUT", "300"))
_OPENER = request.build_opener(request.ProxyHandler({}))
_RE_INT = re.compile(r"^(0|[1-9][0-9]{0,9})$")
_RE_ID = re.compile(r"^[A-Za-z0-9_.-]{1,80}$")

_LOCK = threading.RLock()
_STAGED: dict[str, dict[str, Any]] = {}
_RUNS: dict[str, dict[str, Any]] = {}
_RELAYS: dict[str, dict[str, Any]] = {}


class Psi2PError(RuntimeError):
    pass


def _now() -> float:
    return time.time()


def _load_json(path: str, default: Any = None) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return default


def _env(name: str, fallback: str = "") -> str:
    return os.environ.get(name, fallback).strip()


def binary_path() -> str:
    candidates = [
        _env("PSI2P_ALICE_BIN"),
        _env("PAPER_PSI_ALICE_BIN"),
        _env("PAPER_PSI_BIN"),
        os.path.expanduser("~/psi-demo/paper-psi/blazingfast/src/alice"),
        os.path.expanduser("~/psi-demo/paper-psi/src/alice"),
        os.path.join(DEMO, "bin", "alice"),
    ]
    for candidate in candidates:
        if candidate and os.path.isfile(candidate):
            return os.path.expanduser(candidate)
    return os.path.expanduser(candidates[0]) if candidates[0] else ""


def binary_ready() -> bool:
    path = binary_path()
    if not path or not os.path.isfile(path):
        return False
    if os.name != "posix":
        return True
    return os.access(path, os.X_OK)


def _python() -> str:
    return _env("PSI2P_PYTHON") or sys.executable


def _subprocess_env(executable: str) -> dict[str, str]:
    env = os.environ.copy()
    exe_dir = os.path.dirname(os.path.abspath(executable))
    parent = os.path.dirname(exe_dir)
    candidates = [
        exe_dir,
        os.path.join(parent, "deps", "lib"),
        os.path.join(os.path.dirname(parent), "deps", "lib"),
    ]
    current = env.get("LD_LIBRARY_PATH", "")
    paths = [item for item in candidates if item]
    if current:
        paths.append(current)
    env["LD_LIBRARY_PATH"] = os.pathsep.join(paths)
    return env


def _host_of(url: str) -> str:
    parsed = urlsplit(url or "")
    return parsed.hostname or ""


def mpc_capabilities() -> dict[str, Any]:
    try:
        import ptpsi_fcount
        caps = ptpsi_fcount.capabilities()
        caps["error"] = ""
        return caps
    except Exception as exc:  # noqa: BLE001 - capability probe must stay JSON-safe
        return {
            "available": False,
            "error": str(exc),
            "protocol_default": "",
            "protocols": [],
        }


def _check_url(url: str, label: str) -> str:
    value = str(url or "").strip().rstrip("/")
    parsed = urlsplit(value)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise Psi2PError(f"{label} 必须是 http(s) 地址")
    if parsed.username or parsed.password:
        raise Psi2PError(f"{label} 不能包含用户名密码")
    return value


def config() -> dict[str, Any]:
    saved = _load_json(NODE_CONFIG_PATH, {}) or {}
    dist = _load_json(DISTRIBUTED_CONFIG_PATH, {}) or {}
    nodes = dist.get("nodes") if isinstance(dist, dict) else None
    fallback_alice = {}
    fallback_bob = {}
    if isinstance(nodes, list):
        for node in nodes:
            roles = [int(item) for item in (node.get("roles") or []) if str(item).isdigit()]
            if 0 in roles and not fallback_alice:
                fallback_alice = node
            if 2 in roles and not fallback_bob:
                fallback_bob = node
    alice = saved.get("alice") if isinstance(saved.get("alice"), dict) else {}
    bob = saved.get("bob") if isinstance(saved.get("bob"), dict) else {}
    relay = saved.get("relay") if isinstance(saved.get("relay"), dict) else {}
    if not alice and fallback_alice:
        alice = {
            "name": fallback_alice.get("name", "alice"),
            "url": _env("PSI2P_ALICE_URL") or "http://%s:8787" % fallback_alice.get("advertise_host", ""),
            "advertise_host": fallback_alice.get("advertise_host", ""),
        }
    if not bob and fallback_bob:
        bob = {
            "name": fallback_bob.get("name", "bob"),
            "url": _env("PSI2P_BOB_URL") or fallback_bob.get("url", ""),
            "advertise_host": fallback_bob.get("advertise_host", ""),
        }
    alice_url = _env("PSI2P_ALICE_URL") or alice.get("url") or "http://127.0.0.1:8787"
    bob_url = _env("PSI2P_BOB_URL") or bob.get("url") or "http://127.0.0.1:8788"
    relay_url = _env("PSI2P_RELAY_URL") or relay.get("url") or alice_url
    return {
        "alice": {
            "name": alice.get("name") or "Alice",
            "url": alice_url,
            "advertise_host": _env("PSI2P_ALICE_ADVERTISE_HOST") or alice.get("advertise_host") or _host_of(alice_url),
        },
        "bob": {
            "name": bob.get("name") or "Bob",
            "url": bob_url,
            "advertise_host": _env("PSI2P_BOB_ADVERTISE_HOST") or bob.get("advertise_host") or _host_of(bob_url),
        },
        "relay": {
            "name": relay.get("name") or "Relay",
            "url": relay_url,
            "advertise_host": _env("PSI2P_RELAY_ADVERTISE_HOST") or relay.get("advertise_host") or _host_of(relay_url),
        },
        "port": int(saved.get("port") or _env("PSI2P_PORT") or 19100),
        "relay_port": int(saved.get("relay_port") or _env("PSI2P_RELAY_PORT") or 19101),
        "threads": int(saved.get("threads") or _env("PSI2P_THREADS") or max(1, min(os.cpu_count() or 1, 8))),
        "timeout_s": float(saved.get("timeout_s") or DEFAULT_TIMEOUT),
        "mpc": mpc_capabilities(),
    }


def gs_params(threshold: int, rounds: int | None = None, engine: str = "hash") -> dict[str, Any]:
    """Expose the paper's GS parameters and guarantee bands to the page."""
    if int(threshold) < 1:
        raise Psi2PError("门限 k 必须是正整数")
    import ptpsi

    engine = str(engine or "hash").lower()
    if engine == "mpc":
        plan = ptpsi.gs_plan(
            int(threshold), rounds, floor=20, ceiling=1200,
            default_rounds=os.environ.get("PSI_MPC_GS_ROUNDS", "200"),
        )
        plan["engine"] = "mpc"
    else:
        plan = ptpsi.gs_plan(
            int(threshold), rounds, floor=200, ceiling=20000,
            default_rounds=os.environ.get("PSI2P_GS_ROUNDS", "2000"),
        )
        plan["engine"] = "hash"
    plan["formula"] = "tau = floor(rounds * 5p/8)（CCS'23 Thm 2.6）"
    return plan


def info() -> dict[str, Any]:
    return {
        "ok": True,
        "component": _load_json(MANIFEST_PATH, {}) or {},
        "pipeline": _load_json(PIPELINE_PATH, {}) or {},
        "config": config(),
        "binary": {
            "path": binary_path(),
            "available": binary_ready(),
            "runner": RUNNER,
            "python": _python(),
            "hint": "" if binary_ready() else "在 Linux 上编译两方 PSI，或设置 PSI2P_ALICE_BIN。",
        },
        "modes": {
            "p2p": "Bob 直接连接 Alice 的监听端口。",
            "relay": "Bob 连接盲转发中继；中继只转发 PSI 协议字节流。",
        },
        "mpc": mpc_capabilities(),
        "limits": {
            "parties": 2,
            "max_items_per_party": MAX_ITEMS,
            "input_bits": 32,
            "threads_max": 256,
        },
        "node": {
            "name": _env("PSI_NODE_NAME") or socket.gethostname(),
            "bind_host": _env("PSI_BIND_HOST") or "0.0.0.0",
        },
    }


def token_expected() -> str:
    return _env("PSI2P_NODE_TOKEN")


def authorized(headers: Any) -> bool:
    expected = token_expected()
    if not expected:
        return True
    try:
        supplied = headers.get("X-PSI-Node-Token", "") or ""
    except Exception:
        supplied = ""
    return str(supplied).strip() == expected


def _stage_root() -> str:
    root = _env("PSI2P_STAGE_DIR") or os.path.join(tempfile.gettempdir(), "psi2p-staging")
    os.makedirs(root, exist_ok=True)
    try:
        os.chmod(root, 0o700)
    except OSError:
        pass
    return root


def _cleanup_staged() -> None:
    now = _now()
    with _LOCK:
        expired = [key for key, item in _STAGED.items() if item["expires_at"] <= now]
        for key in expired:
            item = _STAGED.pop(key)
            _remove_stage_files(item)


def _remove_stage_files(item: dict[str, Any]) -> None:
    try:
        os.unlink(item["path"])
    except OSError:
        pass
    shutil.rmtree(item["dir"], ignore_errors=True)


def _drop_stage(stage_id: str) -> bool:
    with _LOCK:
        item = _STAGED.pop(str(stage_id or ""), None)
    if item is None:
        return False
    _remove_stage_files(item)
    return True


def _normalize(text: str, mode: str) -> list[int]:
    if not isinstance(text, str):
        raise Psi2PError("输入必须是文本")
    if mode not in {"raw", "sha256_u32"}:
        raise Psi2PError("mode 只能是 raw 或 sha256_u32")
    out: list[int] = []
    seen: set[int] = set()
    for line_no, line in enumerate(text.splitlines(), 1):
        item = line.strip()
        if not item or item.startswith("#"):
            continue
        if mode == "sha256_u32":
            value = int.from_bytes(hashlib.sha256(item.encode("utf-8")).digest()[:4], "big")
        else:
            if not _RE_INT.fullmatch(item):
                raise Psi2PError(f"第 {line_no} 行不是 0..2^32-1 的无符号整数")
            value = int(item)
            if value > 0xFFFFFFFF:
                raise Psi2PError(f"第 {line_no} 行超过 2^32-1")
        if value in seen:
            continue
        seen.add(value)
        out.append(value)
        if len(out) > MAX_ITEMS:
            raise Psi2PError(f"单方最多 {MAX_ITEMS:,} 条；请先抽样")
    if not out:
        raise Psi2PError("集合为空")
    return out


def stage_text(role: str, text: str, mode: str = "raw", label: str = "") -> dict[str, Any]:
    _cleanup_staged()
    if role not in {"alice", "bob"}:
        raise Psi2PError("role 只能是 alice 或 bob")
    values = _normalize(text, mode)
    stage_id = secrets.token_hex(12)
    directory = tempfile.mkdtemp(prefix="psi2p-stage-", dir=_stage_root())
    try:
        os.chmod(directory, 0o700)
    except OSError:
        pass
    path = os.path.join(directory, "input.txt")
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        for value in values:
            handle.write("%d\n" % value)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    digest = hashlib.sha256("\n".join(str(value) for value in values).encode("utf-8")).hexdigest()[:16]
    now = _now()
    record = {
        "stage_id": stage_id,
        "role": role,
        "count": len(values),
        "path": path,
        "dir": directory,
        "created_at": now,
        "expires_at": now + STAGE_TTL,
        "digest": digest,
        "mode": mode,
        "label": str(label or "")[:120],
        "node": _env("PSI_NODE_NAME") or socket.gethostname(),
    }
    with _LOCK:
        _STAGED[stage_id] = record
    return {
        "ok": True,
        "stage_id": stage_id,
        "role": role,
        "count": len(values),
        "digest": digest,
        "mode": mode,
        "expires_at": record["expires_at"],
        "node": record["node"],
        "note": "只有本节点保存这份输入；控制面只收到 stage_id。",
    }


def gs_snapshot(stage_id: str, a: int, b: int, bits: int,
                challenges: list[int] | None = None) -> dict[str, Any]:
    """Per-round GS filter: for each challenge y return SHA-256(x) for h(x)=y.

    Matching the paper's pi_pSize-Test, each round filters X_i to
    X_i^j = {x in X_i : h(x) = y_j}.  Only the SHA-256 of the filtered
    elements leaves the node, so the control plane can test whether
    X_1^j and X_2^j share an element without seeing either set.
    """
    _cleanup_staged()
    try:
        bits = int(bits)
    except (TypeError, ValueError):
        raise Psi2PError("bits 必须是整数") from None
    if not (1 <= bits <= 24):
        raise Psi2PError("bits 必须在 1..24")
    a = int(a) & 0xFFFFFFFF
    if a % 2 == 0:
        a |= 1
    b = int(b) & 0xFFFFFFFF
    if not isinstance(challenges, list) or not challenges:
        raise Psi2PError("challenges 必须是非空整数列表")
    if len(challenges) > 20000:
        raise Psi2PError("challenges 最多 20000 个")
    wanted: set[int] = set()
    for value in challenges:
        try:
            wanted.add(int(value) & ((1 << bits) - 1))
        except (TypeError, ValueError):
            raise Psi2PError("challenges 必须是整数") from None
    with _LOCK:
        item = _STAGED.get(str(stage_id or ""))
        if item is None:
            raise Psi2PError("未知或已过期的 stage_id")
        path = item["path"]
        role = item["role"]
        sid = item["stage_id"]
    salt = ("%08x:%08x:" % (a, b)).encode("ascii")
    buckets: dict[str, list[str]] = {}
    try:
        with open(path, "r", encoding="utf-8") as handle:
            for line in handle:
                text = line.strip()
                if not text:
                    continue
                x = int(text)
                raw = hashlib.sha256(salt + str(x).encode("ascii")).digest()
                y = int.from_bytes(raw[:4], "big") >> (32 - bits)
                if y in wanted:
                    buckets.setdefault(str(y), []).append(
                        hashlib.sha256(str(x).encode("utf-8")).hexdigest()
                    )
    except (OSError, ValueError) as exc:
        raise Psi2PError("读取暂存集合失败：%s" % exc) from None
    return {
        "ok": True,
        "stage_id": sid,
        "role": role,
        "bits": bits,
        "challenges": len(wanted),
        "filtered": sum(len(v) for v in buckets.values()),
        "buckets": buckets,
        "note": "只返回命中轮的 SHA-256；未命中元素不离开节点。",
    }


def staged_info(stage_id: str) -> dict[str, Any]:
    _cleanup_staged()
    with _LOCK:
        item = _STAGED.get(str(stage_id or ""))
        if item is None:
            raise Psi2PError("未知或已过期的 stage_id")
        return {
            "ok": True,
            "stage_id": item["stage_id"],
            "role": item["role"],
            "count": item["count"],
            "digest": item["digest"],
            "mode": item["mode"],
            "label": item["label"],
            "node": item["node"],
            "expires_at": item["expires_at"],
        }


def discard_staged(stage_id: str) -> dict[str, Any]:
    with _LOCK:
        item = _STAGED.get(str(stage_id or ""))
        if item is None:
            raise Psi2PError("未知或已过期的 stage_id")
        role = item["role"]
    removed = _drop_stage(stage_id)
    return {
        "ok": True,
        "stage_id": str(stage_id),
        "role": role,
        "removed": removed,
        "note": "本节点已删除暂存文件；控制台和其他节点从未收到这份输入。",
    }

def _run_view(run: dict[str, Any]) -> dict[str, Any]:
    elapsed = (run["ended_at"] or _now()) - run["started_at"]
    result = run.get("result") or {}
    payload = {
        "ok": run["state"] != "failed",
        "run_id": run["run_id"],
        "role": run["role"],
        "state": run["state"],
        "node": run["node"],
        "port": run["port"],
        "peer_host": run["peer_host"],
        "transport": run["transport"],
        "input_count": run["input_count"],
        "elapsed_s": round(elapsed, 3),
        "log_tail": run["logs"][-8:],
        "error": run.get("error", ""),
        "staged_cleared": bool(run.get("staged_cleared")),
    }
    if result:
        payload["result"] = result
        if run["role"] == "alice":
            payload["intersection"] = result.get("intersection")
        else:
            payload["intersection"] = None
    return payload


def start_node_run(payload: dict[str, Any]) -> dict[str, Any]:
    role = str(payload.get("role", "")).lower()
    if role not in {"alice", "bob"}:
        raise Psi2PError("role 只能是 alice 或 bob")
    stage_id = str(payload.get("stage_id", ""))
    with _LOCK:
        stage = _STAGED.get(stage_id)
        if stage is None:
            raise Psi2PError("未知或已过期的 stage_id")
        if stage["role"] != role:
            raise Psi2PError("stage_id 属于另一方，不能在本节点启动")
        active = [item for item in _RUNS.values() if item["state"] in {"starting", "running"}]
        if active:
            raise Psi2PError("本节点已有 PSI 运行；请等待结束或先取消")
    if not binary_ready():
        raise Psi2PError("两方 PSI 二进制未就绪：" + binary_path())
    try:
        port = int(payload.get("port"))
    except (TypeError, ValueError):
        raise Psi2PError("port 必须是整数") from None
    if port < 1 or port > 65535:
        raise Psi2PError("port 必须是 1..65535")
    peer_host = str(payload.get("peer_host", "")).strip() or "127.0.0.1"
    if role == "bob" and not peer_host:
        raise Psi2PError("Bob 需要 peer_host")
    transport = str(payload.get("transport", "p2p")).lower()
    if transport not in {"p2p", "relay"}:
        raise Psi2PError("transport 只能是 p2p 或 relay")
    try:
        threads = int(payload.get("threads") or config()["threads"])
    except (TypeError, ValueError):
        threads = config()["threads"]
    threads = max(1, min(threads, 256))
    try:
        timeout = float(payload.get("timeout_s") or DEFAULT_TIMEOUT)
    except (TypeError, ValueError):
        timeout = DEFAULT_TIMEOUT

    run_id = secrets.token_hex(10)
    workdir = tempfile.mkdtemp(prefix="psi2p-run-")
    json_path = os.path.join(workdir, "result.json")
    log_path = os.path.join(workdir, "run.log")
    command = [
        _python(), RUNNER,
        "--alice", binary_path(),
        "--role", role,
        "--port", str(port),
        "--threads", str(threads),
        "--timeout", str(max(1.0, timeout)),
        "--transport", transport,
        "--json-out", json_path,
    ]
    command.extend(["--input-a" if role == "alice" else "--input-b", stage["path"]])
    if role == "bob":
        command.extend(["--connect-host", peer_host])
    log_handle = open(log_path, "wb")
    try:
        process = subprocess.Popen(
            command,
            stdout=log_handle,
            stderr=subprocess.STDOUT,
            env=_subprocess_env(binary_path()),
        )
    except OSError as exc:
        log_handle.close()
        raise Psi2PError(f"无法启动两方 PSI：{exc}") from None

    run = {
        "run_id": run_id,
        "role": role,
        "stage_id": stage_id,
        "state": "starting",
        "started_at": _now(),
        "ended_at": 0.0,
        "process": process,
        "json_path": json_path,
        "log_path": log_path,
        "workdir": workdir,
        "log_handle": log_handle,
        "logs": [],
        "result": None,
        "error": "",
        "port": port,
        "peer_host": peer_host,
        "transport": transport,
        "input_count": stage["count"],
        "node": _env("PSI_NODE_NAME") or socket.gethostname(),
    }
    with _LOCK:
        _RUNS[run_id] = run
    threading.Thread(target=_wait_run, args=(run_id,), daemon=True).start()
    return {
        "ok": True,
        "run_id": run_id,
        "role": role,
        "state": "starting",
        "port": port,
        "peer_host": peer_host,
        "transport": transport,
        "input_count": stage["count"],
        "node": run["node"],
    }


def _wait_run(run_id: str) -> None:
    with _LOCK:
        run = _RUNS.get(run_id)
    if run is None:
        return
    time.sleep(0.2)
    with _LOCK:
        if run["state"] == "starting":
            run["state"] = "running"
    try:
        code = run["process"].wait()
        run["ended_at"] = _now()
        state = "failed"
        error = ""
        result: dict[str, Any] | None = None
        if code != 0:
            error = f"进程退出码 {code}"
        else:
            result = _load_json(run["json_path"], None)
            if not isinstance(result, dict):
                error = "进程没有写出合法 JSON"
                result = None
            elif not result.get("ok"):
                error = result.get("error") or "两方 PSI 运行失败"
            elif run["role"] == "alice" and int(result.get("intersection", -1)) < 0:
                error = "Alice 没有返回交集基数"
            else:
                state = "completed"
        # The party's input is single-use: once the protocol exits, the staged
        # file is removed on this node before the final state is published.
        cleared = _drop_stage(run.get("stage_id", ""))
        run["staged_cleared"] = cleared
        run["state"] = state
        run["error"] = error
        if result is not None:
            run["result"] = result
    except Exception as exc:  # noqa: BLE001 - keep the node responsive
        run["staged_cleared"] = _drop_stage(run.get("stage_id", ""))
        run["state"] = "failed"
        run["error"] = f"运行线程异常：{exc}"
        run["ended_at"] = _now()
    finally:
        try:
            run["log_handle"].close()
        except OSError:
            pass
        try:
            with open(run["log_path"], "r", encoding="utf-8", errors="replace") as handle:
                run["logs"] = handle.read()[-4000:].splitlines()
        except OSError:
            pass


def node_status(run_id: str) -> dict[str, Any]:
    with _LOCK:
        run = _RUNS.get(str(run_id or ""))
        if run is None:
            raise Psi2PError("未知 run_id")
        return _run_view(run)


def cancel_node_run(run_id: str) -> dict[str, Any]:
    with _LOCK:
        run = _RUNS.get(str(run_id or ""))
        if run is None:
            raise Psi2PError("未知 run_id")
        run["state"] = "failed"
        run["error"] = "已取消"
        run["ended_at"] = _now()
        process = run["process"]
    killed = False
    try:
        if process.poll() is None:
            process.kill()
            killed = True
    except OSError:
        pass
    return {"ok": True, "cancelled": True, "killed": killed, "run_id": run_id}

def relay_start(payload: dict[str, Any]) -> dict[str, Any]:
    target_host = str(payload.get("target_host", "")).strip()
    if not target_host:
        raise Psi2PError("relay 需要 target_host")
    try:
        target_port = int(payload.get("target_port"))
    except (TypeError, ValueError):
        raise Psi2PError("relay 需要 target_port") from None
    if target_port < 1 or target_port > 65535:
        raise Psi2PError("target_port 必须是 1..65535")
    listen_host = str(payload.get("listen_host", "0.0.0.0")).strip() or "0.0.0.0"
    try:
        listen_port = int(payload.get("listen_port") or 0)
    except (TypeError, ValueError):
        listen_port = 0
    relay = TcpRelay(listen_host, listen_port, target_host, target_port)
    try:
        relay.start()
    except OSError as exc:
        raise Psi2PError(f"中继监听失败：{exc}") from None
    relay_id = secrets.token_hex(8)
    with _LOCK:
        _RELAYS[relay_id] = {"relay": relay, "started_at": _now()}
    return {
        "ok": True,
        "relay_id": relay_id,
        "listen_host": relay.listen_host,
        "listen_port": relay.port,
        "target_host": target_host,
        "target_port": target_port,
        "plaintext_inspected": False,
        "payload_logged": False,
    }


def relay_status(relay_id: str) -> dict[str, Any]:
    with _LOCK:
        item = _RELAYS.get(str(relay_id or ""))
        if item is None:
            raise Psi2PError("未知 relay_id")
        stats = item["relay"].stats()
    stats.update({"ok": True, "relay_id": relay_id})
    return stats


def relay_stop(relay_id: str) -> dict[str, Any]:
    with _LOCK:
        item = _RELAYS.pop(str(relay_id or ""), None)
    if item is None:
        raise Psi2PError("未知 relay_id")
    stats = item["relay"].stats()
    item["relay"].stop()
    stats.update({"ok": True, "relay_id": relay_id, "stopped": True})
    return stats


def _http_json(base: str, path: str, payload: dict[str, Any] | None = None,
               timeout: float = 30.0) -> dict[str, Any]:
    base = _check_url(base, "节点地址")
    url = base + path
    data = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    token = token_expected()
    if token:
        headers["X-PSI-Node-Token"] = token
    req = request.Request(url, data=data, headers=headers,
                          method="POST" if payload is not None else "GET")
    try:
        with _OPENER.open(req, timeout=max(1.0, timeout)) as response:
            body = response.read()
    except error.HTTPError as exc:
        try:
            detail = json.loads(exc.read().decode("utf-8", "replace"))
            message = detail.get("error") or str(exc)
        except Exception:
            message = str(exc)
        raise Psi2PError(f"{url} -> {message}") from None
    except Exception as exc:
        raise Psi2PError(f"{url} 不可达：{exc}") from None
    try:
        result = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise Psi2PError(f"{url} 返回的不是 JSON") from None
    if not isinstance(result, dict):
        raise Psi2PError(f"{url} 返回的不是 JSON 对象")
    return result


def _node_status(base: str, run_id: str) -> dict[str, Any]:
    return _http_json(base, f"/api/psi2p/node/status?run_id={run_id}", timeout=15)


def _stop_node(base: str, run_id: str) -> None:
    try:
        _http_json(base, "/api/psi2p/node/cancel", {"run_id": run_id}, timeout=10)
    except Psi2PError:
        pass

def run_distributed(payload: dict[str, Any]) -> dict[str, Any]:
    alice_url = _check_url(payload.get("alice_url"), "Alice 节点")
    bob_url = _check_url(payload.get("bob_url"), "Bob 节点")
    transport = str(payload.get("transport", "p2p")).lower()
    if transport not in {"p2p", "relay"}:
        raise Psi2PError("transport 只能是 p2p 或 relay")
    relay_url = _check_url(payload.get("relay_url") or alice_url, "中转节点") if transport == "relay" else ""
    alice_stage = str(payload.get("alice_stage", "")).strip()
    bob_stage = str(payload.get("bob_stage", "")).strip()
    if not alice_stage or not bob_stage:
        raise Psi2PError("需要 alice_stage 和 bob_stage")
    threshold_raw = payload.get("threshold")
    threshold: int | None = None
    if threshold_raw not in (None, ""):
        try:
            threshold = int(threshold_raw)
        except (TypeError, ValueError):
            raise Psi2PError("threshold 必须是正整数") from None
        if threshold < 1:
            raise Psi2PError("threshold 必须大于等于 1")
    try:
        port = int(payload.get("port") or config()["port"])
        relay_port = int(payload.get("relay_port") or config()["relay_port"])
        threads = int(payload.get("threads") or config()["threads"])
        timeout_s = float(payload.get("timeout_s") or config()["timeout_s"])
    except (TypeError, ValueError):
        raise Psi2PError("port/relay_port/threads/timeout_s 必须是数字") from None
    if not (1 <= port <= 65535 and 1 <= relay_port <= 65535):
        raise Psi2PError("端口必须在 1..65535")
    threads = max(1, min(threads, 256))
    timeout_s = max(5.0, min(timeout_s, 3600.0))
    alice_host = str(payload.get("alice_advertise_host") or _host_of(alice_url)).strip()
    relay_host = str(payload.get("relay_advertise_host") or _host_of(relay_url or alice_url)).strip()

    alice_stage_info = _http_json(alice_url, f"/api/psi2p/node/staged?id={alice_stage}", timeout=15)
    bob_stage_info = _http_json(bob_url, f"/api/psi2p/node/staged?id={bob_stage}", timeout=15)
    if str(alice_stage_info.get("role")) != "alice":
        raise Psi2PError("alice_stage 不是 Alice 节点上的输入")
    if str(bob_stage_info.get("role")) != "bob":
        raise Psi2PError("bob_stage 不是 Bob 节点上的输入")

    started = _now()
    gs_result: dict[str, Any] | None = None
    if payload.get("gs_gate"):
        if threshold is None:
            raise Psi2PError("启用 pTPSI 概率门限时必须先填门限 k")
        engine = str(payload.get("gs_engine") or "hash").lower()
        if engine not in {"hash", "mpc"}:
            raise Psi2PError("gs_engine 只能是 hash 或 mpc")
        if engine == "mpc":
            import ptpsi_fcount
            protocol = str(payload.get("gs_protocol") or "").lower()
            if protocol == "auto":
                protocol = ""
            if protocol not in {"", "emulate", "semi2k"}:
                raise Psi2PError("gs_protocol 只能是 auto、emulate 或 semi2k")
            gs_result = ptpsi_fcount.mpc_size_test(
                alice_url, bob_url, alice_stage, bob_stage, threshold,
                payload.get("gs_rounds"),
                payload.get("gs_max_set"),
                protocol or None,
            )
        else:
            import ptpsi
            gs_result = ptpsi.size_test(
                alice_url, bob_url, alice_stage, bob_stage, threshold,
                payload.get("gs_rounds"),
            )
        if not gs_result["accept"]:
            return {
                "ok": True,
                "available": True,
                "mode": "distributed-2-node",
                "transport": transport,
                "parties": 2,
                "protocol": "CCS'23 pTPSI (GS probabilistic size test)",
                "result_scope": "probabilistic threshold only; bottom returned",
                "intersection": None,
                "threshold": threshold,
                "decision": "reject",
                "stage": "gs",
                "gs": gs_result,
                "input_a": int(alice_stage_info.get("count", 0)),
                "input_b": int(bob_stage_info.get("count", 0)),
                "elapsed_s": round(_now() - started, 3),
                "cleanup": {
                    "alice_staged_cleared": False,
                    "bob_staged_cleared": False,
                    "policy": "GS rejected before PSI; both staged inputs are kept until TTL so k can be retried",
                },
                "note": "pTPSI: the size test failed, so no PSI was started and the only output is bottom.",
            }

    alice_run = ""
    bob_run = ""
    relay_id = ""
    relay_final: dict[str, Any] = {"used": False}
    try:
        alice_start = _http_json(alice_url, "/api/psi2p/node/start", {
            "role": "alice",
            "stage_id": alice_stage,
            "port": port,
            "transport": transport,
            "threads": threads,
            "timeout_s": timeout_s,
        }, timeout=20)
        alice_run = str(alice_start.get("run_id", ""))
        time.sleep(0.8)
        alice_now = _node_status(alice_url, alice_run)
        if alice_now.get("state") == "failed":
            raise Psi2PError("Alice 启动失败：" + str(alice_now.get("error") or ""))

        if transport == "relay":
            relay_target = str(payload.get("relay_target_host") or "").strip()
            if not relay_target:
                relay_target = "127.0.0.1" if _host_of(relay_url) == _host_of(alice_url) else alice_host
            relay_start_resp = _http_json(relay_url, "/api/psi2p/relay/start", {
                "listen_host": "0.0.0.0",
                "listen_port": relay_port,
                "target_host": relay_target,
                "target_port": port,
            }, timeout=20)
            relay_id = str(relay_start_resp.get("relay_id", ""))
            bob_peer = relay_host
            bob_port = int(relay_start_resp.get("listen_port") or relay_port)
        else:
            bob_peer = alice_host
            bob_port = port

        bob_start = _http_json(bob_url, "/api/psi2p/node/start", {
            "role": "bob",
            "stage_id": bob_stage,
            "port": bob_port,
            "peer_host": bob_peer,
            "transport": transport,
            "threads": threads,
            "timeout_s": timeout_s,
        }, timeout=20)
        bob_run = str(bob_start.get("run_id", ""))

        deadline = _now() + timeout_s + 60.0
        alice_now: dict[str, Any] = {}
        bob_now: dict[str, Any] = {}
        while _now() < deadline:
            alice_now = _node_status(alice_url, alice_run)
            bob_now = _node_status(bob_url, bob_run)
            if alice_now.get("state") in {"completed", "failed"} and bob_now.get("state") in {"completed", "failed"}:
                break
            time.sleep(0.5)

        if relay_id:
            try:
                relay_final = relay_status(relay_id)
            except Psi2PError:
                relay_final = {"used": True, "relay_id": relay_id}
            try:
                relay_stop(relay_id)
            except Psi2PError:
                pass
            relay_id = ""

        ok = alice_now.get("state") == "completed" and bob_now.get("state") == "completed"
        intersection = alice_now.get("intersection") if ok else None
        if ok:
            try:
                intersection = int(intersection)
            except (TypeError, ValueError):
                ok = False
        decision = ""
        reported_intersection = intersection
        if ok and gs_result is not None:
            # pTPSI: the GS test is the gate.  If it passed we proceed to PSI
            # and return the cardinality; the exact size is not re-gated.
            decision = "accept" if gs_result.get("accept") else "reject"
            if decision == "reject":
                reported_intersection = None
        elif ok and threshold is not None:
            decision = "accept" if intersection is not None and intersection >= threshold else "reject"
            if decision == "reject":
                # TPSI fallback: below k the only output is ⊥.
                reported_intersection = None
        result = {
            "ok": ok,
            "available": True,
            "mode": "distributed-2-node",
            "transport": transport,
            "parties": 2,
            "protocol": (
                "CCS'23 pTPSI (GS size test -> BlazingFastPSI)"
                if gs_result is not None else "BlazingFastPSI online phase"
            ),
            "result_scope": "intersection cardinality only; element recovery is not implemented",
            "stage": "psi" if gs_result is not None else "",
            "gs": gs_result,
            "intersection": reported_intersection,
            "threshold": threshold,
            "decision": decision,
            "threshold_semantics": (
                "intersection >= k accepted; otherwise only ⊥ is returned"
                if threshold is not None else "no threshold; exact cardinality is returned"
            ),
            "input_a": int(alice_stage_info.get("count", 0)),
            "input_b": int(bob_stage_info.get("count", 0)),
            "port": port,
            "bob_port": bob_port if transport == "relay" else port,
            "alice_host": alice_host,
            "bob_peer": bob_peer if bob_run else "",
            "elapsed_s": round(_now() - started, 3),
            "alice": {
                "node": alice_stage_info.get("node"),
                "run_id": alice_run,
                "state": alice_now.get("state"),
                "elapsed_s": alice_now.get("elapsed_s"),
                "intersection": (
                    alice_now.get("intersection")
                    if ok and decision != "reject" else None
                ),
                "error": alice_now.get("error", ""),
            },
            "bob": {
                "node": bob_stage_info.get("node"),
                "run_id": bob_run,
                "state": bob_now.get("state"),
                "elapsed_s": bob_now.get("elapsed_s"),
                "error": bob_now.get("error", ""),
            },
            "relay": relay_final if transport == "relay" else {"used": False},
            "privacy": {
                "alice_holds": "only Alice's staged input",
                "bob_holds": "only Bob's staged input",
                "control_plane_received_sets": False,
                "control_plane_received": (
                    ["stage_id", "host", "port", "status", "threshold k", "decision"]
                    if threshold is not None else
                    ["stage_id", "host", "port", "status", "intersection cardinality"]
                ),
                "below_threshold_leaks_cardinality": False if threshold is not None else None,
                "relay_sees": "PSI protocol bytes only" if transport == "relay" else "not used",
                "relay_plaintext_inspected": False,
                "relay_payload_logged": False,
            },
            "cleanup": {
                "alice_staged_cleared": bool(alice_now.get("staged_cleared")),
                "bob_staged_cleared": bool(bob_now.get("staged_cleared")),
                "policy": "each node deletes its staged input as soon as the PSI process exits",
            },
            "note": (
                "Two-party pTPSI demo: the GS probabilistic size test gates the run, "
                "then BlazingFastPSI returns the cardinality. It does not return elements; "
                "the GS statistics are computed on ell-bit hash images, not on plaintext sets."
                if gs_result is not None else
                "Two-party exact PSI on two nodes with an optional threshold gate; "
                "it is not the CCS'23 probabilistic GS/F-count protocol and it does not return elements."
            ),
        }
        if not ok:
            result["error"] = alice_now.get("error") or bob_now.get("error") or "两方 PSI 未完成"
        return result
    except Exception:
        if alice_run:
            _stop_node(alice_url, alice_run)
        if bob_run:
            _stop_node(bob_url, bob_run)
        if relay_id:
            try:
                relay_stop(relay_id)
            except Psi2PError:
                pass
        raise

def selftest(rounds: int = 8, size: int = 100, threads: int = 4) -> dict[str, Any]:
    """Run the component on loopback with synthetic data.

    This is a functional self-test, not the privacy demo: both processes run
    on this machine.  The two-node path is exercised by ``run_distributed``.
    """
    if not binary_ready():
        return {"ok": False, "available": False, "error": "两方 PSI 二进制未就绪", "binary": binary_path()}
    rounds = max(1, min(int(rounds), 32))
    size = max(2, min(int(size), 100000))
    threads = max(1, min(int(threads), 256))
    results = []
    passed = 0
    started = _now()
    for index in range(rounds):
        base = 100000 + index * 10000
        alice_values = list(range(base, base + size))
        bob_values = list(range(base + size // 2, base + size + size // 2))
        expected = size // 2
        workdir = tempfile.mkdtemp(prefix="psi2p-selftest-")
        path_a = os.path.join(workdir, "a.txt")
        path_b = os.path.join(workdir, "b.txt")
        with open(path_a, "w", encoding="utf-8", newline="\n") as handle:
            handle.write("\n".join(str(value) for value in alice_values) + "\n")
        with open(path_b, "w", encoding="utf-8", newline="\n") as handle:
            handle.write("\n".join(str(value) for value in bob_values) + "\n")
        command = [
            _python(), RUNNER,
            "--alice", binary_path(),
            "--mode", "p2p",
            "--connect-host", "127.0.0.1",
            "--port", "0",
            "--threads", str(threads),
            "--timeout", "120",
            "--input-a", path_a,
            "--input-b", path_b,
        ]
        try:
            completed = subprocess.run(command, capture_output=True, text=True,
                                       timeout=180, env=_subprocess_env(binary_path()))
            parsed = None
            for line in reversed((completed.stdout or "").splitlines()):
                line = line.strip()
                if line.startswith("{"):
                    parsed = json.loads(line)
                    break
            if parsed is None:
                results.append({"round": index + 1, "ok": False,
                                "error": "no JSON", "stderr_tail": (completed.stderr or "")[-800:]})
            else:
                got = int(parsed.get("intersection", -1))
                ok = bool(parsed.get("ok")) and got == expected
                passed += 1 if ok else 0
                results.append({
                    "round": index + 1,
                    "ok": ok,
                    "expected": expected,
                    "intersection": got,
                    "elapsed_s": parsed.get("elapsed_s"),
                    "communication_mb": parsed.get("communication_mb"),
                    "input_a": parsed.get("input_a"),
                    "input_b": parsed.get("input_b"),
                })
        except subprocess.TimeoutExpired:
            results.append({"round": index + 1, "ok": False, "error": "timeout"})
        finally:
            shutil.rmtree(workdir, ignore_errors=True)
    return {
        "ok": passed == rounds,
        "available": True,
        "rounds": rounds,
        "size": size,
        "threads": threads,
        "passed": passed,
        "failed": rounds - passed,
        "elapsed_s": round(_now() - started, 3),
        "scope": "loopback component self-test; not a privacy demo",
        "results": results,
    }

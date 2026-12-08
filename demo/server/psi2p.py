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
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any
from urllib import error, request
from urllib.parse import quote, urlsplit

THIRD_PARTY = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "thirdparty", "blazingfast-psi")
sys.path.insert(0, THIRD_PARTY)
from tcp_relay import TcpRelay  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
DEMO = os.path.dirname(HERE)
ROOT = os.path.dirname(DEMO)
import upload_crypto  # noqa: E402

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
_CA_BUNDLE = os.path.join(DEMO, "state", "tls", "trusted.pem")
_HTTPS_OPENERS: dict[str, Any] = {}


def _https_opener(url: str):
    """Verify node HTTPS against the local certificate whitelist.

    Nodes use self-signed certificates whose CN is the node name, so hostname
    matching is disabled; the chain is still verified against ``trusted.pem``,
    which contains only the node certificates.
    """
    if not str(url).lower().startswith("https://"):
        return _OPENER
    bundle = _env("PSI2P_CA_BUNDLE") or _CA_BUNDLE
    if not os.path.isfile(bundle):
        raise Psi2PError(
            "缺少 https 信任包 demo/state/tls/trusted.pem；"
            "请把两台节点的 web.pem 合并进去后重试"
        )
    try:
        stamp = os.path.getmtime(bundle)
    except OSError:
        stamp = 0.0
    key = "%s:%s" % (os.path.abspath(bundle), stamp)
    opener = _HTTPS_OPENERS.get(key)
    if opener is None:
        context = ssl.create_default_context(cafile=bundle)
        context.check_hostname = False
        context.verify_mode = ssl.CERT_REQUIRED
        if hasattr(ssl, "TLSVersion"):
            context.minimum_version = ssl.TLSVersion.TLSv1_2
        opener = request.build_opener(
            request.ProxyHandler({}), request.HTTPSHandler(context=context)
        )
        _HTTPS_OPENERS.clear()
        _HTTPS_OPENERS[key] = opener
    return opener

_LOCK = threading.RLock()
_STAGED: dict[str, dict[str, Any]] = {}
_RUNS: dict[str, dict[str, Any]] = {}
_RELAYS: dict[str, dict[str, Any]] = {}


class Psi2PError(RuntimeError):
    pass


TLS_DIR = os.path.join(DEMO, "state", "tls")
_TLS_CACHE: dict[str, Any] = {}
_TLS_LOCK = threading.Lock()


def _tls_enabled() -> bool:
    return _env("PSI2P_TLS", "1").lower() not in {"0", "false", "off", "no"}


def _cert_fingerprint(path: str) -> str:
    with open(path, "r", encoding="ascii", errors="replace") as handle:
        pem = handle.read()
    der = ssl.PEM_cert_to_DER_cert(pem)
    return hashlib.sha256(der).hexdigest()


def tls_info(force: bool = False) -> dict[str, Any]:
    """Per-node TLS identity for the PSI transport (self-signed + pinned)."""
    with _TLS_LOCK:
        if _TLS_CACHE and not force:
            return dict(_TLS_CACHE)
        info: dict[str, Any] = {
            "enabled": False,
            "reason": "",
            "cert": "",
            "key": "",
            "fingerprint": "",
            "cert_pem": "",
            "kind": "TLS 1.2+，SHA-256 证书指纹固定",
        }
        if not _tls_enabled():
            info["reason"] = "PSI2P_TLS=0，已关闭传输层加密"
            _TLS_CACHE.clear()
            _TLS_CACHE.update(info)
            return dict(info)
        openssl = shutil.which("openssl")
        if not openssl:
            info["reason"] = "未找到 openssl，无法生成节点证书"
            _TLS_CACHE.clear()
            _TLS_CACHE.update(info)
            return dict(info)
        name = _env("PSI2P_NODE_NAME") or socket.gethostname() or "psi-node"
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", name) or "psi-node"
        os.makedirs(TLS_DIR, mode=0o700, exist_ok=True)
        cert = os.path.join(TLS_DIR, safe + ".pem")
        key = os.path.join(TLS_DIR, safe + ".key")
        if not (os.path.isfile(cert) and os.path.isfile(key)):
            proc = subprocess.run(
                [openssl, "req", "-x509", "-newkey", "rsa:2048", "-sha256", "-nodes",
                 "-days", "365", "-subj", f"/CN={safe}", "-keyout", key, "-out", cert],
                capture_output=True, text=True, timeout=60,
            )
            if proc.returncode != 0:
                info["reason"] = "生成证书失败：" + ((proc.stderr or proc.stdout or "")[-300:])
                _TLS_CACHE.clear()
                _TLS_CACHE.update(info)
                return dict(info)
            try:
                os.chmod(key, 0o600)
            except OSError:
                pass
        try:
            with open(cert, "r", encoding="ascii", errors="replace") as handle:
                pem = handle.read()
            info.update({
                "enabled": True,
                "cert": cert,
                "key": key,
                "fingerprint": _cert_fingerprint(cert),
                "cert_pem": pem,
            })
        except OSError as exc:
            info["reason"] = f"读取证书失败：{exc}"
        _TLS_CACHE.clear()
        _TLS_CACHE.update(info)
        return dict(info)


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
        caps["local_available"] = bool(caps.get("available"))
        caps["remote"] = False
        caps["remote_console"] = ""
        caps["remote_error"] = ""
        if not caps["local_available"]:
            remote = ptpsi_fcount.remote_capabilities()
            caps["remote"] = bool(remote.get("available"))
            caps["remote_console"] = str(remote.get("console") or "")
            caps["remote_error"] = str(remote.get("error") or "")
            if caps["remote"]:
                caps["available"] = True
                caps["protocol_default"] = (
                    str(remote.get("protocol_default") or "")
                    or str(caps.get("protocol_default") or "")
                    or "semi2k"
                )
                for item in caps.get("protocols") or []:
                    if item.get("id") == "semi2k":
                        item["available"] = bool(remote.get("semi2k"))
                    elif item.get("id") == "emulate":
                        item["available"] = bool(remote.get("emulate"))
                caps["note"] = (
                    f"本机没有 MP-SPDZ；GS 的 F-count 将转发到 "
                    f"{caps['remote_console']} 执行。"
                )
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


def _node_url(role: str) -> str:
    role = str(role or "").lower()
    if role not in {"alice", "bob"}:
        raise Psi2PError("role 只能是 alice 或 bob")
    return _check_url(config()[role]["url"], "节点地址")


def probe_node(role: str) -> dict[str, Any]:
    """Public node status for the console; the browser never opens node TLS."""
    url = _node_url(role)
    try:
        data = _http_json(url, "/api/psi2p", timeout=8)
    except Psi2PError as exc:
        return {"ok": False, "role": role, "url": url, "error": str(exc)}
    node = data.get("node") or {}
    binary = data.get("binary") or {}
    tls = data.get("tls") or {}
    return {
        "ok": True,
        "role": role,
        "url": url,
        "node": node.get("name") or "unknown",
        "binary": bool(binary.get("available")),
        "tls": {
            "enabled": bool(tls.get("enabled")),
            "fingerprint": tls.get("fingerprint"),
        },
    }


def staged_remote(role: str, stage_id: str) -> dict[str, Any]:
    """Fetch stage metadata through the control plane without any input data."""
    url = _node_url(role)
    data = _http_json(url, "/api/psi2p/node/staged?id=" + quote(str(stage_id or ""), safe=""), timeout=15)
    if str(data.get("role")) != str(role):
        raise Psi2PError(f"这个 stage_id 属于 {data.get('role')}，不能填在 {role} 这里")
    return data


def list_staged(role: str, max_age: float = 1800.0) -> dict[str, Any]:
    """List recent stage uploads owned by this node.

    Only safe coordination metadata is returned: stage id, element count,
    digest, label and expiry.  The staged set, its plaintext and any
    per-element hashes never leave the node through this call.
    """
    role = str(role or "").lower()
    if role not in {"alice", "bob"}:
        raise Psi2PError("role 只能是 alice 或 bob")
    try:
        window = float(max_age)
    except (TypeError, ValueError):
        window = 1800.0
    window = max(1.0, min(window, STAGE_TTL))
    _cleanup_staged()
    now = _now()
    cutoff = now - window
    items: list[dict[str, Any]] = []
    with _LOCK:
        for item in _STAGED.values():
            if item["role"] != role or item["created_at"] < cutoff:
                continue
            items.append({
                "stage_id": item["stage_id"],
                "role": item["role"],
                "count": item["count"],
                "mode": item["mode"],
                "label": item["label"],
                "node": item["node"],
                "created_at": item["created_at"],
                "expires_at": item["expires_at"],
                "age_s": round(now - item["created_at"], 1),
                "expires_in": max(0, round(item["expires_at"] - now, 1)),
                "encrypted": bool(item.get("encrypted")),
            })
    items.sort(key=lambda entry: entry["created_at"], reverse=True)
    return {
        "ok": True,
        "role": role,
        "items": items,
        "total": len(items),
        "max_age": window,
        "now": now,
        "node": _env("PSI_NODE_NAME") or socket.gethostname(),
        "note": "只返回 stage_id、条数和有效期；不返回集合、元素或哈希。",
    }


def staged_live(role: str, max_age: float = 1800.0) -> dict[str, Any]:
    """Ask one node for its recent uploads through the control plane."""
    url = _node_url(role)
    path = "/api/psi2p/node/staged/live?role=%s&max_age=%s" % (
        quote(str(role or ""), safe=""),
        quote(str(max_age or 1800), safe=""),
    )
    try:
        data = _http_json(url, path, timeout=10)
    except Psi2PError as exc:
        return {
            "ok": False,
            "role": str(role or "").lower(),
            "url": url,
            "items": [],
            "total": 0,
            "error": str(exc),
        }
    if str(data.get("role")) != str(role).lower():
        raise Psi2PError(f"节点返回的角色是 {data.get('role')}，与请求的 {role} 不一致")
    data["url"] = url
    return data


def node_sample(payload: dict[str, Any]) -> dict[str, Any]:
    """Generate a small deterministic sample entirely on this node."""
    role = str(payload.get("role", "")).lower()
    if role not in {"alice", "bob"}:
        raise Psi2PError("role 只能是 alice 或 bob")
    size = int(payload.get("size") or 100)
    common = int(payload.get("common") or 50)
    if not (1 <= size <= 10000):
        raise Psi2PError("样例大小必须在 1..10000")
    if not (0 <= common <= size):
        raise Psi2PError("公共元素数必须在 0..size")
    base = 100000 if role == "alice" else 100000 + size - common
    text = "\n".join(str(base + index) for index in range(size))
    return stage_text(role, text, "raw", "node-sample")


def stage_pair_samples() -> dict[str, Any]:
    """Ask each node to generate its own sample; only stage ids return."""
    result: dict[str, Any] = {"ok": True}
    for role in ("alice", "bob"):
        url = _node_url(role)
        try:
            result[role] = _http_json(
                url, "/api/psi2p/node/sample",
                {"role": role, "size": 100, "common": 50}, timeout=60,
            )
        except Psi2PError as exc:
            raise Psi2PError(f"{role} 节点生成样例失败：{exc}") from None
    return result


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
        "tls": tls_info(),
        "upload": upload_crypto.describe(),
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


def stage_text(role: str, text: str, mode: str = "raw", label: str = "",
               encrypted: bool = False) -> dict[str, Any]:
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
        "encrypted": bool(encrypted),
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
        "encrypted": bool(encrypted),
        "note": "只有本节点保存这份输入；控制面只收到 stage_id。",
    }


def upload_public_key() -> dict[str, Any]:
    """Node upload public key for browser-side envelope encryption."""
    return upload_crypto.public_material()


def stage_upload(payload: dict[str, Any]) -> dict[str, Any]:
    """Stage an upload that arrives as an encrypted envelope.

    Plaintext uploads stay available only for local diagnostics and are
    rejected by default.  The sample button still calls ``stage_text`` directly
    because the sample is generated on the node and never crosses the network.
    """
    role = str(payload.get("role", "")).lower()
    if role not in {"alice", "bob"}:
        raise Psi2PError("role 只能是 alice 或 bob")
    label = str(payload.get("label", ""))[:120]
    mode = str(payload.get("mode", "raw")).lower()
    envelope = payload.get("envelope")
    if isinstance(envelope, dict):
        try:
            text = upload_crypto.open_envelope(envelope, role)
        except ValueError as exc:
            raise Psi2PError(str(exc)) from None
        result = stage_text(role, text, mode, label, encrypted=True)
        result["upload_alg"] = upload_crypto.ALG
        return result
    if upload_crypto.require_envelope():
        raise Psi2PError(
            "上传必须使用信封加密：浏览器先用节点公钥封装 AES 密钥，再上传密文。"
            "请从 HTTPS 参与方页面提交，或显式设置 PSI2P_REQUIRE_ENVELOPE=0 仅供本机调试。")
    raw_set = payload.get("set", payload.get("hashes"))
    if raw_set is not None:
        text = "\n".join(str(item) for item in raw_set)
        mode = "raw"
    else:
        text = str(payload.get("text", ""))
    result = stage_text(role, text, mode, label, encrypted=False)
    result["upload_alg"] = "plaintext-debug"
    return result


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
        "transport_security": (result.get("transport_security") or {}),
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
    tls = tls_info()
    tls_on = bool(payload.get("tls")) and bool(tls.get("enabled"))
    if tls_on:
        peer_pem = str(payload.get("tls_peer_cert") or "")
        peer_pin = str(payload.get("tls_peer_fingerprint") or "").strip().lower()
        if role == "alice":
            command.extend(["--tls-server", "--tls-cert", tls["cert"], "--tls-key", tls["key"]])
            if peer_pem.strip():
                if len(peer_pin) != 64:
                    raise Psi2PError("Alice 的 TLS 双向校验需要 Bob 的 SHA-256 证书指纹")
                peer_path = os.path.join(workdir, "peer-bob.pem")
                with open(peer_path, "w", encoding="ascii", newline="\n") as handle:
                    handle.write(peer_pem)
                command.extend([
                    "--tls-peer-cert", peer_path,
                    "--tls-peer-fingerprint", peer_pin,
                ])
        else:
            if not peer_pem.strip() or len(peer_pin) != 64:
                raise Psi2PError("Bob 的 TLS 启动需要 Alice 的证书和指纹")
            peer_path = os.path.join(workdir, "peer-alice.pem")
            with open(peer_path, "w", encoding="ascii", newline="\n") as handle:
                handle.write(peer_pem)
            command.extend([
                "--tls-client", "--tls-cert", tls["cert"], "--tls-key", tls["key"],
                "--tls-peer-cert", peer_path,
                "--tls-peer-fingerprint", peer_pin,
            ])
    elif payload.get("tls"):
        raise Psi2PError("节点未启用 TLS：" + str(tls.get("reason") or "未知原因"))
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
        # A relay left over from an aborted run can still own this port.  Drop
        # the stale one (same port, same process) and retry once; a port held
        # by an unrelated program still fails loudly.
        stale = ""
        if listen_port:
            with _LOCK:
                for rid, item in _RELAYS.items():
                    try:
                        held = int(item["relay"].listen_port)
                    except (TypeError, ValueError):
                        continue
                    if held == listen_port:
                        stale = rid
                        break
        if not stale:
            raise Psi2PError(f"中继监听失败：{exc}") from None
        relay_stop(stale)
        try:
            relay.start()
        except OSError as retry_exc:
            raise Psi2PError(f"中继监听失败：{retry_exc}") from None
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
    opener = _https_opener(url)
    try:
        with opener.open(req, timeout=max(1.0, timeout)) as response:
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


def _proxy_mpc_run(payload: dict[str, Any], console: str) -> dict[str, Any]:
    """Forward an MPC run to a Linux console that has MP-SPDZ binaries."""
    console = str(console or "").strip().rstrip("/")
    if not console:
        raise Psi2PError("远端 MPC 控制台地址为空")
    started = _now()
    body = json.dumps(payload).encode("utf-8")
    req = request.Request(
        console + "/api/psi2p/run",
        data=body,
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    try:
        with request.build_opener(request.ProxyHandler({})).open(req, timeout=1200) as response:
            data = json.loads(response.read().decode("utf-8"))
    except error.HTTPError as exc:
        try:
            detail = exc.read().decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            detail = str(exc)
        message = detail
        try:
            parsed = json.loads(detail)
            if isinstance(parsed, dict) and parsed.get("error"):
                message = str(parsed["error"])
        except Exception:  # noqa: BLE001
            pass
        message = message.replace("两方 PSI 接口异常：", "", 1)
        if "PSI_MPC_MAX_SET" in message or "桶宽超限" in message:
            message = message.rstrip("。") + "。处理办法：大幅提高门限 k，或把 GS 引擎改成 SHA-256。"
        raise Psi2PError(message) from None
    except Exception as exc:  # noqa: BLE001
        raise Psi2PError(f"远端 MPC 控制台 {console} 不可用：{exc}") from None
    if not isinstance(data, dict):
        raise Psi2PError("远端 MPC 控制台返回的不是 JSON 对象")

    elapsed = round(_now() - started, 3)
    gs = data.get("gs") if isinstance(data.get("gs"), dict) else {}
    gs_s = float(gs.get("elapsed_s") or 0.0)
    psi_values = []
    for role in ("alice", "bob"):
        node = data.get(role) if isinstance(data.get(role), dict) else {}
        value = node.get("elapsed_s")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            psi_values.append(float(value))
    psi_s = max(psi_values) if psi_values else 0.0
    data["elapsed_s"] = elapsed
    data["timings"] = {
        "stage_lookup_s": 0.0,
        "gs_s": round(gs_s, 3),
        "psi_s": round(psi_s, 3),
        "orchestration_s": round(max(0.0, elapsed - gs_s - psi_s), 3),
    }
    data["mpc_execution"] = {"mode": "remote-console", "console": console}
    note = str(data.get("note") or "").strip()
    data["note"] = (note + " " if note else "") + (
        f"MPC（F-count）由远端控制台 {console} 执行；本机只转发请求。"
    )
    return data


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

    stage_started = _now()
    alice_stage_info = _http_json(alice_url, f"/api/psi2p/node/staged?id={alice_stage}", timeout=15)
    bob_stage_info = _http_json(bob_url, f"/api/psi2p/node/staged?id={bob_stage}", timeout=15)
    stage_lookup_s = _now() - stage_started
    if str(alice_stage_info.get("role")) != "alice":
        raise Psi2PError("alice_stage 不是 Alice 节点上的输入")
    if str(bob_stage_info.get("role")) != "bob":
        raise Psi2PError("bob_stage 不是 Bob 节点上的输入")

    started = _now()
    gs_result: dict[str, Any] | None = None
    gs_wall_s = 0.0
    if payload.get("gs_gate"):
        gs_started = _now()
        if threshold is None:
            raise Psi2PError("启用 pTPSI 概率门限时必须先填门限 k")
        engine = str(payload.get("gs_engine") or "hash").lower()
        if engine not in {"hash", "mpc"}:
            raise Psi2PError("gs_engine 只能是 hash 或 mpc")
        if engine == "mpc":
            import ptpsi_fcount
            local_caps = ptpsi_fcount.capabilities()
            if not local_caps.get("available"):
                remote = ptpsi_fcount.remote_capabilities()
                if remote.get("available"):
                    return _proxy_mpc_run(payload, str(remote.get("console") or ""))
            protocol = str(payload.get("gs_protocol") or "").lower()
            if protocol == "auto":
                protocol = ""
            if protocol not in {"", "emulate", "semi2k"}:
                raise Psi2PError("gs_protocol 只能是 auto、emulate 或 semi2k")
            try:
                gs_result = ptpsi_fcount.mpc_size_test(
                    alice_url, bob_url, alice_stage, bob_stage, threshold,
                    payload.get("gs_rounds"),
                    payload.get("gs_max_set"),
                    protocol or None,
                )
            except RuntimeError as exc:
                raise Psi2PError(str(exc)) from None
        else:
            import ptpsi
            gs_result = ptpsi.size_test(
                alice_url, bob_url, alice_stage, bob_stage, threshold,
                payload.get("gs_rounds"),
            )
        gs_wall_s = _now() - gs_started
        if not gs_result["accept"]:
            elapsed = round(_now() - started, 3)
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
                "elapsed_s": elapsed,
                "timings": {
                    "stage_lookup_s": round(stage_lookup_s, 3),
                    "gs_s": round(gs_wall_s, 3),
                    "psi_s": 0.0,
                    "orchestration_s": round(max(0.0, elapsed - gs_wall_s), 3),
                },
                "cleanup": {
                    "alice_staged_cleared": False,
                    "bob_staged_cleared": False,
                    "policy": "GS rejected before PSI; both staged inputs are kept until TTL so k can be retried",
                },
                "note": "pTPSI: the size test failed, so no PSI was started and the only output is bottom.",
            }

    alice_tls: dict[str, Any] = {}
    bob_tls: dict[str, Any] = {}
    tls_started = _now()
    try:
        alice_tls = (_http_json(alice_url, "/api/psi2p", timeout=10) or {}).get("tls") or {}
        bob_tls = (_http_json(bob_url, "/api/psi2p", timeout=10) or {}).get("tls") or {}
    except Psi2PError:
        alice_tls = {}
        bob_tls = {}
    tls_probe_s = _now() - tls_started
    tls_requested = payload.get("tls", True) is not False
    tls_ready = tls_requested and bool(alice_tls.get("enabled")) and bool(bob_tls.get("enabled"))
    if tls_requested and not tls_ready:
        raise Psi2PError(
            "链路加密不可用："
            f"Alice={alice_tls.get('reason') or '未返回证书'}；"
            f"Bob={bob_tls.get('reason') or '未返回证书'}。"
            "修复 openssl/证书后重试；如确需明文传输可显式传 tls=false。"
        )

    alice_run = ""
    bob_run = ""
    relay_id = ""
    relay_final: dict[str, Any] = {"used": False}
    psi_started = _now()
    try:
        alice_start = _http_json(alice_url, "/api/psi2p/node/start", {
            "role": "alice",
            "stage_id": alice_stage,
            "port": port,
            "transport": transport,
            "threads": threads,
            "timeout_s": timeout_s,
            "tls": tls_ready,
            "tls_peer_cert": bob_tls.get("cert_pem", "") if tls_ready else "",
            "tls_peer_fingerprint": bob_tls.get("fingerprint", "") if tls_ready else "",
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
            "tls": tls_ready,
            "tls_peer_cert": alice_tls.get("cert_pem", "") if tls_ready else "",
            "tls_peer_fingerprint": alice_tls.get("fingerprint", "") if tls_ready else "",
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
        psi_wall_s = _now() - psi_started
        node_elapsed = [
            float(value) for value in (
                alice_now.get("elapsed_s"), bob_now.get("elapsed_s"),
            )
            if isinstance(value, (int, float)) and not isinstance(value, bool)
        ]
        psi_s = max(node_elapsed) if node_elapsed else psi_wall_s
        elapsed = round(_now() - started, 3)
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
            "elapsed_s": elapsed,
            "timings": {
                "stage_lookup_s": round(stage_lookup_s, 3),
                "gs_s": round(gs_wall_s, 3),
                "psi_s": round(psi_s, 3),
                "orchestration_s": round(max(0.0, elapsed - gs_wall_s - psi_s), 3),
                "tls_probe_s": round(tls_probe_s, 3),
            },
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
            "transport_security": (
                (alice_now.get("transport_security") or bob_now.get("transport_security"))
                if ok else {"mode": "tls" if tls_ready else "plain-tcp"}
            ) or {"mode": "plain-tcp"},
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
                "relay_sees": (
                    ("TLS bytes only" if tls_ready else "PSI protocol bytes only")
                    if transport == "relay" else "not used"
                ),
                "transport": (
                    "TLS 1.2+ mutual certificate pinning (Alice and Bob)"
                    if tls_ready else "plain TCP"
                ),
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

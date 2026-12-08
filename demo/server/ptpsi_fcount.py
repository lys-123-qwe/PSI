from __future__ import annotations

"""GS gate backed by the official MP-SPDZ F-count-SPDZ.mpc structure.

For each GS challenge y the two nodes return the SHA-256 of the elements that
survive h(x) = y.  Those filtered buckets are written as MP-SPDZ private inputs
and the adapter renders the upstream circuit's variable-length bucket/index
arrays, privately counts how many buckets contain a common element, and reveals
only ``count > tau``.  This is the F-count step the paper uses inside
pi_pSize-Test.  The upstream F-count-SPDZ.mpc is kept unchanged; the adapter
only supplies the undefined P2_count and the per-round bucket lengths.
"""

import hashlib
import json
import math
import os
import secrets
import sys
import time
from typing import Any
from urllib import request as urlrequest

HERE = os.path.dirname(os.path.abspath(__file__))
DEMO = os.path.dirname(HERE)
FCOUNT_DIR = os.path.join(DEMO, "thirdparty", "ptpsi-ccs23", "fcount")
if FCOUNT_DIR not in sys.path:
    sys.path.insert(0, FCOUNT_DIR)

import run_fcount  # noqa: E402
from ptpsi import _post, gs_plan, parameters  # noqa: E402

MOD63 = (1 << 63) - 1
DEFAULT_MPC = run_fcount.OFFICIAL_MPC


def _to_field(digest_hex: str) -> int:
    try:
        value = int(digest_hex[:16], 16)
    except (TypeError, ValueError):
        value = int(hashlib.sha256(str(digest_hex).encode("utf-8")).hexdigest()[:16], 16)
    return (value % MOD63) + 1


def _flatten(rows: list[list[int]]) -> list[int]:
    return [item for row in rows for item in row]


def _mp_spdz_dir() -> str:
    return os.path.expanduser(os.environ.get("PSI_MP_SPDZ", "~/TPSST/MP-SPDZ"))


def capabilities() -> dict[str, Any]:
    """Report what the MPC back end can actually run on this machine."""
    root = _mp_spdz_dir()
    emulate = os.path.isfile(os.path.join(root, "emulate.x"))
    semi2k = os.path.isfile(os.path.join(root, "semi2k-party.x"))
    official = os.path.isfile(DEFAULT_MPC)
    default = "semi2k" if semi2k else ("emulate" if emulate else "")
    return {
        "available": bool(official and (emulate or semi2k)),
        "mp_spdz": root,
        "emulate": emulate,
        "semi2k": semi2k,
        "official_circuit": DEFAULT_MPC,
        "official_circuit_present": official,
        "protocol_default": default,
        "protocols": [
            {"id": "semi2k", "available": semi2k, "label": "真两方 semi2k（两个进程 + 网络）"},
            {"id": "emulate", "available": emulate, "label": "单进程 emulate（只验证电路，不含网络）"},
        ],
    }


_REMOTE_CACHE: dict[str, Any] = {"key": "", "at": 0.0, "value": None}
_REMOTE_TTL = 20.0


def _remote_urls() -> list[str]:
    """Return configured remote console URLs, env first then remote-mpc.txt."""
    env = os.environ.get("PSI_MPC_REMOTE_CONSOLE", "").strip()
    if env:
        raw = env.replace(";", "\n").replace(",", "\n").splitlines()
    else:
        path = os.path.join(DEMO, "remote-mpc.txt")
        if not os.path.isfile(path):
            return []
        with open(path, "r", encoding="utf-8-sig") as handle:
            raw = handle.readlines()
    urls = []
    for line in raw:
        value = str(line).split("#", 1)[0].strip()
        if value:
            urls.append(value.rstrip("/"))
    return urls


def remote_capabilities() -> dict[str, Any]:
    """Probe a Linux console that has MP-SPDZ, so Windows can delegate MPC."""
    urls = _remote_urls()
    key = ";".join(urls)
    now = time.time()
    cached = _REMOTE_CACHE.get("value")
    if (
        cached is not None
        and _REMOTE_CACHE.get("key") == key
        and now - float(_REMOTE_CACHE.get("at") or 0.0) < _REMOTE_TTL
    ):
        return cached
    result: dict[str, Any] = {
        "available": False,
        "console": "",
        "protocol_default": "",
        "emulate": False,
        "semi2k": False,
        "mp_spdz": "",
        "error": "" if urls else "未配置远端 MPC 控制台（可设置 PSI_MPC_REMOTE_CONSOLE 或 demo/remote-mpc.txt）",
    }
    opener = urlrequest.build_opener(urlrequest.ProxyHandler({}))
    errors = []
    for url in urls:
        try:
            req = urlrequest.Request(
                url + "/api/psi2p/config",
                headers={"Accept": "application/json"},
                method="GET",
            )
            with opener.open(req, timeout=2.0) as response:
                cfg = json.loads(response.read().decode("utf-8"))
            mpc = cfg.get("mpc") or {}
            if mpc.get("available"):
                result.update({
                    "available": True,
                    "console": url,
                    "protocol_default": str(mpc.get("protocol_default") or ""),
                    "emulate": bool(mpc.get("emulate")),
                    "semi2k": bool(mpc.get("semi2k")),
                    "mp_spdz": str(mpc.get("mp_spdz") or ""),
                    "error": "",
                })
                break
            errors.append(f"{url}: 控制台在线但 MP-SPDZ 未就绪")
        except Exception as exc:  # noqa: BLE001 - probe must stay JSON-safe
            errors.append(f"{url}: {exc}")
    if not result["available"] and errors:
        result["error"] = "；".join(errors[-2:])
    _REMOTE_CACHE.update({"key": key, "at": now, "value": result})
    return result


def mpc_size_test(
    alice_url: str,
    bob_url: str,
    alice_stage: str,
    bob_stage: str,
    threshold: int,
    rounds: int | None = None,
    max_set: int | None = None,
    protocol: str | None = None,
) -> dict[str, Any]:
    plan = gs_plan(
        int(threshold), rounds, floor=20, ceiling=1200,
        default_rounds=os.environ.get("PSI_MPC_GS_ROUNDS", "200"),
    )
    ell, p = plan["ell"], plan["p"]
    total = plan["rounds"]

    a = secrets.randbits(32) | 1
    b = secrets.randbits(32)
    challenges = [secrets.randbits(ell) for _ in range(total)]
    alice = _post(alice_url, {
        "stage_id": alice_stage, "a": a, "b": b, "bits": ell,
        "challenges": challenges,
    })
    bob = _post(bob_url, {
        "stage_id": bob_stage, "a": a, "b": b, "bits": ell,
        "challenges": challenges,
    })
    rows_a: list[list[int]] = []
    rows_b: list[list[int]] = []
    biggest = 1
    for y in challenges:
        left = [_to_field(item) for item in (alice.get("buckets") or {}).get(str(y), [])]
        right = [_to_field(item) for item in (bob.get("buckets") or {}).get(str(y), [])]
        biggest = max(biggest, len(left), len(right))
        rows_a.append(left)
        rows_b.append(right)

    cap = int(max_set if max_set is not None else os.environ.get("PSI_MPC_MAX_SET", "64"))
    cap = max(1, min(cap, 64))
    if biggest > cap:
        ratio = float(biggest) / float(cap)
        need_bits = max(0, int(math.ceil(math.log(max(1.0, ratio), 2))))
        min_k = 2 ** max(0, ell + need_bits - 2) + 1
        raise RuntimeError(
            f"MPC F-count 桶宽超限：当前单桶最大 {biggest} 条，适配层上限 {cap}。"
            f"当前 k={threshold}、ℓ={ell}；在这份数据量下请把 k 提高到约 {min_k} 以上，"
            "或把 GS 引擎改成 SHA-256。不能静默截断，否则 F-count 会算错。"
        )
    lengths_a = [len(row) for row in rows_a]
    lengths_b = [len(row) for row in rows_b]
    target = plan["tau"]

    caps = capabilities()
    proto = str(protocol or os.environ.get("PSI_MPC_PROTOCOL") or caps["protocol_default"]).lower()
    if proto not in {"emulate", "semi2k"}:
        raise RuntimeError("gs_protocol 只能是 emulate 或 semi2k")
    if proto == "semi2k" and not caps["semi2k"]:
        raise RuntimeError(
            "semi2k-party.x 未编译：请在服务器执行 make -C ~/TPSST/MP-SPDZ -j$(nproc) semi2k-party.x"
        )
    if proto == "emulate" and not caps["emulate"]:
        raise RuntimeError("emulate.x 不存在：请在服务器执行 make -C ~/TPSST/MP-SPDZ emulate.x")
    mp_spdz = caps["mp_spdz"]
    emulate = proto != "semi2k"
    input_player_b = 0 if emulate else 1
    source = run_fcount.render_official_template(
        DEFAULT_MPC, lengths_a, lengths_b, target, input_player_b=input_player_b,
    )
    program = "gsmpc_" + hashlib.sha1(source.encode("utf-8")).hexdigest()[:12]
    timeout = float(os.environ.get("PSI_MPC_TIMEOUT", "900"))
    started = time.time()
    run_fcount._compile(mp_spdz, program, source, timeout)
    compile_s = time.time() - started
    run_started = time.time()
    if emulate:
        with run_fcount.InputGuard(mp_spdz, _flatten(rows_a) + _flatten(rows_b)):
            output = run_fcount._run_emulate(mp_spdz, program, timeout)
    else:
        with run_fcount.InputGuard(mp_spdz, _flatten(rows_a), _flatten(rows_b)):
            output = run_fcount._run_semi2k(mp_spdz, program, timeout)
    compare = run_fcount._parse_output(output)
    run_s = time.time() - run_started
    elapsed = round(compile_s + run_s, 3)
    return {
        "ok": True,
        "stage": "gs-mpc",
        "engine": "mp-spdz-fcount",
        "protocol": "MP-SPDZ " + ("emulate" if emulate else "semi2k"),
        "threshold": int(threshold),
        "ell": ell,
        "p": round(p, 6),
        "rounds": total,
        "max_set": biggest,
        "bucket_width": biggest,
        "bucket_items_a": sum(lengths_a),
        "bucket_items_b": sum(lengths_b),
        "tau": target,
        "target": target,
        "bands": plan["bands"],
        "confidence": plan["confidence"],
        "rounds_recommended": plan["rounds_recommended"],
        "hits": None,
        "count_revealed": False,
        "accept": bool(compare),
        "decision": "accept" if compare else "reject",
        "compile_s": round(compile_s, 3),
        "run_s": round(run_s, 3),
        "elapsed_s": elapsed,
        "circuit": "F-count-SPDZ.mpc",
        "circuit_adapter": "fcount/F-count-SPDZ.runtime.mpc.in",
        "official_sha256": run_fcount.sha256_file(DEFAULT_MPC),
        "variable_buckets": True,
        "scope": (
            "MP-SPDZ emulate 单进程明文模拟；两方输入合并到 P0；"
            "已按官方 F-count-SPDZ 的变长桶/index 结构生成电路"
            if emulate else
            "MP-SPDZ semi2k 两方在线执行；官方 F-count-SPDZ 变长桶/index 结构；"
            "桶内交集非空判断在 MPC 内完成"
        ),
        "note": (
            "官方 F-count-SPDZ.mpc 原文件保留不变；适配层补上 P2_count 和每轮桶长度。"
            "电路只公开 count > tau 的比较位，不公开 count；这不是论文 2^20 的优化 F-count。"
        ),
    }

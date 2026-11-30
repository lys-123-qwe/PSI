#!/usr/bin/env python3
"""Two-party TLS end-to-end evidence for the BlazingFastPSI component.

This is deliberately separate from the Qin-3 8x100 batch report: the two
components have different protocols and different test plans, so their
evidence must not be mixed on the component page.

The script stages Alice's and Bob's inputs on their own nodes, drives the
control plane, and records:

* expected threshold decision and observed decision;
* TLS version / cipher / mutual pinning / loopback-only plaintext socket;
* whether each node deleted its staged file when the run finished.

It writes a sanitized report with no control URL, node host or filesystem path.

Example::

    python demo/scripts/psi2p_tls_check.py --control http://127.0.0.1:8787
"""

from __future__ import annotations

import argparse
import json
import os
import ssl
import sys
import time
from typing import Any
from urllib import error, request


DEFAULT_CONTROL = "http://127.0.0.1:8787"
DEFAULT_CAFILE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "state", "tls", "trusted.pem")
SERVER_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "server")
if SERVER_DIR not in sys.path:
    sys.path.insert(0, SERVER_DIR)
import upload_crypto  # noqa: E402

_TLS_CONTEXT: ssl.SSLContext | None = None


def http_json(method: str, url: str, payload: dict[str, Any] | None = None,
              timeout: float = 600.0, token: str = "") -> tuple[int, dict[str, Any]]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    req = request.Request(url, data=body, method=method)
    req.add_header("Accept", "application/json")
    if body is not None:
        req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("X-PSI-Node-Token", token)
    try:
        with request.urlopen(req, timeout=timeout, context=_TLS_CONTEXT) as response:
            data = json.loads(response.read().decode("utf-8"))
            return response.status, data if isinstance(data, dict) else {"data": data}
    except error.HTTPError as exc:
        try:
            detail = json.loads(exc.read().decode("utf-8", "replace"))
            message = detail.get("error") or str(exc)
        except Exception:
            message = str(exc)
        return exc.code, {"error": message}


def stage(node: str, role: str, text: str, label: str, token: str) -> dict[str, Any]:
    code, keyinfo = http_json("GET", node.rstrip("/") + "/api/psi2p/node/pubkey",
                              timeout=30, token=token)
    if code != 200 or not keyinfo.get("key"):
        raise RuntimeError(f"{role} 上传公钥读取失败：{keyinfo.get('error') or code}")
    envelope = upload_crypto.seal(keyinfo["key"], text, role)
    code, data = http_json("POST", node.rstrip("/") + "/api/psi2p/node/stage", {
        "role": role,
        "envelope": envelope,
        "mode": "raw",
        "label": label,
    }, timeout=60, token=token)
    if code != 200 or not data.get("stage_id"):
        raise RuntimeError(f"{role} 暂存失败：{data.get('error') or code}")
    return data


def run_once(control: str, alice_url: str, bob_url: str, alice_stage: str,
             bob_stage: str, transport: str, threshold: int, port: int,
             relay_port: int, token: str) -> dict[str, Any]:
    payload = {
        "alice_url": alice_url,
        "bob_url": bob_url,
        "relay_url": alice_url,
        "alice_stage": alice_stage,
        "bob_stage": bob_stage,
        "transport": transport,
        "port": port,
        "relay_port": relay_port,
        "threads": 8,
        "timeout_s": 300,
        "threshold": threshold,
        "tls": True,
    }
    code, data = http_json("POST", control.rstrip("/") + "/api/psi2p/run", payload,
                           timeout=600, token=token)
    if code != 200:
        raise RuntimeError(data.get("error") or f"运行失败 HTTP {code}")
    return data


def check(data: dict[str, Any], expected: str, common: int) -> list[str]:
    problems = []
    if not data.get("ok"):
        problems.append("运行未成功")
    if data.get("decision") != expected:
        problems.append(f"期望 {expected}，实际 {data.get('decision')}")
    if expected == "accept":
        if data.get("intersection") != common:
            problems.append(f"交集期望 {common}，实际 {data.get('intersection')}")
    elif data.get("intersection") is not None:
        problems.append("拒绝时仍返回了交集基数")
    tsec = data.get("transport_security") or {}
    if tsec.get("mode") != "tls":
        problems.append(f"链路不是 TLS：{tsec.get('mode')}")
    version = str(tsec.get("tls_version") or "")
    if not (version.startswith("TLSv1.2") or version.startswith("TLSv1.3")):
        problems.append(f"TLS 版本异常：{version or '空'}")
    if not tsec.get("mutual"):
        problems.append("没有双向证书校验")
    if not tsec.get("plaintext_loopback_only"):
        problems.append("PSI 明文口没有限制在回环地址")
    cleanup = data.get("cleanup") or {}
    if not (cleanup.get("alice_staged_cleared") and cleanup.get("bob_staged_cleared")):
        problems.append("运行结束后仍有节点暂存文件未删除")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description="两方 PSI TLS 端到端验收")
    parser.add_argument("--control", default=os.environ.get("PSI_CONTROL", DEFAULT_CONTROL))
    parser.add_argument("--alice", default="")
    parser.add_argument("--bob", default="")
    parser.add_argument("--size", type=int, default=100)
    parser.add_argument("--common", type=int, default=50)
    parser.add_argument("--accept-k", type=int, default=40)
    parser.add_argument("--reject-k", type=int, default=60)
    parser.add_argument("--port", type=int, default=19100)
    parser.add_argument("--relay-port", type=int, default=19101)
    parser.add_argument("--token", default=os.environ.get("PSI_NODE_TOKEN", ""))
    parser.add_argument("--cafile", default=os.environ.get("PSI2P_CA_BUNDLE", DEFAULT_CAFILE))
    parser.add_argument("--out", default=os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "data", "psi2p-tls-report.json"))
    args = parser.parse_args()

    global _TLS_CONTEXT
    if os.path.isfile(args.cafile):
        _TLS_CONTEXT = ssl.create_default_context(cafile=args.cafile)
        _TLS_CONTEXT.check_hostname = False
        _TLS_CONTEXT.verify_mode = ssl.CERT_REQUIRED
        if hasattr(ssl, "TLSVersion"):
            _TLS_CONTEXT.minimum_version = ssl.TLSVersion.TLSv1_2
    else:
        print(f"警告：找不到信任包 {args.cafile}，HTTPS 节点请求会失败", file=sys.stderr)

    if args.common > args.size:
        print("--common 不能大于 --size", file=sys.stderr)
        return 2

    control = args.control.rstrip("/")
    alice_url = args.alice.rstrip("/")
    bob_url = args.bob.rstrip("/")
    if not alice_url or not bob_url:
        code, cfg = http_json("GET", control + "/api/psi2p/config", timeout=20, token=args.token)
        if code != 200:
            print(f"读取配置失败：{cfg.get('error') or code}", file=sys.stderr)
            return 2
        alice_url = alice_url or str((cfg.get("alice") or {}).get("url") or "").rstrip("/")
        bob_url = bob_url or str((cfg.get("bob") or {}).get("url") or "").rstrip("/")
    if not alice_url or not bob_url:
        print("配置里没有 Alice/Bob 节点地址，请显式传 --alice/--bob", file=sys.stderr)
        return 2

    base = 100000
    bob_base = base + args.size - args.common
    alice_text = "\n".join(str(base + i) for i in range(args.size))
    bob_text = "\n".join(str(bob_base + i) for i in range(args.size))

    cases = [
        ("p2p", "accept", args.accept_k),
        ("relay", "reject", args.reject_k),
    ]
    upload_https = alice_url.startswith("https://") and bob_url.startswith("https://")
    records = []
    failures = 0
    for transport, expected, threshold in cases:
        alice: dict[str, Any] = {}
        bob: dict[str, Any] = {}
        try:
            alice = stage(alice_url, "alice", alice_text, "tls-evidence", args.token)
            bob = stage(bob_url, "bob", bob_text, "tls-evidence", args.token)
            started = time.time()
            data = run_once(control, alice_url, bob_url, alice["stage_id"], bob["stage_id"],
                            transport, threshold, args.port, args.relay_port, args.token)
            wall = round(time.time() - started, 2)
            problems = check(data, expected, args.common)
            if not upload_https:
                problems.append("浏览器/控制面到节点的上传地址不是 HTTPS")
            if not (alice.get("encrypted") and bob.get("encrypted")):
                problems.append("上传没有使用信封加密")
        except Exception as exc:  # noqa: BLE001 - report one failed case
            data = {}
            wall = None
            problems = [str(exc)]
        tsec = data.get("transport_security") or {}
        cleanup = data.get("cleanup") or {}
        passed = not problems
        failures += 0 if passed else 1
        record = {
            "transport": transport,
            "size_a": args.size,
            "size_b": args.size,
            "common": args.common,
            "threshold": threshold,
            "expected": expected,
            "decision": data.get("decision"),
            "intersection": data.get("intersection"),
            "wall_s": wall,
            "tls_version": tsec.get("tls_version"),
            "cipher": tsec.get("cipher"),
            "upload_https": upload_https,
            "upload_ca": "trusted.pem" if upload_https else "",
            "upload_envelope": bool(alice.get("encrypted")) and bool(bob.get("encrypted")),
            "upload_alg": alice.get("upload_alg") or "",
            "mutual": bool(tsec.get("mutual")),
            "plaintext_loopback_only": bool(tsec.get("plaintext_loopback_only")),
            "staged_cleared": bool(cleanup.get("alice_staged_cleared") and cleanup.get("bob_staged_cleared")),
            "passed": passed,
            "problems": problems,
        }
        records.append(record)
        print(f"{transport:<5} k={threshold:<3} expect={expected:<6} actual={str(record['decision']):<6} "
              f"intersection={str(record['intersection']):<4} tls={record['tls_version'] or '—'} "
              f"mutual={record['mutual']} cleared={record['staged_cleared']} "
              f"{'PASS' if passed else 'FAIL: ' + '; '.join(problems)}")

    report = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "mode": "two-party-tls",
        "groups": len(records),
        "size": {"a": args.size, "b": args.size},
        "common": args.common,
        "passed": len(records) - failures,
        "failed": failures,
        "gate": "intersection >= k (TPSI threshold fallback); GS probabilistic test is exercised separately on /real",
        "records": records,
        "note": (
            "两方 BlazingFastPSI 端到端证据：Alice/Bob 通过 HTTPS 各自暂存，节点间 TLS 双向证书固定，"
            "PSI 明文口只监听回环；运行进入终态后两节点删除各自暂存。"
            "GS 概率门限在 /real 页面单独演示，本报告不冒充完整 2^20 pTPSI 论文成绩。"
        ),
    }
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
    print(f"report={args.out} passed={report['passed']}/{report['groups']}")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())

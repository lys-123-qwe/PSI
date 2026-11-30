#!/usr/bin/env python3
"""8 groups x 100 elements end-to-end test for the real distributed PSI demo.

The teacher's requirement is a repeatable weekly check: eight business groups,
100 elements per party, run through the real communication path.  This script
generates deterministic synthetic data, hashes it exactly like the browser
(SHA-256 truncated to 128 bit), stages each party's hashes on its own node in
direct mode, drives the control plane, and verifies the threshold decision.

Examples::

    python demo/scripts/batch_test.py --mode auto
    python demo/scripts/batch_test.py --mode direct --control http://127.0.0.1:8787
    python demo/scripts/batch_test.py --mode single --groups 8 --size 100
    python demo/scripts/batch_test.py --self-check
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from typing import Any
from urllib import error, request

SCENARIOS = ("ad", "ride", "gene")
DEFAULT_CONTROL = "http://127.0.0.1:8787"


def sha256_128(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:32]


def build_group(index: int, size: int, common: int) -> dict[str, Any]:
    """Build one group with an exact three-way intersection of ``common``."""
    if common > size:
        raise ValueError("common 不能大于 size")
    scenario = SCENARIOS[(index - 1) % len(SCENARIOS)]
    shared = [f"g{index}:shared:{item}" for item in range(common)]
    sets = {
        "a": shared + [f"g{index}:a:{item}" for item in range(size - common)],
        "b": shared + [f"g{index}:b:{item}" for item in range(size - common)],
        "c": shared + [f"g{index}:c:{item}" for item in range(size - common)],
    }
    return {"index": index, "scenario": scenario, "sets": sets, "common": common}


def build_groups(groups: int, size: int, accept_common: int, reject_common: int) -> list[dict[str, Any]]:
    if groups < 1:
        raise ValueError("groups 至少为 1")
    half = (groups + 1) // 2
    out = []
    for index in range(1, groups + 1):
        common = accept_common if index <= half else reject_common
        out.append(build_group(index, size, common))
    return out


def hash_group(group: dict[str, Any]) -> dict[str, str]:
    return {role: "\n".join(sha256_128(item) for item in values)
            for role, values in group["sets"].items()}


def group_threshold(group: dict[str, Any], accepted: bool) -> int:
    common = int(group["common"])
    limit = len(group["sets"]["a"])
    return max(1, common) if accepted else min(limit, common + 10)


def group_expectation(group: dict[str, Any], threshold: int) -> str:
    return "accept" if int(group["common"]) >= threshold else "reject"


def _redact(text: Any) -> str:
    value = str(text or "")
    value = re.sub(r"https?://[^\s,;]+", "<node>", value)
    value = re.sub(r"\b\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?\b", "<host>", value)
    return value


def sanitize_report(report: dict[str, Any]) -> dict[str, Any]:
    """Keep acceptance evidence, drop lab paths, control URLs and hostnames."""
    probe = report.get("probe") or {}
    records = []
    for item in report.get("records") or []:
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
            "total_s": item.get("total_s"),
            "comm_mb": item.get("comm_mb"),
            "staged_cleared": item.get("staged_cleared"),
            "passed": bool(item.get("passed")),
            "problems": [_redact(problem) for problem in (item.get("problems") or [])],
        })
    return {
        "generated_at": report.get("generated_at"),
        "mode": report.get("mode"),
        "groups": report.get("groups"),
        "size": report.get("size"),
        "passed": report.get("passed"),
        "failed": report.get("failed"),
        "probe": {
            "configured": bool(probe.get("configured")),
            "enabled": bool(probe.get("enabled")),
            "ok": bool(probe.get("ok")),
            "physical_nodes": probe.get("physical_nodes"),
            "topology_mode": probe.get("topology_mode"),
            "co_located": probe.get("co_located") or [],
            "error": _redact(probe.get("error")),
        },
        "records": records,
    }


def http_json(method: str, url: str, payload: dict[str, Any] | None = None,
              timeout: float = 1800.0, token: str = "") -> tuple[int, dict[str, Any]]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    req = request.Request(url, data=body, method=method)
    if body is not None:
        req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("X-PSI-Node-Token", token)
    try:
        with request.urlopen(req, timeout=timeout) as response:
            raw = response.read().decode("utf-8") or "{}"
            return response.status, json.loads(raw)
    except error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace") or "{}"
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            parsed = {"error": raw[:400]}
        return exc.code, parsed


def distributed_ready(control: str, token: str) -> dict[str, Any] | None:
    status, data = http_json("GET", f"{control}/api/distributed/status?refresh=1", token=token, timeout=15)
    if status == 200 and data.get("ready"):
        return data
    return None


def backend_ready(control: str) -> bool:
    try:
        status, data = http_json("GET", f"{control}/api/health", timeout=15)
    except Exception:
        return False
    return status == 200 and bool((data.get("backend") or {}).get("exists"))


def stage_direct(group: dict[str, Any], hashes: dict[str, str], status: dict[str, Any],
                 token: str) -> dict[str, Any]:
    role_map = {int(item["role"]): item for item in status.get("roles") or []}
    staged: dict[str, Any] = {}
    for role, key in ((0, "a"), (1, "b"), (2, "c")):
        node = role_map.get(role)
        if not node or not node.get("url"):
            raise RuntimeError(f"P{role} 没有配置节点")
        if not node.get("ready"):
            raise RuntimeError(f"P{role}@{node.get('node')} 未就绪：{node.get('error') or 'binary_exists=false'}")
        code, data = http_json("POST", f"{str(node['url']).rstrip('/')}/api/node/stage", {
            "role": role,
            "set": hashes[key],
            "ttl": 1800,
        }, timeout=120, token=token)
        if code != 200 or not data.get("staged_id"):
            raise RuntimeError(f"P{role} 暂存失败：HTTP {code} {data.get('error') or ''}")
        staged[str(role)] = {"id": data["staged_id"], "count": data.get("count")}
    return staged


def run_one(control: str, mode: str, group: dict[str, Any], threshold: int,
            timeout: float, token: str) -> dict[str, Any]:
    hashes = hash_group(group)
    payload: dict[str, Any] = {
        "scenario": group["scenario"],
        "threshold": threshold,
        "capacity_n_log": 8,
    }
    started = time.time()
    if mode == "direct":
        status = distributed_ready(control, token)
        if not status:
            raise RuntimeError("分布式节点未全部就绪；请检查 /api/distributed/status")
        payload.update({
            "mode": "distributed",
            "transport": "direct",
            "staged": stage_direct(group, hashes, status, token),
        })
        code, result = http_json("POST", f"{control}/api/distributed/run", payload, timeout=timeout, token=token)
    elif mode == "relay":
        payload.update({
            "mode": "distributed",
            "transport": "relay",
            "data_mode": "files",
            "set_a": hashes["a"],
            "set_b": hashes["b"],
            "set_c": hashes["c"],
        })
        code, result = http_json("POST", f"{control}/api/distributed/run", payload, timeout=timeout, token=token)
    elif mode == "single":
        payload.update({
            "mode": "file",
            "data_mode": "files",
            "set_a": hashes["a"],
            "set_b": hashes["b"],
            "set_c": hashes["c"],
        })
        code, result = http_json("POST", f"{control}/api/run", payload, timeout=timeout)
    else:
        raise ValueError(f"未知 mode：{mode}")
    if code != 200:
        raise RuntimeError(result.get("error") or f"HTTP {code}")
    result["_client_wall_s"] = round(time.time() - started, 2)
    return result


def check(group: dict[str, Any], result: dict[str, Any], threshold: int, expected: str) -> list[str]:
    problems = []
    actual = result.get("decision")
    if actual != expected:
        problems.append(f"期望 {expected}，实际 {actual}")
    if expected == "accept":
        size = result.get("intersection_size")
        if size != group["common"]:
            problems.append(f"交集期望 {group['common']}，实际 {size}")
    else:
        if result.get("intersection_hashes"):
            problems.append("拒绝时仍返回了交集元素")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description="8 组 x 100 条真实 PSI 回归测试")
    parser.add_argument("--control", default=os.environ.get("PSI_CONTROL", DEFAULT_CONTROL))
    parser.add_argument("--mode", choices=("auto", "direct", "relay", "single"), default="auto")
    parser.add_argument("--groups", type=int, default=8)
    parser.add_argument("--size", type=int, default=100)
    parser.add_argument("--accept-common", type=int, default=60)
    parser.add_argument("--reject-common", type=int, default=40)
    parser.add_argument("--token", default=os.environ.get("PSI_NODE_TOKEN", ""))
    parser.add_argument("--timeout", type=float, default=1800.0)
    parser.add_argument("--out", default=os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                                      "data", "batch-report.json"))
    parser.add_argument("--raw-report", action="store_true",
                        help="保留 control URL、节点地址和路径；默认只写脱敏证据")
    parser.add_argument("--self-check", action="store_true", help="只校验生成的 8 组数据，不访问后端")
    args = parser.parse_args()

    try:
        groups = build_groups(args.groups, args.size, args.accept_common, args.reject_common)
    except ValueError as exc:
        print(f"参数错误：{exc}", file=sys.stderr)
        return 2

    if args.self_check:
        failures = 0
        for group in groups:
            common_actual = len(set(group["sets"]["a"]) & set(group["sets"]["b"]) & set(group["sets"]["c"]))
            accepted = group["index"] <= (args.groups + 1) // 2
            threshold = group_threshold(group, accepted)
            expected = group_expectation(group, threshold)
            hashes = hash_group(group)
            ok = common_actual == group["common"] and all(
                len(value.splitlines()) == args.size and all(len(line) == 32 for line in value.splitlines())
                for value in hashes.values()
            )
            failures += 0 if ok else 1
            print(f"group {group['index']} {group['scenario']}: common={common_actual} "
                  f"k={threshold} expect={expected} hashes=128bit {'OK' if ok else 'FAIL'}")
        print(f"self-check: {len(groups) - failures}/{len(groups)} passed")
        return 0 if failures == 0 else 1

    control = args.control.rstrip("/")
    mode = args.mode
    if mode == "auto":
        mode = "direct" if distributed_ready(control, args.token) else ("single" if backend_ready(control) else "")
    if not mode:
        print("没有可用的真实后端：分布式节点未就绪，/api/health 也没有真实后端。", file=sys.stderr)
        return 2

    print(f"control={control} mode={mode} groups={len(groups)} size={args.size}")
    probe: dict[str, Any] | None = None
    if mode in ("direct", "relay"):
        try:
            code, probe = http_json("GET", f"{control}/api/distributed/probe", timeout=30, token=args.token)
            if code != 200:
                probe = {"ok": False, "error": f"HTTP {code}"}
        except Exception as exc:  # noqa: BLE001 - probe is evidence, not a gate
            probe = {"ok": False, "error": str(exc)}
        print(f"node-probe: {'OK' if probe.get('ok') else 'FAIL ' + str(probe.get('error') or '')}")
    records = []
    failures = 0
    for group in groups:
        accepted = group["index"] <= (args.groups + 1) // 2
        threshold = group_threshold(group, accepted)
        expected = group_expectation(group, threshold)
        try:
            result = run_one(control, mode, group, threshold, args.timeout, args.token)
            problems = check(group, result, threshold, expected)
        except Exception as exc:  # noqa: BLE001 - report as one failed group
            result = {}
            problems = [str(exc)]
        passed = not problems
        failures += 0 if passed else 1
        metrics = result.get("metrics") or {}
        topology = result.get("topology") or []
        staged_cleared = (
            all(bool(node.get("staged_cleared")) for node in topology if isinstance(node, dict))
            if topology else None
        )
        record = {
            "group": group["index"],
            "scenario": group["scenario"],
            "sizes": {"a": args.size, "b": args.size, "c": args.size},
            "common": group["common"],
            "threshold": threshold,
            "expected": expected,
            "decision": result.get("decision"),
            "intersection_size": result.get("intersection_size"),
            "wall_s": result.get("wall_s"),
            "client_wall_s": result.get("_client_wall_s"),
            "total_s": metrics.get("total_s"),
            "comm_mb": metrics.get("comm_mb"),
            "staged_cleared": staged_cleared,
            "run_id": result.get("run_id"),
            "passed": passed,
            "problems": problems,
        }
        records.append(record)
        print(f"group {record['group']} {record['scenario']:<5} common={record['common']:>3} "
              f"k={threshold:>3} expect={expected:<6} actual={str(record['decision']):<6} "
              f"size={str(record['intersection_size']):>4} wall={record['wall_s'] or 0:>6}s "
              f"{'PASS' if passed else 'FAIL: ' + '; '.join(problems)}")

    report = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "control": control,
        "mode": mode,
        "probe": probe,
        "groups": len(groups),
        "size": args.size,
        "passed": len(groups) - failures,
        "failed": failures,
        "records": records,
    }
    if not args.raw_report:
        report = sanitize_report(report)
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
    print(f"report={args.out} passed={report['passed']}/{report['groups']}")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())

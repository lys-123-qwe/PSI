"""Two-party BlazingFastPSI path for the paper performance page.

This module is deliberately separate from the Qin-3 backend.  BlazingFastPSI is
a two-party exact PSI implementation used here as a performance reference; it
does not implement the three-party probabilistic threshold protocol and it
does not return intersection elements.  The wrapper only reports a stage as
measured when a real binary produced a valid JSON result.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DEFAULT_RUNNER = os.path.join(ROOT, "thirdparty", "blazingfast-psi", "run_psi.py")
DEFAULT_ALICE = os.path.expanduser("~/psi-demo/paper-psi/blazingfast/src/alice")
UPSTREAM_COMMIT = "e5eef38457c8df06cadb1988123a2b5976fd5af6"
MAX_N = 1 << 20


def runner_path() -> str:
    return os.path.expanduser(os.environ.get("PAPER_PSI_RUNNER", DEFAULT_RUNNER))


def alice_path() -> str:
    value = (
        os.environ.get("PAPER_PSI_ALICE_BIN", "")
        or os.environ.get("PAPER_PSI_BIN", "")
        or DEFAULT_ALICE
    )
    return os.path.expanduser(value)


def _runner_is_custom() -> bool:
    return bool(os.environ.get("PAPER_PSI_RUNNER"))


def available() -> bool:
    runner = runner_path()
    if not os.path.isfile(runner):
        return False
    if _runner_is_custom():
        return True
    return os.path.isfile(alice_path())


def info() -> dict[str, Any]:
    runner = runner_path()
    alice = alice_path()
    ready = available()
    return {
        "available": ready,
        "runner": runner,
        "alice": alice,
        "commit": UPSTREAM_COMMIT,
        "protocol": "BlazingFastPSI online phase (two-party exact PSI)",
        "security": "semi-honest; TTP correlated randomness generated locally",
        "result_scope": "intersection cardinality only",
        "hint": (
            ""
            if ready else
            "在 Linux 上运行 demo/scripts/build_blazingfast_psi.sh；"
            "或设置 PAPER_PSI_RUNNER / PAPER_PSI_ALICE_BIN。"
        ),
    }


def _default_threads() -> int:
    raw = os.environ.get("PAPER_PSI_THREADS")
    if raw:
        try:
            value = int(raw)
        except ValueError:
            value = 0
        if value > 0:
            return min(value, 256)
    return max(1, min(os.cpu_count() or 1, 32))


def default_n() -> int:
    raw = os.environ.get("PAPER_PSI_N")
    if raw:
        try:
            value = int(raw)
        except ValueError:
            value = 0
        if 2 <= value <= MAX_N:
            return value
    return MAX_N


def default_timeout() -> float:
    raw = os.environ.get("PAPER_PSI_TIMEOUT")
    if raw:
        try:
            value = float(raw)
        except ValueError:
            value = 0.0
        if value > 0:
            return value
    return 600.0


def _write_synthetic_inputs(directory: str, n: int) -> tuple[str, str, int]:
    path_a = os.path.join(directory, "a.txt")
    path_b = os.path.join(directory, "b.txt")
    half = n // 2
    with open(path_a, "w", encoding="utf-8", newline="\n") as handle:
        for value in range(n):
            handle.write("%d\n" % value)
    with open(path_b, "w", encoding="utf-8", newline="\n") as handle:
        for value in range(half, n + half):
            handle.write("%d\n" % value)
    return path_a, path_b, half


def _parse_runner_output(output: str) -> dict[str, Any] | None:
    for line in reversed((output or "").splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            payload = json.loads(line)
        except ValueError:
            continue
        if isinstance(payload, dict):
            return payload
    return None


def run(n: int | None = None, input_a: str = "", input_b: str = "",
        threads: int | None = None, timeout: float | None = None) -> dict[str, Any]:
    """Run one real two-party PSI measurement.

    ``available`` means the runner and binary are present.  ``ok`` means the
    run actually succeeded and produced a valid result.  A failed run never
    falls back to a synthetic timing.
    """
    if timeout is None:
        timeout = default_timeout()
    if not available():
        payload = info()
        payload.update(ok=False, error="两方 PSI 运行器未就绪")
        return payload

    if n is None:
        n = default_n()
    try:
        n = int(n)
    except (TypeError, ValueError):
        n = default_n()
    if n < 2 or n > MAX_N:
        return {
            "available": True,
            "ok": False,
            "error": "n must be between 2 and %d" % MAX_N,
            "protocol": "BlazingFastPSI online phase (two-party exact PSI)",
        }

    chosen_threads = _default_threads() if threads is None else max(1, min(int(threads), 256))
    expected: int | None = None
    generated = False
    temp_dir = tempfile.mkdtemp(prefix="paper-psi-")
    try:
        if not input_a or not input_b:
            input_a, input_b, expected = _write_synthetic_inputs(temp_dir, n)
            generated = True

        runner = runner_path()
        command_tail = [
            "--alice", alice_path(),
            "--input-a", input_a,
            "--input-b", input_b,
            "--threads", str(chosen_threads),
            "--timeout", str(timeout),
        ]
        if runner.lower().endswith(".py"):
            command = [sys.executable, runner] + command_tail
        else:
            command = [runner] + command_tail

        try:
            completed = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=timeout + 30.0,
            )
        except subprocess.TimeoutExpired as exc:
            return {
                "available": True,
                "ok": False,
                "error": "两方 PSI 运行超时（%.0fs）" % timeout,
                "timeout_s": timeout,
                "stdout_tail": (exc.stdout or "")[-1200:] if isinstance(exc.stdout, str) else "",
            }

        parsed = _parse_runner_output((completed.stdout or "") + "\n" + (completed.stderr or ""))
        if parsed is None:
            return {
                "available": True,
                "ok": False,
                "error": "运行器没有返回 JSON（退出码 %s）" % completed.returncode,
                "stdout_tail": (completed.stdout or "")[-1200:],
                "stderr_tail": (completed.stderr or "")[-1200:],
            }

        parsed["available"] = True
        parsed.setdefault("ok", completed.returncode == 0)
        if not parsed.get("ok"):
            parsed["error"] = parsed.get("error") or "两方 PSI 运行失败"
            return parsed

        try:
            intersection = int(parsed.get("intersection", -1))
        except (TypeError, ValueError):
            parsed["ok"] = False
            parsed["error"] = "运行器返回的 intersection 不是整数"
            return parsed
        if intersection < 0:
            parsed["ok"] = False
            parsed["error"] = "运行器未返回交集基数"
            return parsed

        parsed.update({
            "n": int(parsed.get("n", n)),
            "threads": chosen_threads,
            "expected_intersection": expected,
            "matches_expected": (intersection == expected) if expected is not None else None,
            "generated_inputs": generated,
            "commit": UPSTREAM_COMMIT,
            "note": (
                "两方精确 PSI（BlazingFastPSI 在线阶段）本地单机基准；"
                "只返回交集基数，不返回元素；不是 Qin-3 三方门限协议。"
            ),
        })
        if expected is not None and intersection != expected:
            parsed["ok"] = False
            parsed["error"] = "交集基数与构造输入不一致：%d != %d" % (intersection, expected)
        return parsed
    finally:
        if not os.environ.get("PAPER_PSI_KEEP_INPUTS"):
            import shutil
            shutil.rmtree(temp_dir, ignore_errors=True)

"""Two-party F-count stage backed by MP-SPDZ.

The official CCS'23 repository ships ``F-count-SPDZ.mpc`` as a hard-coded
prototype.  This module wraps its variable-length bucket/index structure plus
an adapter for the missing ``P2_count`` / per-round lengths, so the demo can
execute a real MPC count over GS-style buckets.  It is kept separate from the
Qin-3 backend and from the GS timing: a successful small circuit run is not the
paper's optimised 2^20 F-count.

Two execution modes are supported:

* ``PAPER_FCOUNT_RUNNER`` points at an external runner (for example the
  optimised pipeline on a lab server).  The runner must print one JSON object
  with ``ok``, ``count``, ``target``, ``compare``, ``rounds`` and
  ``elapsed_s``.
* otherwise the bundled ``fcount/run_fcount.py`` compiles and runs the official
  ``F-count-SPDZ.mpc`` structure with MP-SPDZ ``emulate.x`` or
  ``semi2k-party.x``.

No timing is invented.  A missing runtime stays ``unavailable``, a failed run
stays ``failed``, and the paper value ``1.62s`` is only a reference.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DEFAULT_RUNNER = os.path.join(ROOT, "thirdparty", "ptpsi-ccs23", "fcount", "run_fcount.py")
DEFAULT_MPC = os.path.join(ROOT, "thirdparty", "ptpsi-ccs23", "F-count-SPDZ.mpc")
DEFAULT_MP_SPDZ = os.path.expanduser("~/TPSST/MP-SPDZ")
DEFAULT_SAMPLES = os.path.join(ROOT, "thirdparty", "ptpsi-ccs23", "fcount", "samples")


def runner_path() -> str:
    return os.path.expanduser(os.environ.get("PAPER_FCOUNT_RUNNER", DEFAULT_RUNNER))


def mpc_path() -> str:
    return os.path.expanduser(os.environ.get("PAPER_FCOUNT_MPC", DEFAULT_MPC))


def mp_spdz_dir() -> str:
    return os.path.expanduser(os.environ.get("PAPER_MP_SPDZ_DIR", DEFAULT_MP_SPDZ))


def _runner_is_custom() -> bool:
    return bool(os.environ.get("PAPER_FCOUNT_RUNNER"))


def _protocol() -> str:
    configured = os.environ.get("PAPER_FCOUNT_PROTOCOL", "").strip().lower()
    if configured in {"emulate", "semi2k"}:
        return configured
    # Prefer a real two-party run when the server has it, but never pretend
    # that emulate.x is a network protocol.
    return "semi2k" if os.path.isfile(os.path.join(mp_spdz_dir(), "semi2k-party.x")) else "emulate"


def _timeout_s() -> float:
    raw = os.environ.get("PAPER_FCOUNT_TIMEOUT")
    if raw:
        try:
            value = float(raw)
        except ValueError:
            value = 0.0
        if value > 0:
            return value
    return 900.0 if _protocol() == "semi2k" else 300.0


def _env_int(name: str, minimum: int | None = None, maximum: int | None = None) -> int | None:
    raw = os.environ.get(name)
    if raw:
        try:
            value = int(raw)
        except ValueError:
            return None
        if minimum is not None:
            value = max(minimum, value)
        if maximum is not None:
            value = min(maximum, value)
        return value
    return None


def _sample_paths() -> list[str]:
    raw = os.environ.get("PAPER_FCOUNT_SAMPLES", "").strip()
    if raw:
        return [os.path.expanduser(item) for item in raw.split(os.pathsep) if item.strip()]
    return [
        os.path.join(DEFAULT_SAMPLES, "a.txt"),
        os.path.join(DEFAULT_SAMPLES, "b.txt"),
    ]


def available() -> bool:
    runner = runner_path()
    if not os.path.isfile(runner):
        return False
    if _runner_is_custom():
        return True
    if not os.path.isfile(mpc_path()):
        return False
    return _runtime_ready(mp_spdz_dir())


def _runtime_ready(mp_spdz: str) -> bool:
    if not os.path.isfile(os.path.join(mp_spdz, "compile.py")):
        return False
    binary = "semi2k-party.x" if _protocol() == "semi2k" else "emulate.x"
    return os.path.isfile(os.path.join(mp_spdz, binary))


def info() -> dict[str, Any]:
    runner = runner_path()
    mpc = mpc_path()
    mp_spdz = mp_spdz_dir()
    custom = _runner_is_custom()
    runtime_ready = _runtime_ready(mp_spdz)
    ready = available()
    if custom:
        mode = "external"
        scope = "外部 F-count 管线；由 PAPER_FCOUNT_RUNNER 返回真实 count/target/compare"
    else:
        mode = _protocol()
        scope = (
            "MP-SPDZ emulate 单进程验证官方 F-count-SPDZ 变长桶/index 结构；不含网络；只公开门限比较位"
            if mode == "emulate" else
            "MP-SPDZ semi2k 两方在线执行官方 F-count-SPDZ 变长桶/index 结构；只公开门限比较位"
        )
    hint = ""
    if not ready:
        if not os.path.isfile(runner):
            hint = "未找到 F-count 运行器；请确认 demo/thirdparty/ptpsi-ccs23/fcount/run_fcount.py。"
        elif not custom and not os.path.isfile(mpc):
            hint = "未找到官方电路 F-count-SPDZ.mpc。"
        else:
            hint = (
                "MP-SPDZ 未就绪：设置 PAPER_MP_SPDZ_DIR，并在该目录构建 "
                "compile.py 和 %s。" % ("semi2k-party.x" if _protocol() == "semi2k" else "emulate.x")
            )
    return {
        "available": ready,
        "runner": runner,
        "mpc": mpc,
        "mp_spdz": mp_spdz,
        "runtime_ready": runtime_ready,
        "mode": mode,
        "scope": scope,
        "protocol": "MP-SPDZ F-count (two-party)",
        "paper_s": 1.62,
        "hint": hint,
        "commit": "official F-count-SPDZ.mpc structure + runtime bucket-length adapter",
    }


def _coerce_int(payload: dict[str, Any], key: str) -> int:
    value = payload.get(key)
    if isinstance(value, bool):
        raise ValueError(f"{key} 不能是布尔值")
    return int(value)


def run(n: int | None = None, rounds: int | None = None, target: int | None = None,
        max_set: int | None = None, samples: list[str] | None = None) -> dict[str, Any]:
    """Run the F-count stage and return only values produced by the runner."""
    if not available():
        return {
            "ok": False,
            "available": False,
            "error": info().get("hint") or "F-count 运行器未就绪",
        }

    n_value = max(2, int(n or 64))
    rounds_value = max(1, int(rounds)) if rounds is not None else _env_int("PAPER_FCOUNT_ROUNDS", 1)
    target_value = max(0, int(target)) if target is not None else _env_int("PAPER_FCOUNT_TARGET", 0)
    max_set_value = max(1, int(max_set)) if max_set is not None else _env_int(
        "PAPER_FCOUNT_MAX_SET", 1, 64
    )
    paths = samples or _sample_paths()

    cmd = [
        sys.executable,
        runner_path(),
        "--mp-spdz", mp_spdz_dir(),
        "--mpc", mpc_path(),
        "--n", str(n_value),
        "--protocol", _protocol(),
    ]
    if rounds_value is not None:
        cmd.extend(["--rounds", str(rounds_value)])
    if target_value is not None:
        cmd.extend(["--target", str(target_value)])
    if max_set_value is not None:
        cmd.extend(["--max-set", str(max_set_value)])
    if not _runner_is_custom():
        cmd.extend(["--circuit", "official"])
        cmd.extend(["--timeout", str(max(10.0, _timeout_s() - 5.0))])
    if len(paths) >= 2:
        cmd.extend(["--input-a", paths[0], "--input-b", paths[1]])

    try:
        env = os.environ.copy()
        env.setdefault("PYTHONIOENCODING", "utf-8")
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=_timeout_s(),
            env=env,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"ok": False, "available": True, "error": str(exc), "runner": runner_path()}

    output = (proc.stdout or "") + "\n" + (proc.stderr or "")
    payload: dict[str, Any] | None = None
    for line in reversed([item.strip() for item in output.splitlines() if item.strip()]):
        if not line.startswith("{"):
            continue
        try:
            candidate = json.loads(line)
        except ValueError:
            continue
        if isinstance(candidate, dict):
            payload = candidate
            break
    if payload is None:
        return {
            "ok": False,
            "available": True,
            "error": f"F-count 运行器退出码 {proc.returncode}，没有返回 JSON",
            "output_tail": output[-1200:],
            "runner": runner_path(),
        }
    if not payload.get("ok"):
        payload.setdefault("available", True)
        payload.setdefault("error", "F-count 运行器报告失败")
        payload["output_tail"] = output[-1200:]
        return payload

    try:
        # The bundled circuit opens only the threshold bit, matching the
        # official F-count-SPDZ.mpc; an external/legacy runner may still
        # return a count, so keep it optional instead of rejecting null.
        raw_count = payload.get("count")
        count = None if raw_count is None else _coerce_int(payload, "count")
        target_out = _coerce_int(payload, "target")
        rounds_out = _coerce_int(payload, "rounds")
        elapsed = float(payload.get("elapsed_s"))
    except (TypeError, ValueError) as exc:
        return {
            "ok": False,
            "available": True,
            "error": f"F-count 返回字段无效：{exc}",
            "output_tail": output[-1200:],
            "runner": runner_path(),
        }
    if (count is not None and (count < 0 or count > rounds_out)) or target_out < 0 or rounds_out < 1 or elapsed < 0:
        return {
            "ok": False,
            "available": True,
            "error": "F-count 返回了越界数值",
            "output_tail": output[-1200:],
            "runner": runner_path(),
        }

    raw_compare = payload.get("compare")
    if isinstance(raw_compare, str):
        compare = raw_compare.strip().lower() in {"1", "true", "yes"}
    else:
        compare = bool(raw_compare)
    payload.update({
        "ok": True,
        "available": True,
        "count": count,
        "count_revealed": payload.get("count_revealed", count is not None),
        "target": target_out,
        "rounds": rounds_out,
        "elapsed_s": elapsed,
        "compare": compare,
        "runner": runner_path(),
        "mpc": mpc_path(),
        "mp_spdz": mp_spdz_dir(),
        "protocol": payload.get("protocol") or "MP-SPDZ F-count (two-party)",
        "paper_s": 1.62,
    })
    return payload

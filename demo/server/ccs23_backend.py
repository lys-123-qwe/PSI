"""CCS'23 pTPSI reproduction backend: official GS + MP-SPDZ F-count.

The official 2023 repository does not contain the final PSI stage.  This module
therefore stops at the two stages that can be executed from the official
sources and labels the final PSI stage as unavailable.  It never turns an exact
intersection count into a probability.
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from typing import Any

IS_WINDOWS = os.name == "nt"
DEFAULT_DISTRO = os.environ.get("CCS23_WSL_DISTRO", "Ubuntu-22.04")
ROOT = "/home/heyv/psi_repro/ccs23"
SCRIPT = f"{ROOT}/run_threshold_pipeline.sh"
GS_BIN = f"{ROOT}/bin/gs_hashtable_param"
MPC_BIN = f"{ROOT}/mpc/MP-SPDZ/semi2k-party.x"
HISTORY = f"{ROOT}/results/probability/summary.tsv"
DEMO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CURVE_DIR = os.path.join(DEMO_ROOT, "data", "ccs23_curves")
HASH_RE = re.compile(r"^[0-9a-f]{32}$")
MAX_ITEMS = 4096
MAX_ROUNDS = 64
MAX_TRIALS = 10
MAX_SCAN_TRIALS = 1000
MAX_CURVE_EXPERIMENTS = 50
MAX_CURVE_RUNS = 400
_LOCK = threading.Lock()
_HISTORY_LOCK = threading.Lock()
_HISTORY_CACHE: dict[str, Any] = {"at": 0.0, "payload": None}


def _wsl_exe() -> str:
    return os.environ.get("CCS23_WSL", "").strip() or "wsl.exe"


def _distro() -> str:
    return os.environ.get("CCS23_WSL_DISTRO", "").strip() or DEFAULT_DISTRO


def _flags() -> dict[str, Any]:
    return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if IS_WINDOWS else {}


def _wsl(args: list[str], timeout: float = 30.0) -> subprocess.CompletedProcess[str]:
    cmd = [_wsl_exe(), "-d", _distro(), "--exec"] + args if IS_WINDOWS else args
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout, **_flags())


def _wsl_path(path: str) -> str:
    if not IS_WINDOWS:
        return path
    if path.startswith("/"):
        return path
    drive, rest = os.path.splitdrive(os.path.abspath(path))
    return "/mnt/" + drive[0].lower() + rest.replace("\\", "/") if drive else path.replace("\\", "/")


def status() -> dict[str, Any]:
    payload = {
        "available": False,
        "protocol": "CCS'23 pTPSI prototype: GS + MP-SPDZ semi2k F-count",
        "gs_binary": GS_BIN,
        "mpc_binary": MPC_BIN,
        "pipeline": SCRIPT,
        "final_psi": False,
        "note": "官方仓库没有最终 PSI 阶段；本页只展示 GS 与 F-count 的真实结果，不伪造最终交集。",
        "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    try:
        checks = _wsl(["bash", "-lc", f"test -x '{GS_BIN}' && test -x '{MPC_BIN}' && test -f '{SCRIPT}'"], 15)
        payload["available"] = checks.returncode == 0
        if not payload["available"]:
            payload["error"] = "CCS23 GS/MP-SPDZ 管线不完整；请检查私有复现目录。"
    except (OSError, subprocess.SubprocessError) as exc:
        payload["error"] = str(exc)
    return payload


def validate(payload: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("请求体必须是 JSON 对象")
    raw_sets = payload.get("sets")
    if not isinstance(raw_sets, list) or len(raw_sets) != 2:
        raise ValueError("CCS'23 pTPSI 原型需要 A/B 两方数据")
    sets: list[list[str]] = []
    for idx, raw in enumerate(raw_sets, start=1):
        values = raw.splitlines() if isinstance(raw, str) else raw
        if not isinstance(values, list):
            raise ValueError(f"第 {idx} 方数据格式错误")
        items: list[str] = []
        seen: set[str] = set()
        for value in values:
            text = str(value).strip().lower()
            if not text:
                continue
            if not HASH_RE.fullmatch(text):
                raise ValueError(f"第 {idx} 方包含非 32 位十六进制哈希")
            if text not in seen:
                seen.add(text)
                items.append(text)
            if len(items) > MAX_ITEMS:
                raise ValueError(f"单方最多 {MAX_ITEMS} 条")
        if not items:
            raise ValueError(f"第 {idx} 方没有有效元素")
        sets.append(items)
    max_size = max(len(items) for items in sets)
    n = 64
    while n < max_size:
        n *= 2
    n = int(payload.get("n", n) or n)
    if n < max_size or n > MAX_ITEMS or (n & (n - 1)) != 0:
        raise ValueError(f"容量 N 必须是 >= 最大集合的 2 的幂，且 <= {MAX_ITEMS}")
    rounds = int(payload.get("rounds", 16))
    if rounds < 1 or rounds > MAX_ROUNDS:
        raise ValueError(f"GS 轮数必须在 1..{MAX_ROUNDS}")
    k = int(payload.get("k", max(1, int(math.ceil(math.log2(n))))))
    if k < 1 or k > 32:
        raise ValueError("k 必须在 1..32")
    m = int(payload.get("m", 16))
    if m not in (16, 32, 64):
        raise ValueError("m 只能是 16/32/64")
    target = int(payload.get("target", max(1, rounds // 3)))
    if target < 0 or target > rounds:
        raise ValueError("target 必须在 0..rounds")
    seed = int(payload.get("seed", 1))
    if seed < 1 or seed > 2**31 - 1:
        raise ValueError("seed 超出范围")
    return {"sets": sets, "n": n, "rounds": rounds, "k": k, "m": m,
            "target": target, "seed": seed,
            "intersection_size": len(set(sets[0]) & set(sets[1]))}


def _run_once(cfg: dict[str, Any], seed: int | None = None, token: str | None = None) -> dict[str, Any]:
    token = token or uuid.uuid4().hex[:12]
    workdir = tempfile.mkdtemp(prefix=f"ccs23-{token}-")
    try:
        paths = []
        for idx, items in enumerate(cfg["sets"]):
            path = os.path.join(workdir, f"p{idx + 1}.csv")
            with open(path, "w", encoding="utf-8", newline="\n") as handle:
                handle.write("\n".join(items) + "\n")
            paths.append(_wsl_path(path))
        args = [paths[0], paths[1], str(cfg["n"]), str(cfg["rounds"]), str(cfg["k"]),
                str(cfg["m"]), str(cfg["target"]), str(seed or cfg["seed"]), token]
        proc = _wsl(["bash", SCRIPT] + args, timeout=300)
        text = (proc.stdout or "") + "\n" + (proc.stderr or "")
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        data = None
        for line in reversed(lines):
            if line.startswith("{"):
                try:
                    data = json.loads(line)
                    break
                except ValueError:
                    continue
        if data is None:
            raise RuntimeError(f"CCS23 pipeline 没有返回 JSON：{text[-800:]}")
        if not data.get("ok"):
            raise RuntimeError(data.get("error") or "CCS23 pipeline 失败")
        data["run_id"] = token
        data["seed"] = seed or cfg["seed"]
        data["n"] = cfg["n"]
        data["rounds"] = cfg["rounds"]
        data["target"] = cfg["target"]
        data["intersection_size"] = cfg.get("intersection_size")
        data["final_psi"] = False
        data["source"] = "官方 CCS'23 gs_hashtable.cpp + MP-SPDZ semi2k F-count"
        data["note"] = "F-count 的 compare/count 是真实两方 MPC 输出；官方源码没有最终 PSI 阶段，页面不会伪造交集。"
        return data
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


def run(payload: dict[str, Any]) -> dict[str, Any]:
    cfg = validate(payload)
    if not _LOCK.acquire(blocking=False):
        raise RuntimeError("已有一个 CCS'23 任务在运行；请稍后重试")
    try:
        return _run_once(cfg)
    finally:
        _LOCK.release()


def experiment(payload: dict[str, Any]) -> dict[str, Any]:
    cfg = validate(payload)
    trials = int(payload.get("trials", 5))
    if trials < 1 or trials > MAX_TRIALS:
        raise ValueError(f"trials 必须在 1..{MAX_TRIALS}")
    if not _LOCK.acquire(blocking=False):
        raise RuntimeError("已有一个 CCS'23 任务在运行；请稍后重试")
    try:
        rows = []
        for seed in range(1, trials + 1):
            rows.append(_run_once(cfg, seed=seed, token=f"exp{seed}_{uuid.uuid4().hex[:8]}"))
        accepted = sum(1 for row in rows if str(row.get("mpc_compare")) == "1")
        return {
            "trials": trials,
            "accepted": accepted,
            "accept_rate": accepted / trials,
            "target": cfg["target"],
            "n": cfg["n"],
            "rounds": cfg["rounds"],
            "intersection_size": cfg.get("intersection_size"),
            "rows": rows,
            "note": "接受率是本参数下的真实多轮 GS+F-count 统计，不是论文理论概率公式。",
        }
    finally:
        _LOCK.release()


def scan(payload: dict[str, Any]) -> dict[str, Any]:
    """Run a real threshold scan on the current A/B data.

    Every point is an independent set of GS+F-count runs. This estimates the
    acceptance rate of the current GS implementation, not a closed-form paper
    privacy probability.
    """
    cfg = validate(payload)
    try:
        start = int(payload.get("target_start", 1))
        end = int(payload.get("target_end", 10))
        trials = int(payload.get("trials", 1000))
    except (TypeError, ValueError):
        raise ValueError("target_start/target_end/trials 必须是整数") from None
    if start < 0 or end < start or end > 64:
        raise ValueError("门限范围必须满足 0 <= start <= end <= 64")
    if trials < 1 or trials > MAX_SCAN_TRIALS:
        raise ValueError(f"每个门限的 trials 必须在 1..{MAX_SCAN_TRIALS}")
    if not _LOCK.acquire(blocking=False):
        raise RuntimeError("已有一个 CCS'23 任务在运行；请稍后重试")
    scan_id = uuid.uuid4().hex[:10]
    try:
        points = []
        total_runs = 0
        for target in range(start, end + 1):
            cfg_t = dict(cfg)
            cfg_t["target"] = target
            accepted = 0
            rows = [] if trials <= 50 else None
            logs = []
            for trial in range(1, trials + 1):
                # Different target and trial both get distinct GS randomness.
                seed = target * 100000 + trial
                row = _run_once(cfg_t, seed=seed, token=f"scan{target}_{trial}_{uuid.uuid4().hex[:6]}")
                total_runs += 1
                if str(row.get("mpc_compare")) == "1":
                    accepted += 1
                if rows is not None:
                    rows.append({
                        "seed": seed,
                        "gs_count": row.get("gs_count"),
                        "gs_target": row.get("gs_target"),
                        "mpc_compare": row.get("mpc_compare"),
                        "mpc_count": row.get("mpc_count"),
                        "agreement": row.get("agreement"),
                    })
                if trial == 1 or trial == trials:
                    logs.append({
                        "trial": trial,
                        "gs_log": row.get("gs_log"),
                        "mpc_log": row.get("mpc_log"),
                    })
            points.append({
                "target": target,
                "trials": trials,
                "accepted": accepted,
                "rejected": trials - accepted,
                "accept_rate": accepted / trials,
                "intersection_size": cfg.get("intersection_size"),
                "rows": rows,
                "logs": logs,
            })
        return {
            "scan_id": scan_id,
            "n": cfg["n"],
            "rounds": cfg["rounds"],
            "k": cfg["k"],
            "m": cfg["m"],
            "target_start": start,
            "target_end": end,
            "trials_per_target": trials,
            "total_runs": total_runs,
            "intersection_size": cfg.get("intersection_size"),
            "points": points,
            "note": (
                "每个点都对当前 A/B 数据重新执行真实 GS+F-count；"
                "这是当前 GS 实现的经验接受率，不是论文 F_{k,tau,l}-GS(z) 的已证明公式，"
                "也不是完整 pTPSI 成功率或隐私泄漏概率。"
            ),
        }
    finally:
        _LOCK.release()


def _curve_token(value: int) -> str:
    # The demo validates 32-hex hashes, while gs_hashtable_param reads the
    # first 16 hex characters and masks them to m bits.  Put the value in the
    # leading 64-bit word and pad the rest so both paths agree.
    return f"{value:016x}" + "0" * 16


def _curve_sets(n: int, z: int, m: int) -> tuple[list[str], list[str]]:
    """Build two size-n sets over m-bit values with exactly z shared values.

    The construction is deterministic for a given (n, z, m), matching the
    official FalsePositiveTest.cpp pattern: fix the two sets, then resample the
    GS randomness for every trial.
    """
    import random

    rng = random.Random((0x5EED << 24) ^ (n << 12) ^ z ^ (m << 4))
    limit = 1 << m
    needed = 2 * n - z
    seen: set[int] = set()
    values: list[int] = []
    while len(values) < needed:
        value = rng.randrange(limit)
        if value not in seen:
            seen.add(value)
            values.append(value)
    shared = values[:z]
    a_only = values[z:n]
    b_only = values[n:needed]
    a = shared + a_only
    b = shared + b_only
    rng.shuffle(a)
    rng.shuffle(b)
    return [_curve_token(v) for v in a], [_curve_token(v) for v in b]


def _run_gs_batch(p1: str, p2: str, n: int, parallel: int, internal_k: int,
                  m: int, tau: int, samples: int, seed_base: int) -> list[int]:
    """Run several GS-only executions in one WSL call.

    Each iteration starts a fresh GS process with a different seed; no F-count
    process is started.
    """
    script = f"""P1="$1"; P2="$2"
for s in $(seq 1 {samples}); do
  seed=$(({seed_base} + s * 7919))
  out=$(GS_N={n} GS_ROUND={parallel} GS_K={internal_k} GS_M={m} GS_TARGET={tau} \\
    GS_SEED=$seed GS_P1_FILE="$P1" GS_P2_FILE="$P2" timeout 120 {GS_BIN} 2>/dev/null)
  count=$(printf '%s\\n' "$out" | grep -o 'count =[0-9]*' | head -1 | tr -dc '0-9')
  echo "SAMPLE $s $count"
done"""
    proc = _wsl(["bash", "-lc", script, "bash", p1, p2],
                timeout=min(3600, max(300, samples * 20)))
    pairs: list[tuple[int, int]] = []
    for line in (proc.stdout or "").splitlines():
        match = re.match(r"SAMPLE\s+(\d+)\s+(\d+)\s*$", line.strip())
        if match:
            pairs.append((int(match.group(1)), int(match.group(2))))
    if proc.returncode != 0 or len(pairs) != samples:
        detail = ((proc.stdout or "") + "\n" + (proc.stderr or ""))[-500:]
        raise RuntimeError(f"GS 批量执行失败（期望 {samples} 轮，得到 {len(pairs)} 轮）：{detail}")
    pairs.sort()
    return [count for _, count in pairs]


def gs_curve(payload: dict[str, Any]) -> dict[str, Any]:
    """Run the GS-only acceptance curve over constructed intersection sizes.

    Each z point constructs two size-N sets with exactly z shared elements and
    then performs independent GS executions.  F-count and the upper-layer
    threshold decision are not invoked.
    """
    if not isinstance(payload, dict):
        raise ValueError("请求体必须是 JSON 对象")
    try:
        n = int(payload.get("n", 1024))
        parallel = int(payload.get("k", 30))
        tau = int(payload.get("tau", 9))
        m = int(payload.get("m", 16))
        samples = int(payload.get("samples", 20))
        z_step = int(payload.get("z_step", max(1, n // 16)))
    except (TypeError, ValueError):
        raise ValueError("k/tau/m/N/samples/z_step 必须是整数") from None
    if n < 64 or n > MAX_ITEMS or (n & (n - 1)) != 0:
        raise ValueError(f"N 必须是 >=64 的 2 的幂且 <= {MAX_ITEMS}")
    if parallel < 1 or parallel > 256:
        raise ValueError("GS 并行次数 k 必须在 1..256")
    if tau < 1 or tau > parallel:
        raise ValueError("GS 内部接受门限 tau 必须在 1..k")
    if m not in (16, 32, 64):
        raise ValueError("字段位数 m 只能是 16/32/64")
    if samples < 1 or samples > 500:
        raise ValueError("单 z 采样轮数必须在 1..500")
    if z_step < 1 or z_step > n:
        raise ValueError("z 步长必须在 1..N")
    zs = list(range(0, n + 1, z_step))
    if zs[-1] != n:
        zs.append(n)
    total_planned = len(zs) * samples
    if total_planned > 20000:
        raise ValueError(f"z 点数 × 采样轮数过大（{len(zs)}×{samples}）；请增大步长或减少采样轮数")
    # The official source uses k = floor(log2(threshold*N)) + 1 with
    # threshold=0.5, which equals log2(N) for a power-of-two N.
    internal_k = max(1, int(math.floor(math.log2(n))))
    if not _LOCK.acquire(blocking=False):
        raise RuntimeError("已有一个 CCS'23 任务在运行；请稍后重试")
    try:
        points = []
        total_runs = 0
        for z in zs:
            workdir = tempfile.mkdtemp(prefix=f"ccs23-curve-z{z}-")
            try:
                a_values, b_values = _curve_sets(n, z, m)
                if len(set(a_values) & set(b_values)) != z:
                    raise RuntimeError(f"构造的 A/B 集合交集规模不等于 z={z}")
                paths = []
                for idx, values in enumerate((a_values, b_values), start=1):
                    path = os.path.join(workdir, f"p{idx}.csv")
                    with open(path, "w", encoding="utf-8", newline="\n") as handle:
                        handle.write("\n".join(values) + "\n")
                    paths.append(_wsl_path(path))
                accepted = 0
                total_count = 0
                last_count = None
                counts = _run_gs_batch(
                    paths[0], paths[1], n, parallel, internal_k, m,
                    tau, samples, 1000003 + z * 100003,
                )
                for count in counts:
                    last_count = count
                    total_count += count
                    total_runs += 1
                    # FalsePositiveTest.cpp:365 defines GS native acceptance as
                    # count >= target.
                    if count >= tau:
                        accepted += 1
                points.append({
                    "z": z,
                    "trials": samples,
                    "accepted": accepted,
                    "rejected": samples - accepted,
                    "accept_rate": accepted / samples,
                    "last_gs_count": last_count,
                    "mean_gs_count": total_count / samples,
                })
            finally:
                shutil.rmtree(workdir, ignore_errors=True)
        return {
            "ok": True,
            "n": n,
            "k": parallel,
            "tau": tau,
            "m": m,
            "samples": samples,
            "z_step": z_step,
            "z_points": len(zs),
            "internal_k": internal_k,
            "internal_m2": internal_k + 4,
            "total_runs": total_runs,
            "accept_rule": "GS count >= tau（对应 FalsePositiveTest.cpp:365 的 count>=target）",
            "points": points,
            "source": "官方 gs_hashtable.cpp 的 GS_Protocol_hash_search；直接调用 GS 二进制，不调用 F-count",
            "note": (
                "每个 z 自动构造两个大小为 N、真实交集恰为 z 的 A/B 测试集合；"
                "每个采样轮只重新执行 GS 随机哈希与集合大小测试，不执行 F-count，也不做上层 target 判定。"
            ),
            "mapping": {
                "k": "GS 并行轮数（源码 Round）",
                "tau": "GS 内部接受门限（源码 target；count >= tau 判定）",
                "m": "GF(2^m) 字段位数（源码 m）",
                "n": "GS 容量（源码 N）",
                "z": "自动构造的 A/B 集合真实交集规模",
                "internal_k": "源码内部哈希位宽 k（由 N 推导：log2 N）",
                "internal_m2": "源码哈希表位宽 m2（internal_k + 4）",
            },
            "paper_note": (
                "本曲线对应 CCS'23 论文定义的 GS 原生接受概率函数 F_(k,tau,l)-GS(z)；"
                "仅 GS 集合大小测试阶段，不包含 F-count 安全计数与上层阈值判定，"
                "不是 GS+F-count 管线通过率。"
            ),
        }
    finally:
        _LOCK.release()


def _paper_gs_target(rounds: int) -> int:
    """Official GS internal target from FalsePositiveTest.cpp.

    float ex = 5.0 / 8.0; float p = 1.0 / 2.0;
    int target = (int)(ex * p * Round);
    """
    return int((5.0 / 8.0) * 0.5 * rounds)


def real_curve(payload: dict[str, Any]) -> dict[str, Any]:
    """Measure the real GS and GS+F-count acceptance rates over z.

    For every z, two size-N sets with exactly z shared elements are generated.
    Every experiment runs the real GS binary and the real two-party semi2k
    F-count through run_threshold_pipeline.sh.  The final PSI stage is not
    implemented by the official repository and is never synthesised here.
    """
    if not isinstance(payload, dict):
        raise ValueError("请求体必须是 JSON 对象")
    try:
        n = int(payload.get("n", 128))
        rounds = int(payload.get("k", 30))
        m = int(payload.get("m", 16))
        tau = int(payload.get("tau", 15))
        experiments = int(payload.get("experiments", 5))
        seed_base = int(payload.get("seed", 1))
        raw_step = payload.get("z_step", 0)
        if raw_step in (None, "", 0, "0"):
            z_step = max(1, n // 8)
        else:
            z_step = int(raw_step)
    except (TypeError, ValueError):
        raise ValueError("n/k/m/tau/experiments/seed/z_step 必须是整数") from None
    if n < 64 or n > MAX_ITEMS or (n & (n - 1)) != 0:
        raise ValueError(f"N 必须是 >=64 的 2 的幂且 <= {MAX_ITEMS}")
    if rounds < 1 or rounds > MAX_ROUNDS:
        raise ValueError(f"GS 并行次数 k 必须在 1..{MAX_ROUNDS}")
    if m not in (16, 32, 64):
        raise ValueError("字段位数 m 只能是 16/32/64")
    if tau < 0 or tau > rounds:
        raise ValueError("交集门限 tau 必须在 0..k")
    if experiments < 1 or experiments > MAX_CURVE_EXPERIMENTS:
        raise ValueError(f"每 z 实验次数必须在 1..{MAX_CURVE_EXPERIMENTS}")
    if seed_base < 1 or seed_base > 2**31 - 1:
        raise ValueError("seed 超出范围")
    if z_step < 1 or z_step > n:
        raise ValueError("z 步长必须在 1..N；填 0 表示自动使用 N/8")
    zs = list(range(0, n + 1, z_step))
    if zs[-1] != n:
        zs.append(n)
    if len(zs) * experiments > MAX_CURVE_RUNS:
        raise ValueError(
            f"z 点数 × 实验次数过大（{len(zs)}×{experiments}）；"
            f"请增大 z 步长或减少实验次数（上限 {MAX_CURVE_RUNS} 次真实运行）"
        )
    internal_k = max(1, int(math.floor(math.log2(n))))
    internal_m2 = internal_k + 4
    gs_tau = _paper_gs_target(rounds)
    if not _LOCK.acquire(blocking=False):
        raise RuntimeError("已有一个 CCS'23 任务在运行；请稍后重试")
    curve_id = uuid.uuid4().hex[:12]
    started = time.time()
    try:
        os.makedirs(CURVE_DIR, exist_ok=True)
        summary_path = os.path.join(
            CURVE_DIR, f"curve_{time.strftime('%Y%m%d_%H%M%S')}_{curve_id}.tsv"
        )
        points: list[dict[str, Any]] = []
        log_samples: list[dict[str, Any]] = []
        total_runs = 0
        header = (
            "z\ttrial\tseed\tgs_count\tgs_tau\tgs_accept\tmpc_compare\t"
            "mpc_count\tmpc_accept\tpipeline_accept\tagreement\tgs_log\tmpc_log\n"
        )
        with open(summary_path, "w", encoding="utf-8", newline="\n") as summary:
            summary.write(header)
            summary.flush()
            for z in zs:
                a_values, b_values = _curve_sets(n, z, m)
                if len(set(a_values) & set(b_values)) != z:
                    raise RuntimeError(f"构造的 A/B 集合交集规模不等于 z={z}")
                gs_accepted = 0
                fcount_accepted = 0
                pipeline_accepted = 0
                agreements = 0
                gs_sum = 0
                mpc_sum = 0
                mpc_count_n = 0
                z_logs: list[dict[str, Any]] = []
                for trial in range(1, experiments + 1):
                    seed = (seed_base * 1000003 + z * 1009 + trial * 7919) % (2**31 - 1) + 1
                    cfg = validate({
                        "sets": [a_values, b_values],
                        "n": n,
                        "rounds": rounds,
                        "k": internal_k,
                        "m": m,
                        "target": tau,
                        "seed": seed,
                    })
                    token = f"rc{curve_id[:6]}z{z}t{trial}"
                    row = _run_once(cfg, seed=seed, token=token)
                    raw_gs = row.get("gs_count")
                    if raw_gs in (None, ""):
                        raise RuntimeError(f"z={z} trial={trial} 没有 GS count")
                    gs_count = int(raw_gs)
                    mpc_compare = str(row.get("mpc_compare") or "")
                    raw_mpc = row.get("mpc_count")
                    mpc_count = None if raw_mpc in (None, "", "NA") else int(raw_mpc)
                    gs_accept = gs_count >= gs_tau
                    mpc_accept = mpc_compare == "1"
                    pipe_accept = gs_accept and mpc_accept
                    agreement = row.get("agreement")
                    gs_accepted += 1 if gs_accept else 0
                    fcount_accepted += 1 if mpc_accept else 0
                    pipeline_accepted += 1 if pipe_accept else 0
                    agreements += 1 if agreement is True else 0
                    gs_sum += gs_count
                    if mpc_count is not None:
                        mpc_sum += mpc_count
                        mpc_count_n += 1
                    total_runs += 1
                    summary.write(
                        f"{z}\t{trial}\t{seed}\t{gs_count}\t{gs_tau}\t{int(gs_accept)}\t"
                        f"{mpc_compare}\t{'' if mpc_count is None else mpc_count}\t"
                        f"{int(mpc_accept)}\t{int(pipe_accept)}\t"
                        f"{'1' if agreement is True else ('0' if agreement is False else 'NA')}\t"
                        f"{row.get('gs_log', '')}\t{row.get('mpc_log', '')}\n"
                    )
                    summary.flush()
                    if trial == 1 or trial == experiments:
                        z_logs.append({
                            "z": z,
                            "trial": trial,
                            "seed": seed,
                            "gs_count": gs_count,
                            "mpc_compare": mpc_compare,
                            "mpc_count": mpc_count,
                            "gs_log": row.get("gs_log"),
                            "mpc_log": row.get("mpc_log"),
                        })
                points.append({
                    "z": z,
                    "experiments": experiments,
                    "gs_accepted": gs_accepted,
                    "gs_rate": gs_accepted / experiments,
                    "fcount_accepted": fcount_accepted,
                    "fcount_rate": fcount_accepted / experiments,
                    "pipeline_accepted": pipeline_accepted,
                    "pipeline_rate": pipeline_accepted / experiments,
                    "rejected": experiments - pipeline_accepted,
                    "mean_gs_count": gs_sum / experiments,
                    "mean_mpc_count": (mpc_sum / mpc_count_n) if mpc_count_n else None,
                    "agreements": agreements,
                    "logs": z_logs,
                })
                log_samples.extend(z_logs)
        return {
            "ok": True,
            "curve_id": curve_id,
            "n": n,
            "k": rounds,
            "tau": tau,
            "m": m,
            "experiments": experiments,
            "z_step": z_step,
            "z_points": len(zs),
            "gs_tau": gs_tau,
            "gs_tau_rule": "floor(5/16 * k)，对应 FalsePositiveTest.cpp 的 target=(int)(ex*p*Round)",
            "internal_k": internal_k,
            "internal_m2": internal_m2,
            "total_runs": total_runs,
            "elapsed_s": round(time.time() - started, 2),
            "points": points,
            "summary_log": summary_path,
            "log_samples": log_samples,
            "full_psi": False,
            "full_psi_note": (
                "完整 pTPSI 最终概率未实现：官方 2023 仓库不包含最终 PSI 阶段。"
                "本页只统计 GS 阶段和 GS+F-count 阶段的真实接受率，不把二者冒充为完整 pTPSI 成功概率。"
            ),
            "note": (
                "每个 z 和每轮实验都重新执行真实 GS，并把该轮 GS 输出送入两个真实的 "
                "MP-SPDZ semi2k 进程执行 F-count；不使用随机数仿真、历史 summary.tsv 或预设曲线。"
            ),
            "paper": {
                "title": "Efficient Multiparty Probabilistic Threshold Private Set Intersection",
                "venue": "ACM CCS 2023",
                "doi": "10.1145/3576915.3623158",
                "url": "https://doi.org/10.1145/3576915.3623158",
                "gs_source": "gs_hashtable.cpp: GS_Protocol_hash_search / count",
                "gs_acceptance": "FalsePositiveTest.cpp:365: if (count >= target)",
                "gs_target_rule": "target = (int)((5/8) * (1/2) * Round)",
                "fcount_source": "F-count-SPDZ.mpc / make_fcount_mpc.py",
                "fcount_rule": "compare_result = count > target",
                "mapping": {
                    "tau": "F-count 交集门限；compare_result = count > tau",
                    "k": "GS 并行轮数 Round",
                    "m": "GF(2^m) 字段位数（本页作为安全参数暴露）",
                    "n": "GS 容量 N / 集合大小",
                    "gs_tau": "GS 内部接受门限 τ_GS = floor(5/16 * k)",
                    "internal_k": "源码内部哈希位宽 k0 = log2 N",
                    "internal_m2": "源码哈希表位宽 m2 = k0 + 4（源码固定 +4）",
                },
                "verification_note": (
                    "论文全文未随仓库提供，且当前网络环境访问 ACM DOI 返回 403；"
                    "以上参数映射按官方仓库源码与论文 DOI/摘要核对，"
                    "未直接读取论文定理编号的部分不写成已证明。"
                ),
            },
        }
    finally:
        _LOCK.release()


def history() -> dict[str, Any]:
    now = time.time()
    with _HISTORY_LOCK:
        cached = _HISTORY_CACHE["payload"]
        if cached and now - float(_HISTORY_CACHE["at"] or 0.0) < 30:
            return dict(cached)
    try:
        proc = _wsl(["cat", HISTORY], timeout=15)
        lines = [line for line in proc.stdout.splitlines() if line.strip()]
    except (OSError, subprocess.SubprocessError):
        lines = []
    rows: list[dict[str, Any]] = []
    for line in lines[1:]:
        parts = line.split("\t")
        if len(parts) != 7:
            continue
        try:
            rows.append({
                "fraction": float(parts[0]),
                "seed": int(parts[1]),
                "gs_count": int(parts[2]),
                "target": int(parts[3]),
                "mpc_compare": parts[4],
                "mpc_count": int(parts[5]) if parts[5] not in ("", "NA") else None,
                "agreement": parts[6],
            })
        except ValueError:
            continue
    groups: dict[float, dict[str, Any]] = {}
    for row in rows:
        group = groups.setdefault(row["fraction"], {"fraction": row["fraction"], "trials": 0,
                                                    "accepted": 0, "agreements": 0, "counts": []})
        group["trials"] += 1
        group["accepted"] += 1 if row["mpc_compare"] == "1" else 0
        group["agreements"] += 1 if row["agreement"] == "OK" else 0
        if row["mpc_count"] is not None:
            group["counts"].append(row["mpc_count"])
    for group in groups.values():
        group["accept_rate"] = group["accepted"] / group["trials"] if group["trials"] else None
        group["mean_count"] = sum(group["counts"]) / len(group["counts"]) if group["counts"] else None
        group["agreement_rate"] = group["agreements"] / group["trials"] if group["trials"] else None
        del group["counts"]
    payload = {
        "available": bool(rows),
        "rows": rows,
        "groups": sorted(groups.values(), key=lambda item: item["fraction"]),
        "source": "N=1024, Round=30, k=8, m=16, target=9, 20 seeds per fraction; official GS + semi2k F-count",
    }
    with _HISTORY_LOCK:
        _HISTORY_CACHE["at"] = time.time()
        _HISTORY_CACHE["payload"] = dict(payload)
    return payload

#!/usr/bin/env python3
"""Generate inputs, compile the parameterised F-count circuit, run MP-SPDZ.

The output is always one JSON object.  This runner never invents a timing: if
MP-SPDZ is missing or the circuit fails, it returns ``ok=false`` and an error.

``--dry-run`` only generates buckets and reports the plaintext expected count;
it is used by the Windows tests and does not need MP-SPDZ.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time

MOD63 = (1 << 63) - 1


def load_values(path: str) -> list[int]:
    values: list[int] = []
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            text = line.strip()
            if not text or text.startswith("#"):
                continue
            try:
                if text.lower().startswith("0x"):
                    value = int(text, 16)
                else:
                    value = int(text, 10)
            except ValueError:
                value = int(hashlib.sha256(text.encode("utf-8")).hexdigest()[:16], 16)
            values.append(value)
    return values


def synthetic_values(n: int) -> tuple[list[int], list[int]]:
    n = max(2, int(n))
    half = n // 2
    left = [0x1000 + i for i in range(n)]
    right = left[:half] + [0x8000 + i for i in range(n - half)]
    return left, right


def normalise(value: int) -> int:
    # Keep every real element non-zero and inside signed-64 range.  A bitmask
    # here would clear the low bit and silently halve the bucket space.
    return (int(value) % MOD63) + 1


def bucketize(values: list[int], rounds: int, max_set: int) -> list[list[int]]:
    buckets: list[list[int]] = [[] for _ in range(rounds)]
    for value in values:
        item = normalise(value)
        buckets[item % rounds].append(item)
    result: list[list[int]] = []
    for bucket in buckets:
        ordered = sorted(set(bucket))
        result.append(ordered[:max_set])
    return result


def flatten(buckets: list[list[int]], max_set: int) -> list[int]:
    data: list[int] = []
    for bucket in buckets:
        padded = list(bucket) + [0] * (max_set - len(bucket))
        data.extend(padded[:max_set])
    return data


def render_template(path: str, rounds: int, max_set: int, target: int,
                    input_player_b: int = 1) -> str:
    with open(path, "r", encoding="utf-8") as handle:
        template = handle.read()
    return template.format(rounds=rounds, max_set=max_set, target=target,
                           input_player_b=int(input_player_b))


def write_inputs(mp_spdz: str, data0: list[int], data1: list[int] | None = None) -> "InputGuard":
    return InputGuard(mp_spdz, data0, data1)


class InputGuard:
    """Temporarily install MP-SPDZ input files and restore them afterwards."""

    def __init__(self, mp_spdz: str, data0: list[int], data1: list[int] | None = None,
                 keep: bool = False):
        self.player_data = os.path.join(mp_spdz, "Player-Data")
        self.data = {0: data0}
        if data1 is not None:
            self.data[1] = data1
        self.keep = keep
        self.backups: dict[str, str] = {}
        self.lock_handle = None

    def __enter__(self) -> "InputGuard":
        os.makedirs(self.player_data, exist_ok=True)
        lock_path = os.path.join(self.player_data, ".fcount.lock")
        self.lock_handle = open(lock_path, "a+", encoding="utf-8")
        try:
            import fcntl

            fcntl.flock(self.lock_handle.fileno(), fcntl.LOCK_EX)
        except (ImportError, OSError):
            pass
        for party, values in self.data.items():
            path = os.path.join(self.player_data, f"Input-P{party}-0")
            if os.path.exists(path):
                backup = path + ".fcount-backup"
                if os.path.exists(backup):
                    os.remove(backup)
                os.replace(path, backup)
                self.backups[path] = backup
            with open(path, "w", encoding="utf-8", newline="\n") as handle:
                handle.write("\n".join(str(item) for item in values) + "\n")
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        for party in self.data:
            path = os.path.join(self.player_data, f"Input-P{party}-0")
            if self.keep:
                continue
            try:
                os.remove(path)
            except OSError:
                pass
            backup = self.backups.get(path)
            if backup and os.path.exists(backup):
                os.replace(backup, path)
        try:
            import fcntl

            if self.lock_handle:
                fcntl.flock(self.lock_handle.fileno(), fcntl.LOCK_UN)
        except (ImportError, OSError):
            pass
        if self.lock_handle:
            self.lock_handle.close()


def _compile(mp_spdz: str, program: str, source: str, timeout: float) -> None:
    source_dir = os.path.join(mp_spdz, "Programs", "Source")
    os.makedirs(source_dir, exist_ok=True)
    target = os.path.join(source_dir, program + ".mpc")
    with open(target, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(source)
    proc = subprocess.run(
        [sys.executable, "compile.py", "-R", "128", program],
        cwd=mp_spdz,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    if proc.returncode != 0:
        tail = ((proc.stdout or "") + "\n" + (proc.stderr or ""))[-1600:]
        raise RuntimeError(f"MP-SPDZ compile.py 退出码 {proc.returncode}：{tail}")


def _parse_output(output: str) -> bool:
    """Read only the opened threshold bit.

    The official F-count-SPDZ.mpc prints only ``compare_result.reveal()``;
    revealing the raw count would leak the intersection size even when the
    threshold is not met, which pTPSI forbids.  ``expected`` is computed
    locally from the inputs for teaching and is never used as protocol output.
    """
    compare_match = re.search(r"COMPARE\s+([01])", output)
    if not compare_match:
        raise RuntimeError(f"MP-SPDZ 输出里没有 COMPARE：{output[-1200:]}")
    return compare_match.group(1) == "1"


def _run_emulate(mp_spdz: str, program: str, timeout: float) -> str:
    binary = os.path.join(mp_spdz, "emulate.x")
    if not os.path.isfile(binary):
        raise RuntimeError("未找到 emulate.x；先 make -C $PAPER_MP_SPDZ_DIR emulate.x")
    def invoke(args: list[str]) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            args,
            cwd=mp_spdz,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )

    # emulate.x has no -N option: it is a single-process, cleartext VM.  The
    # circuit therefore reads both parties' buckets from player 0.
    proc = invoke([binary, program])
    output = (proc.stdout or "") + "\n" + (proc.stderr or "")
    if proc.returncode != 0:
        raise RuntimeError(f"emulate.x 退出码 {proc.returncode}：{output[-1600:]}")
    return output


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _ensure_ssl(mp_spdz: str, nplayers: int = 2) -> None:
    """Make sure semi2k has the certificates required by MP-SPDZ networking."""
    player_data = os.path.join(mp_spdz, "Player-Data")
    os.makedirs(player_data, exist_ok=True)

    def rehash() -> None:
        openssl = shutil.which("openssl")
        if openssl:
            subprocess.run(
                [openssl, "rehash", player_data],
                cwd=mp_spdz,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=60,
            )

    def missing_players() -> list[int]:
        return [
            index for index in range(nplayers)
            if not os.path.isfile(os.path.join(player_data, f"P{index}.pem"))
            or not os.path.isfile(os.path.join(player_data, f"P{index}.key"))
        ]

    missing = missing_players()
    if not missing:
        rehash()
        return
    script = os.path.join(mp_spdz, "Scripts", "setup-ssl.sh")
    if os.path.isfile(script):
        subprocess.run(
            ["bash", script, str(nplayers)],
            cwd=mp_spdz,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
        missing = missing_players()
        if not missing:
            rehash()
            return
    openssl = shutil.which("openssl")
    if not openssl:
        raise RuntimeError(
            "semi2k 需要 SSL 证书；安装 openssl 后运行 "
            f"bash {os.path.join(mp_spdz, 'Scripts', 'setup-ssl.sh')} 2"
        )
    for index in missing:
        cert = os.path.join(player_data, f"P{index}.pem")
        key = os.path.join(player_data, f"P{index}.key")
        proc = subprocess.run(
            [openssl, "req", "-newkey", "rsa", "-nodes", "-x509", "-days", "30",
             "-out", cert, "-keyout", key, "-subj", f"/CN=P{index}"],
            cwd=mp_spdz,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
        if proc.returncode != 0:
            tail = ((proc.stdout or "") + "\n" + (proc.stderr or ""))[-800:]
            raise RuntimeError(f"生成 semi2k SSL 证书失败：{tail}")
    rehash()


def _run_semi2k(mp_spdz: str, program: str, timeout: float) -> str:
    binary = os.path.join(mp_spdz, "semi2k-party.x")
    if not os.path.isfile(binary):
        raise RuntimeError("未找到 semi2k-party.x；先 make -C $PAPER_MP_SPDZ_DIR semi2k-party.x")
    _ensure_ssl(mp_spdz)
    port = _free_port()
    # -p is the player number, -pn is the base port.  Do not confuse the two.
    base = [binary, "-N", "2", "-h", "127.0.0.1", "-pn", str(port)]
    procs = [
        subprocess.Popen(
            base + ["-p", str(party), program],
            cwd=mp_spdz,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        for party in (0, 1)
    ]
    outputs: list[str] = []
    try:
        for proc in procs:
            out, _ = proc.communicate(timeout=timeout)
            outputs.append(out or "")
    except subprocess.TimeoutExpired:
        for proc in procs:
            proc.kill()
        raise RuntimeError(f"semi2k 超时（{timeout:.0f}s）")
    output = "\n".join(outputs)
    if any(proc.returncode != 0 for proc in procs):
        raise RuntimeError(f"semi2k 退出码异常：{output[-1600:]}")
    return output


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mp-spdz", default=os.path.expanduser("~/TPSST/MP-SPDZ"))
    parser.add_argument("--mpc", required=True)
    parser.add_argument("--input-a", default="")
    parser.add_argument("--input-b", default="")
    parser.add_argument("--n", type=int, default=64)
    parser.add_argument("--rounds", type=int, default=0)
    parser.add_argument("--max-set", type=int, default=8)
    parser.add_argument("--target", type=int, default=-1)
    parser.add_argument("--protocol", choices=["emulate", "semi2k"], default="emulate")
    parser.add_argument("--timeout", type=float, default=0.0)
    parser.add_argument("--keep-inputs", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    if args.input_a and args.input_b:
        values_a = load_values(args.input_a)
        values_b = load_values(args.input_b)
    else:
        values_a, values_b = synthetic_values(args.n)
    if not values_a or not values_b:
        raise RuntimeError("A/B 至少各需要一个元素")

    rounds = max(1, int(args.rounds or min(64, max(1, max(len(values_a), len(values_b)) // 2))))
    max_set = max(1, min(64, int(args.max_set or 8)))
    target = int(args.target) if args.target >= 0 else max(0, rounds // 2)
    buckets_a = bucketize(values_a, rounds, max_set)
    buckets_b = bucketize(values_b, rounds, max_set)
    expected = sum(1 for left, right in zip(buckets_a, buckets_b) if set(left) & set(right))
    data_a = flatten(buckets_a, max_set)
    data_b = flatten(buckets_b, max_set)

    if args.dry_run:
        print(json.dumps({
            "ok": True,
            "available": True,
            "mode": "dry-run",
            "protocol": "input generation only",
            "count": expected,
            "expected_count": expected,
            "matches_expected": True,
            "target": target,
            "compare": expected > target,
            "rounds": rounds,
            "max_set": max_set,
            "n": max(len(values_a), len(values_b)),
            "input_a": len(values_a),
            "input_b": len(values_b),
            "elapsed_s": 0.0,
            "wall_s": 0.0,
            "scope": "只生成 GS 风格桶并做明文校验；没有执行 MPC",
            "note": "dry-run 不是 F-count 实测。",
        }))
        return 0

    mp_spdz = os.path.expanduser(args.mp_spdz)
    if not os.path.isfile(os.path.join(mp_spdz, "compile.py")):
        raise RuntimeError(f"MP-SPDZ 目录无效：{mp_spdz}")
    emulate = args.protocol == "emulate"
    input_player_b = 0 if emulate else 1
    source = render_template(args.mpc, rounds, max_set, target,
                             input_player_b=input_player_b)
    program = "fcount_" + hashlib.sha1(source.encode("utf-8")).hexdigest()[:12]
    timeout = args.timeout if args.timeout > 0 else (900.0 if args.protocol == "semi2k" else 300.0)

    started = time.time()
    _compile(mp_spdz, program, source, timeout)
    if emulate:
        # emulate.x is single-process: both bucket arrays are read from P0.
        with InputGuard(mp_spdz, data_a + data_b, keep=args.keep_inputs):
            output = _run_emulate(mp_spdz, program, timeout)
        scope = (
            "MP-SPDZ emulate 单进程明文模拟；两方输入合并到 P0 读取；"
            "小规模参数化 F-count；不含网络"
        )
    else:
        with InputGuard(mp_spdz, data_a, data_b, keep=args.keep_inputs):
            output = _run_semi2k(mp_spdz, program, timeout)
        scope = "MP-SPDZ semi2k 两方在线执行（live preprocessing）；小规模参数化 F-count"
    elapsed = round(time.time() - started, 3)
    compare = _parse_output(output)
    if compare != (expected > target):
        raise RuntimeError(
            f"MPC compare={compare} 与明文预期 {(expected > target)} 不一致"
        )
    print(json.dumps({
        "ok": True,
        "available": True,
        "mode": args.protocol,
        "protocol": "MP-SPDZ F-count (two-party)",
        "count": None,
        "count_revealed": False,
        "expected_count": expected,
        "matches_expected": True,
        "target": target,
        "compare": compare,
        "rounds": rounds,
        "max_set": max_set,
        "n": max(len(values_a), len(values_b)),
        "input_a": len(values_a),
        "input_b": len(values_b),
        "threads": 1,
        "elapsed_s": elapsed,
        "wall_s": elapsed,
        "program": program,
        "scope": scope,
        "note": "小规模参数化电路；不是论文 2^20 的优化 F-count，论文 1.62s 仅作参考。MPC 只公开门限比较位，不公开交集计数。",
    }))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # noqa: BLE001 - one JSON object is the contract
        print(json.dumps({"ok": False, "available": True, "error": str(exc)}))
        sys.exit(1)

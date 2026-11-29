#!/usr/bin/env python3
"""Run the pinned BlazingFastPSI online phase and print one JSON object.

Two ways to use it:

* ``--role both`` (default) starts Alice and Bob on this machine.  With
  ``--mode loopback`` the two processes use 127.0.0.1; with ``--mode p2p`` Bob
  connects to ``--connect-host``; with ``--mode relay`` a blind TCP relay sits
  between them.
* ``--role alice`` or ``--role bob`` runs exactly one party on the machine that
  owns that party's input file.  The orchestrator only exchanges the listening
  host/port and the final JSON, never the other party's input file.

The binary is the upstream BlazingFastPSI ``alice`` program with a small input
and JSON-output patch.  The protocol code is not modified.  The result is the
intersection cardinality; element recovery is not implemented upstream.
"""

from __future__ import annotations

import argparse
import atexit
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from tcp_relay import TcpRelay  # noqa: E402


def free_port(host: str = "127.0.0.1") -> int:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind((host, 0))
        return int(sock.getsockname()[1])
    finally:
        sock.close()


def count_elements(path: str) -> int:
    seen = set()
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            item = line.strip()
            if not item or item.startswith("#"):
                continue
            seen.add(item)
    return len(seen)


def tail(path: str, limit: int = 4000) -> str:
    try:
        with open(path, "rb") as handle:
            data = handle.read()
    except OSError:
        return ""
    return data[-limit:].decode("utf-8", errors="replace")


def emit(payload: dict, out_path: str = "") -> int:
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    if out_path:
        with open(out_path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text + "\n")
    print(text)
    return 0 if payload.get("ok") else 1


def _subprocess_env(executable: str) -> dict:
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


def start_party(executable: str, party: int, port: int, input_path: str,
                json_path: str, log_path: str, threads: int,
                host: str | None = None) -> tuple:
    command = [
        executable,
        str(party),
        str(port),
        "--input", input_path,
        "--json-out", json_path,
        "--threads", str(threads),
    ]
    if party == 2 and host:
        command.extend(["--host", host])
    log_handle = open(log_path, "wb")
    process = subprocess.Popen(
        command,
        stdout=log_handle,
        stderr=subprocess.STDOUT,
        cwd=os.path.dirname(executable) or None,
        env=_subprocess_env(executable),
    )
    return process, log_handle


def _read_json(path: str) -> dict | None:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
        return payload if isinstance(payload, dict) else None
    except (OSError, ValueError):
        return None


def _base_payload(executable: str) -> dict:
    return {
        "ok": True,
        "available": True,
        "parties": 2,
        "protocol": "BlazingFastPSI online phase",
        "source": "github.com/BlazingFastPSI/BlazingFastPSI @ e5eef38457c8df06cadb1988123a2b5976fd5af6",
        "security": "semi-honest; TTP correlated randomness generated locally for the benchmark",
        "result_scope": "intersection cardinality only; element recovery is not implemented",
        "alice": executable,
        "input_scope": "each role reads only its own --input file; the runner never sends the other party's file",
    }


def _relay_payload(relay: TcpRelay | None) -> dict:
    if relay is None:
        return {"used": False}
    stats = relay.stats()
    stats["used"] = True
    return stats


def run_single(executable: str, args: argparse.Namespace) -> int:
    if args.port < 1 or args.port > 65535:
        return emit({
            "ok": False,
            "available": False,
            "error": "single-role mode requires --port 1..65535",
        }, args.json_out)
    input_path = args.input_a if args.role == "alice" else args.input_b
    if not input_path or not os.path.isfile(input_path):
        return emit({
            "ok": False,
            "available": False,
            "error": "single-role mode requires the matching input file",
            "role": args.role,
        }, args.json_out)

    workdir = tempfile.mkdtemp(prefix="psi2p-role-")
    atexit.register(shutil.rmtree, workdir, True)
    party_json = os.path.join(workdir, "party.json")
    party_log = os.path.join(workdir, "party.log")
    party = 1 if args.role == "alice" else 2
    host = args.connect_host if args.role == "bob" else None
    started = time.time()
    process = None
    log_handle = None
    try:
        process, log_handle = start_party(
            executable, party, args.port, input_path, party_json, party_log,
            args.threads, host=host)
        try:
            process.wait(timeout=max(1.0, args.timeout))
        except subprocess.TimeoutExpired:
            process.kill()
            return emit({
                "ok": False,
                "available": False,
                "error": "PSI role timed out",
                "role": args.role,
                "timeout_s": args.timeout,
                "log_tail": tail(party_log),
            }, args.json_out)
    finally:
        if log_handle is not None:
            try:
                log_handle.close()
            except OSError:
                pass

    if process is None or process.returncode != 0:
        return emit({
            "ok": False,
            "available": False,
            "error": "party exited with code %s" % (None if process is None else process.returncode),
            "role": args.role,
            "log_tail": tail(party_log),
        }, args.json_out)

    result = _read_json(party_json)
    if result is None:
        return emit({
            "ok": False,
            "available": False,
            "error": "party did not emit valid JSON",
            "role": args.role,
            "log_tail": tail(party_log),
        }, args.json_out)

    payload = _base_payload(executable)
    payload.update({
        "runner_role": args.role,
        "role": result.get("role"),
        "party": result.get("party"),
        "transport": args.transport,
        "port": args.port,
        "peer_host": host or "",
        "input_count": int(result.get("input_count", 0)),
        "intersection": int(result.get("intersection", -1)),
        "elapsed_s": float(result.get("elapsed_s", 0.0)),
        "wall_s": float(result.get("wall_s", 0.0)),
        "hashing_s": float(result.get("hashing_s", 0.0)),
        "cpu_s": float(result.get("cpu_s", 0.0)),
        "io_counter_bytes": int(result.get("io_counter_bytes", 0)),
        "threads": args.threads,
        "runner_wall_s": round(time.time() - started, 6),
        "relay": {"used": args.transport == "relay"},
        "note": "Single-role mode: this process only saw its own input file. It did not receive the peer's set.",
    })
    return emit(payload, args.json_out)


def run_both(executable: str, args: argparse.Namespace) -> int:
    input_a = args.input_a
    input_b = args.input_b
    if args.sample:
        input_a = os.path.join(HERE, "samples", "a.txt")
        input_b = os.path.join(HERE, "samples", "b.txt")
    if not input_a or not input_b:
        return emit({
            "ok": False,
            "available": False,
            "error": "input files are required (or pass --sample)",
        })
    if not os.path.isfile(input_a) or not os.path.isfile(input_b):
        return emit({
            "ok": False,
            "available": False,
            "error": "input file not found",
            "input_a": input_a,
            "input_b": input_b,
        })

    if args.threads < 1 or args.threads > 256:
        return emit({"ok": False, "available": False, "error": "threads must be 1..256"})

    relay: TcpRelay | None = None
    alice_port = args.port or free_port("127.0.0.1")
    if args.mode == "relay":
        relay_target_port = args.relay_target_port or alice_port
        relay = TcpRelay(
            args.relay_listen_host or "127.0.0.1",
            args.relay_port,
            args.relay_target_host or "127.0.0.1",
            relay_target_port,
        )
        relay.start()
        bob_host = "127.0.0.1" if relay.listen_host in {"0.0.0.0", "::", ""} else relay.listen_host
        bob_port = relay.port
    elif args.mode == "p2p":
        bob_host = args.connect_host
        bob_port = alice_port
    else:
        bob_host = "127.0.0.1"
        bob_port = alice_port

    workdir = tempfile.mkdtemp(prefix="psi2-")
    atexit.register(shutil.rmtree, workdir, True)
    alice_json = os.path.join(workdir, "alice.json")
    bob_json = os.path.join(workdir, "bob.json")
    alice_log = os.path.join(workdir, "alice.log")
    bob_log = os.path.join(workdir, "bob.log")

    alice = bob = None
    alice_log_handle = bob_log_handle = None
    started = time.time()
    try:
        alice, alice_log_handle = start_party(
            executable, 1, alice_port, input_a, alice_json, alice_log, args.threads)
        time.sleep(max(0.0, args.start_delay))
        bob, bob_log_handle = start_party(
            executable, 2, bob_port, input_b, bob_json, bob_log, args.threads, host=bob_host)

        deadline = started + max(1.0, args.timeout)
        for process in (alice, bob):
            remaining = max(0.1, deadline - time.time())
            try:
                process.wait(timeout=remaining)
            except subprocess.TimeoutExpired:
                for victim in (alice, bob):
                    if victim is not None and victim.poll() is None:
                        victim.kill()
                raise
    except subprocess.TimeoutExpired:
        return emit({
            "ok": False,
            "available": False,
            "error": "PSI run timed out",
            "timeout_s": args.timeout,
            "alice_log_tail": tail(alice_log),
            "bob_log_tail": tail(bob_log),
        })
    finally:
        for handle in (alice_log_handle, bob_log_handle):
            if handle is not None:
                try:
                    handle.close()
                except OSError:
                    pass
        if relay is not None:
            relay.stop()

    runner_wall_s = time.time() - started
    for process in (alice, bob):
        if process is None:
            continue
        if process.returncode != 0:
            return emit({
                "ok": False,
                "available": False,
                "error": "party exited with code %s" % process.returncode,
                "alice_log_tail": tail(alice_log),
                "bob_log_tail": tail(bob_log),
            })

    alice_result = _read_json(alice_json)
    bob_result = _read_json(bob_json)
    if alice_result is None or bob_result is None:
        return emit({
            "ok": False,
            "available": False,
            "error": "party did not emit valid JSON",
            "alice_log_tail": tail(alice_log),
            "bob_log_tail": tail(bob_log),
        })
    if not alice_result.get("ok") or not bob_result.get("ok"):
        return emit({
            "ok": False,
            "available": False,
            "error": alice_result.get("error") or bob_result.get("error") or "party reported failure",
            "alice_log_tail": tail(alice_log),
            "bob_log_tail": tail(bob_log),
        })

    intersection = int(alice_result.get("intersection", -1))
    if intersection < 0:
        return emit({
            "ok": False,
            "available": False,
            "error": "Alice did not return an intersection cardinality",
            "alice_log_tail": tail(alice_log),
            "bob_log_tail": tail(bob_log),
        })

    communication_bytes = (
        int(alice_result.get("io_counter_bytes", 0)) +
        int(bob_result.get("io_counter_bytes", 0))
    )
    payload = _base_payload(executable)
    payload.update({
        "runner_role": "both",
        "transport": args.mode,
        "connect_host": bob_host,
        "port": alice_port,
        "bob_port": bob_port,
        "relay": _relay_payload(relay),
        "intersection": intersection,
        "n": max(int(alice_result.get("input_count", 0)), int(bob_result.get("input_count", 0))),
        "input_a": int(alice_result.get("input_count", count_elements(input_a))),
        "input_b": int(bob_result.get("input_count", count_elements(input_b))),
        "n_limit": int(alice_result.get("n_limit", 0)),
        "threads": args.threads,
        "elapsed_s": float(alice_result.get("elapsed_s", 0.0)),
        "wall_s": float(alice_result.get("wall_s", 0.0)),
        "runner_wall_s": round(runner_wall_s, 6),
        "alice_total_s": float(alice_result.get("elapsed_s", 0.0)),
        "bob_total_s": float(bob_result.get("elapsed_s", 0.0)),
        "hashing_s": float(alice_result.get("hashing_s", 0.0)),
        "cpu_s": float(alice_result.get("cpu_s", 0.0)),
        "io_counter_bytes": communication_bytes,
        "communication_mb": round(communication_bytes / (1024.0 * 1024.0), 3),
        "note": "Two-party benchmark. It does not produce an intersection list and must not be presented as Qin-3.",
    })
    return emit(payload, args.json_out)


def main() -> int:
    parser = argparse.ArgumentParser(description="BlazingFastPSI two-party runner")
    parser.add_argument("--alice", required=True, help="path to the patched alice binary")
    parser.add_argument("--role", choices=["both", "alice", "bob"], default="both")
    parser.add_argument("--mode", choices=["loopback", "p2p", "relay"], default="loopback")
    parser.add_argument("--input-a", default="", help="Alice input file")
    parser.add_argument("--input-b", default="", help="Bob input file")
    parser.add_argument("--sample", action="store_true", help="use bundled 3-element intersection sample")
    parser.add_argument("--threads", type=int, default=8)
    parser.add_argument("--port", type=int, default=0, help="0 selects a free port in both-role mode")
    parser.add_argument("--connect-host", default="127.0.0.1", help="Bob connects to this host")
    parser.add_argument("--relay-listen-host", default="127.0.0.1")
    parser.add_argument("--relay-port", type=int, default=0)
    parser.add_argument("--relay-target-host", default="127.0.0.1")
    parser.add_argument("--relay-target-port", type=int, default=0)
    parser.add_argument("--transport", default="direct", help="label used in single-role output")
    parser.add_argument("--json-out", default="", help="write the combined/single JSON here")
    parser.add_argument("--timeout", type=float, default=600.0)
    parser.add_argument("--start-delay", type=float, default=0.8)
    args = parser.parse_args()

    executable = os.path.abspath(os.path.expanduser(args.alice))
    if not os.path.isfile(executable):
        return emit({
            "ok": False,
            "available": False,
            "error": "alice binary not found",
            "alice": executable,
            "hint": "Run demo/scripts/build_blazingfast_psi.sh on Linux first.",
        }, args.json_out)

    if args.role in {"alice", "bob"}:
        return run_single(executable, args)
    return run_both(executable, args)


if __name__ == "__main__":
    sys.exit(main())
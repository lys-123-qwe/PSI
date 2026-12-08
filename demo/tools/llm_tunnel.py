"""Start/stop the reverse SSH tunnels that let the lab servers call the LLM.

Usage:
    python tools/llm_tunnel.py            start proxy + both tunnels
    python tools/llm_tunnel.py --status   show pids / proxy port
    python tools/llm_tunnel.py --stop     stop everything
"""
import argparse
import os
import shutil
import socket
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
KEY = os.path.expanduser("~/.ssh/psi_llm_tunnel")
TARGETS = [
    ("ubuntu@59.70.82.96", "llm-tunnel-lys.pid", "LYS"),
    ("new1@59.70.82.129", "llm-tunnel-new1.pid", "new1"),
]
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def _ssh_path():
    for candidate in (
        r"C:\Windows\Sysnative\OpenSSH\ssh.exe",
        r"C:\Windows\System32\OpenSSH\ssh.exe",
        shutil.which("ssh"),
    ):
        if candidate and os.path.exists(candidate):
            return candidate
    raise RuntimeError("ssh.exe not found")


def _pid_file(name):
    return os.path.join(DATA, name)


def _alive(name):
    path = _pid_file(name)
    if not os.path.isfile(path):
        return None
    try:
        pid = int(open(path).read().strip())
    except (OSError, ValueError):
        return None
    if os.name == "nt":
        result = subprocess.run(["tasklist", "/FI", "PID eq %d" % pid, "/NH"],
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        return pid if str(pid) in result.stdout.decode("latin1", "replace") else None
    try:
        os.kill(pid, 0)
        return pid
    except OSError:
        return None


def _stop(name, label):
    pid = _alive(name)
    if pid:
        subprocess.call(["taskkill", "/PID", str(pid), "/F"],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        print("stopped %s (pid %d)" % (label, pid))
    try:
        os.remove(_pid_file(name))
    except OSError:
        pass


def _spawn(args, log_name):
    log = open(os.path.join(DATA, log_name), "ab")
    return subprocess.Popen(args, stdout=log, stderr=log,
                            creationflags=CREATE_NO_WINDOW)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=18080)
    parser.add_argument("--stop", action="store_true")
    parser.add_argument("--status", action="store_true")
    args = parser.parse_args()
    os.makedirs(DATA, exist_ok=True)

    if args.stop:
        _stop("llm-tunnel-lys.pid", "LYS tunnel")
        _stop("llm-tunnel-new1.pid", "new1 tunnel")
        _stop("llm-proxy.pid", "LLM proxy")
        return

    if args.status:
        print("proxy pid:", _alive("llm-proxy.pid"))
        for _, pid_name, label in TARGETS:
            print("%s tunnel pid:" % label, _alive(pid_name))
        return

    port_open = False
    try:
        with socket.create_connection(("127.0.0.1", args.port), timeout=1):
            port_open = True
    except OSError:
        port_open = False
    if port_open:
        print("LLM proxy already listening on 127.0.0.1:%d; reusing it" % args.port)
    elif _alive("llm-proxy.pid") is None:
        proxy = _spawn([sys.executable, "-u", os.path.join(ROOT, "tools", "llm_proxy.py"),
                        "--port", str(args.port)], "llm-proxy.log")
        open(_pid_file("llm-proxy.pid"), "w").write(str(proxy.pid))
        print("started LLM proxy (pid %d) on 127.0.0.1:%d" % (proxy.pid, args.port))
        time.sleep(1)

    ssh = _ssh_path()
    forward = "%d:127.0.0.1:%d" % (args.port, args.port)
    for host_user, pid_name, label in TARGETS:
        if _alive(pid_name) is not None:
            print("%s tunnel already running (pid %d)" % (label, _alive(pid_name)))
            continue
        proc = _spawn([ssh, "-N", "-R", forward, "-i", KEY,
                       "-o", "BatchMode=yes", "-o", "ExitOnForwardFailure=yes",
                       "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=3",
                       "-o", "StrictHostKeyChecking=accept-new", host_user],
                      "llm-tunnel.log")
        time.sleep(1)
        if proc.poll() is not None:
            print("WARN %s tunnel exited; remote port may already be forwarded" % label)
            continue
        open(_pid_file(pid_name), "w").write(str(proc.pid))
        print("started %s tunnel (pid %d) -> %s" % (label, proc.pid, host_user))
    time.sleep(2)
    print("done; check with --status")


if __name__ == "__main__":
    main()

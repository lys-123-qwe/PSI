"""Tiny stdlib web server for the PSI demo (no third-party dependencies)."""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
WEB = os.path.join(ROOT, "web")
sys.path.insert(0, HERE)

import ptpsi_backend  # noqa: E402
import ccs23_backend  # noqa: E402
import privacy_backend  # noqa: E402
import remote  # noqa: E402
from backends import effective_backend  # noqa: E402
from diagnostics import APP_VERSION, selfcheck, server_info  # noqa: E402
from orchestrator import acquire_port_lock, bench, cancel, progress, run  # noqa: E402
from paper import run_paper_gs  # noqa: E402
from paper_path import status as paper_path_status  # noqa: E402
from scenarios import DISABLED_SCENARIOS, SCENARIOS, default_config  # noqa: E402

MAX_BODY = 48 * 1024 * 1024  # 3 x 131,072 hashes fit comfortably


def _scenario_payload() -> dict:
    return {
        "scenarios": [
            {
                **scenario,
                "defaults": default_config(key),
            }
            for key, scenario in SCENARIOS.items()
        ],
        "disabled": DISABLED_SCENARIOS,
        "backend": effective_backend(),
        "remote": remote.summary(),
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "PSIDemo/1.0"

    def log_message(self, fmt: str, *args) -> None:
        sys.stdout.write("[web] " + fmt % args + "\n")
        sys.stdout.flush()

    def _json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _file(self, path: str, content_type: str | None = None) -> None:
        if not os.path.isfile(path):
            self.send_error(404, "Not found")
            return
        with open(path, "rb") as handle:
            body = handle.read()
        self.send_response(200)
        self.send_header("Content-Type", content_type or mimetypes.guess_type(path)[0] or "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        if path in ("/", "/index.html"):
            self._file(os.path.join(WEB, "index.html"), "text/html; charset=utf-8")
            return
        if path in ("/real", "/real.html"):
            self._file(os.path.join(WEB, "real.html"), "text/html; charset=utf-8")
            return
        if path in ("/ptpsi", "/ptpsi.html"):
            self._file(os.path.join(WEB, "ptpsi.html"), "text/html; charset=utf-8")
            return
        if path in ("/threshold", "/threshold.html"):
            self._file(os.path.join(WEB, "threshold.html"), "text/html; charset=utf-8")
            return
        if path in ("/privacy", "/privacy.html"):
            self._file(os.path.join(WEB, "privacy.html"), "text/html; charset=utf-8")
            return
        if path == "/api/ccs23/status":
            self._json(200, ccs23_backend.status())
            return
        if path == "/api/ccs23/history":
            self._json(200, ccs23_backend.history())
            return
        if path == "/api/ptpsi/status":
            query = parse_qs(parsed.query)
            force = (query.get("force") or ["0"])[0].lower() in {"1", "true", "yes"}
            self._json(200, ptpsi_backend.status(force=force))
            return
        if path == "/api/ptpsi/progress":
            self._json(200, ptpsi_backend.progress())
            return
        if path == "/api/config":
            self._json(200, _scenario_payload())
            return
        if path == "/api/backends":
            query = parse_qs(parsed.query)
            refresh = (query.get("refresh") or ["0"])[0].lower() in {"1", "true", "yes"}
            if refresh and remote.configured():
                remote.status(force=True)
            self._json(200, {
                "ok": True,
                "remote": remote.summary(),
                "backend": effective_backend(),
            })
            return
        if path == "/api/health":
            query = parse_qs(parsed.query)
            refresh = (query.get("refresh") or ["0"])[0].lower() in {"1", "true", "yes"}
            if refresh and remote.configured():
                remote.status(force=True)
            info = server_info(self.server.demo_host, self.server.demo_port, backend=effective_backend())
            self._json(200, {
                "ok": True,
                "version": info["version"],
                "uptime_s": info["uptime_s"],
                "backend": info["backend"],
                "remote": remote.summary(),
                "active": bool(progress().get("active")) or remote.is_inflight(),
            })
            return
        if path == "/api/version":
            self._json(200, server_info(self.server.demo_host, self.server.demo_port, backend=effective_backend()))
            return
        if path == "/api/selfcheck":
            self._json(200, selfcheck(self.server.demo_host, self.server.demo_port))
            return
        if path == "/api/progress":
            if remote.is_inflight():
                try:
                    snapshot = remote.proxy_progress()
                except RuntimeError as exc:
                    snapshot = {"active": False, "remote_error": str(exc)}
            else:
                snapshot = progress()
            self._json(200, snapshot)
            return
        if path == "/api/bench":
            self._json(200, bench())
            return
        if path == "/api/paper-bench":
            if remote.configured():
                try:
                    self._json(200, remote.proxy_paper_bench())
                except RuntimeError as exc:
                    self._json(200, {"available": False, "error": str(exc)})
            else:
                self._json(200, run_paper_gs())
            return
        if path == "/api/paper-path":
            query = parse_qs(parsed.query)
            run_gs = (query.get("run") or ["0"])[0].lower() in {"1", "true", "yes"}
            if remote.configured():
                try:
                    self._json(200, remote.proxy_paper_path(run=run_gs))
                except RuntimeError as exc:
                    self._json(200, {"mode": "paper-2party", "stages": [], "error": str(exc)})
            else:
                self._json(200, paper_path_status(run_gs=run_gs))
            return
        if path == "/api/defaults":
            query = parse_qs(parsed.query)
            scenario = (query.get("scenario") or ["ad"])[0]
            try:
                self._json(200, default_config(scenario))
            except ValueError as exc:
                self._json(404, {"error": str(exc)})
            return
        if path.startswith("/api/"):
            self._json(404, {"error": "未知接口"})
            return
        if path.startswith("/static/"):
            rel = path[len("/static/"):].lstrip("/")
            safe = os.path.normpath(os.path.join(WEB, rel))
            if not safe.startswith(WEB + os.sep):
                self.send_error(403, "Forbidden")
                return
            self._file(safe)
            return
        self.send_error(404, "Not found")

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path == "/api/cancel":
            if remote.is_inflight():
                try:
                    payload = remote.proxy_cancel()
                except RuntimeError as exc:
                    payload = {"cancelled": False, "message": str(exc)}
            else:
                payload = cancel()
            self._json(200, payload)
            return
        if path == "/api/ptpsi/cancel":
            self._json(200, ptpsi_backend.cancel())
            return
        if path == "/api/ptpsi/run":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length > MAX_BODY:
                    self._json(413, {"error": "请求体过大；请减少参与方数量或单方元素数"})
                    return
                if length <= 0:
                    raw = b"{}"
                else:
                    chunks = []
                    remaining = length
                    while remaining > 0:
                        chunk = self.rfile.read(min(remaining, 1024 * 1024))
                        if not chunk:
                            break
                        chunks.append(chunk)
                        remaining -= len(chunk)
                    raw = b"".join(chunks)
                payload = json.loads(raw.decode("utf-8"))
                if not isinstance(payload, dict):
                    self._json(400, {"error": "请求体必须是 JSON 对象"})
                    return
                self._json(200, ptpsi_backend.run(payload))
            except ptpsi_backend.BusyError as exc:
                self._json(409, {"error": str(exc)})
            except json.JSONDecodeError:
                self._json(400, {"error": "请求体不是合法 JSON"})
            except (ValueError, RuntimeError) as exc:
                self._json(400, {"error": str(exc)})
            except Exception as exc:  # noqa: BLE001 - surface to the demo UI
                self._json(500, {"error": f"PTPSI 后端异常：{exc}"})
            return
        if path in ("/api/ccs23/run", "/api/ccs23/experiment", "/api/ccs23/scan", "/api/ccs23/gs-curve", "/api/ccs23/real-curve"):
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length > MAX_BODY:
                    self._json(413, {"error": "请求体过大；请减少集合规模"})
                    return
                if length <= 0:
                    raw = b"{}"
                else:
                    chunks = []
                    remaining = length
                    while remaining > 0:
                        chunk = self.rfile.read(min(remaining, 1024 * 1024))
                        if not chunk:
                            break
                        chunks.append(chunk)
                        remaining -= len(chunk)
                    raw = b"".join(chunks)
                payload = json.loads(raw.decode("utf-8"))
                if not isinstance(payload, dict):
                    self._json(400, {"error": "请求体必须是 JSON 对象"})
                    return
                fn = (
                    ccs23_backend.run if path.endswith("/run")
                    else ccs23_backend.scan if path.endswith("/scan")
                    else ccs23_backend.gs_curve if path.endswith("/gs-curve")
                    else ccs23_backend.real_curve if path.endswith("/real-curve")
                    else ccs23_backend.experiment
                )
                self._json(200, fn(payload))
            except json.JSONDecodeError:
                self._json(400, {"error": "请求体不是合法 JSON"})
            except (ValueError, RuntimeError) as exc:
                self._json(400, {"error": str(exc)})
            except Exception as exc:  # noqa: BLE001
                self._json(500, {"error": f"CCS23 后端异常：{exc}"})
            return
        if path == "/api/privacy/compute":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length > MAX_BODY:
                    self._json(413, {"error": "请求体过大"})
                    return
                raw = b"{}"
                if length > 0:
                    chunks = []
                    remaining = length
                    while remaining > 0:
                        chunk = self.rfile.read(min(remaining, 1024 * 1024))
                        if not chunk:
                            break
                        chunks.append(chunk)
                        remaining -= len(chunk)
                    raw = b"".join(chunks)
                payload = json.loads(raw.decode("utf-8"))
                self._json(200, privacy_backend.compute(payload))
            except json.JSONDecodeError:
                self._json(400, {"error": "请求体不是合法 JSON"})
            except (ValueError, RuntimeError) as exc:
                self._json(400, {"error": str(exc)})
            except Exception as exc:  # noqa: BLE001
                self._json(500, {"error": f"概率模块异常：{exc}"})
            return
        if path != "/api/run":
            self._json(404, {"error": "未知接口"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length > MAX_BODY:
                self._json(413, {"error": "请求体过大（上限 48MB；三方各 2^17 条约 13MB）"})
                return
            if length <= 0:
                raw = b"{}"
            else:
                chunks = []
                remaining = length
                while remaining > 0:
                    chunk = self.rfile.read(min(remaining, 1024 * 1024))
                    if not chunk:
                        break
                    chunks.append(chunk)
                    remaining -= len(chunk)
                raw = b"".join(chunks)
            payload = json.loads(raw.decode("utf-8"))
            if not isinstance(payload, dict):
                self._json(400, {"error": "请求体必须是 JSON 对象"})
                return
            requested = str(payload.get("mode", "")).lower()
            if requested in {"live", "file"}:
                backend = effective_backend()
                result = remote.proxy_run(payload) if backend.get("source") == "remote" else run(payload)
            else:
                result = run(payload)
            self._json(200, result)
        except json.JSONDecodeError:
            self._json(400, {"error": "请求体不是合法 JSON"})
        except Exception as exc:  # noqa: BLE001 - surface the message to the demo UI
            self._json(400, {"error": str(exc)})


class DemoServer(ThreadingHTTPServer):
    """Threaded server that remembers the bind address for diagnostics."""

    daemon_threads = True

    def __init__(self, address, handler, demo_host: str, demo_port: int):
        super().__init__(address, handler)
        self.demo_host = demo_host
        self.demo_port = demo_port


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8787)
    args = parser.parse_args()
    try:
        lock_path = acquire_port_lock()
    except RuntimeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr, flush=True)
        raise SystemExit(1) from None
    httpd = DemoServer((args.host, args.port), Handler, args.host, args.port)
    info = server_info(args.host, args.port)
    print(f"PSI demo v{APP_VERSION} bind {args.host}:{args.port}", flush=True)
    if lock_path:
        print(f"port lock: {lock_path}", flush=True)
    for url in info["urls"]:
        print(f"open: {url}", flush=True)
    print(f"backend: {info['backend']}", flush=True)
    if remote.configured():
        print(f"remote: {remote.remote_url()}", flush=True)
    print(f"front-end: {info['asset_stamp'] or 'unknown'}", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nbye", flush=True)


if __name__ == "__main__":
    main()

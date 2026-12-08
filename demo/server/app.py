"""Tiny stdlib web server for the PSI demo (no third-party dependencies)."""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import ssl
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
WEB = os.path.join(ROOT, "web")
sys.path.insert(0, HERE)

import ccs23_backend  # noqa: E402
import component  # noqa: E402
import distributed  # noqa: E402
import limits  # noqa: E402
import node_agent  # noqa: E402
import remote  # noqa: E402
import agent_demo  # noqa: E402
import agent_samples  # noqa: E402
from backends import effective_backend  # noqa: E402
from diagnostics import APP_VERSION, selfcheck, server_info  # noqa: E402
from orchestrator import acquire_port_lock, bench, cancel, progress, run  # noqa: E402
from paper import run_paper_gs  # noqa: E402
from paper_path import local_ready as paper_path_local_ready  # noqa: E402
from paper_path import status as paper_path_status  # noqa: E402
import psi2p  # noqa: E402
import upload_crypto  # noqa: E402
from scenarios import DISABLED_SCENARIOS, SCENARIOS, default_config  # noqa: E402

MAX_BODY = 48 * 1024 * 1024
# Three sets of 2^20 32-character hashes, including JSON line separators.
MAX_THREE_PARTY_BODY = 112 * 1024 * 1024


class RequestError(Exception):
    def __init__(self, status: int, message: str) -> None:
        self.status = status
        self.message = message
        super().__init__(message)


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
        "distributed": distributed.config_summary(),
        "limits": limits.limits(),
        "component": component.versions(),
    }


def _execute_psi(payload: dict) -> dict:
    """Execute a PSI request through the same paths as /api/run."""
    requested = str(payload.get("mode", "")).lower()
    if requested == "distributed":
        return distributed.run(payload)
    if requested in {"live", "file"}:
        backend = effective_backend()
        return remote.proxy_run(payload) if backend.get("source") == "remote" else run(payload)
    return run(payload)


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
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-PSI-Node-Token")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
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
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def _download(self, filename: str, body: bytes, content_type: str) -> None:
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _body(self, max_body: int = MAX_BODY) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        if length > max_body:
            raise RequestError(413, f"请求体过大（上限 {max_body // (1024 * 1024)} MiB）")
        if length <= 0:
            return {}
        chunks = []
        remaining = length
        while remaining > 0:
            chunk = self.rfile.read(min(remaining, 1024 * 1024))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        try:
            payload = json.loads(b"".join(chunks).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise RequestError(400, "请求体不是合法 JSON") from None
        if not isinstance(payload, dict):
            raise RequestError(400, "请求体必须是 JSON 对象")
        return payload

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-PSI-Node-Token")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Max-Age", "600")
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        if path in ("/", "/index.html"):
            self._file(os.path.join(WEB, "index.html"), "text/html; charset=utf-8")
            return
        if path in ("/real", "/real.html"):
            # "Real data" now means the two-party flow (Alice/Bob each upload).
            # The Qin-3 three-party threshold page lives at /real3.
            self._file(os.path.join(WEB, "psi2p.html"), "text/html; charset=utf-8")
            return
        if path in ("/real3", "/real3.html"):
            self._file(os.path.join(WEB, "real.html"), "text/html; charset=utf-8")
            return
        if path in ("/threshold", "/threshold.html"):
            self._file(os.path.join(WEB, "threshold.html"), "text/html; charset=utf-8")
            return
        if path in ("/component", "/component.html"):
            self._file(os.path.join(WEB, "component.html"), "text/html; charset=utf-8")
            return
        if path in ("/node", "/node.html"):
            self._file(os.path.join(WEB, "node.html"), "text/html; charset=utf-8")
            return
        if path in ("/participant", "/participant.html"):
            self._file(os.path.join(WEB, "participant.html"), "text/html; charset=utf-8")
            return
        if path in ("/orchestrate", "/orchestrate.html"):
            self._file(os.path.join(WEB, "orchestrate.html"), "text/html; charset=utf-8")
            return
        if path in ("/agent", "/agent.html"):
            self._file(os.path.join(WEB, "agent.html"), "text/html; charset=utf-8")
            return
        if path in ("/psi2p", "/psi2p.html"):
            self._file(os.path.join(WEB, "psi2p.html"), "text/html; charset=utf-8")
            return
        if path in ("/psi2p/node", "/psi2p/node.html"):
            self._file(os.path.join(WEB, "psi2p-node.html"), "text/html; charset=utf-8")
            return
        if path == "/api/ccs23/status":
            self._json(200, ccs23_backend.status())
            return
        if path == "/api/ccs23/history":
            self._json(200, ccs23_backend.history())
            return
        if path == "/api/component":
            query = parse_qs(parsed.query)
            version = (query.get("version") or [""])[0] or None
            name = (query.get("name") or [""])[0] or None
            try:
                self._json(200, component.manifest(version, name=name))
            except ValueError as exc:
                self._json(404, {"error": str(exc)})
            return
        if path == "/api/component/versions":
            query = parse_qs(parsed.query)
            name = (query.get("name") or [""])[0] or None
            self._json(200, component.versions(name=name))
            return
        if path == "/api/component/evidence":
            query = parse_qs(parsed.query)
            name = (query.get("name") or [""])[0]
            try:
                self._json(200, component.evidence(name))
            except ValueError as exc:
                self._json(404, {"error": str(exc)})
            return
        if path == "/api/component/package":
            query = parse_qs(parsed.query)
            name = (query.get("name") or [""])[0]
            try:
                filename, body = component.package_zip(name)
            except (ValueError, OSError, RuntimeError) as exc:
                self._json(404, {"error": str(exc)})
                return
            self._download(filename, body, "application/zip")
            return
        if path == "/api/component/registry":
            query = parse_qs(parsed.query)
            self._json(200, component.registry_query(
                (query.get("name") or [""])[0],
                (query.get("version") or [""])[0],
            ))
            return
        if path == "/api/limits":
            self._json(200, limits.limits())
            return
        if path == "/api/psi2p":
            self._json(200, psi2p.info())
            return
        if path == "/api/psi2p/config":
            self._json(200, psi2p.config())
            return
        if path == "/api/psi2p/params":
            query = parse_qs(parsed.query)
            raw_k = (query.get("k") or query.get("threshold") or [""])[0]
            raw_rounds = (query.get("rounds") or [""])[0]
            engine = (query.get("engine") or ["hash"])[0]
            try:
                self._json(200, psi2p.gs_params(
                    int(raw_k),
                    int(raw_rounds) if raw_rounds else None,
                    engine,
                ))
            except (TypeError, ValueError):
                self._json(400, {"error": "k/rounds 必须是整数"})
            except psi2p.Psi2PError as exc:
                self._json(400, {"error": str(exc)})
            return
        if path == "/api/psi2p/probe":
            query = parse_qs(parsed.query)
            try:
                self._json(200, psi2p.probe_node((query.get("role") or [""])[0]))
            except psi2p.Psi2PError as exc:
                self._json(400, {"ok": False, "error": str(exc)})
            return
        if path == "/api/psi2p/staged":
            query = parse_qs(parsed.query)
            try:
                self._json(200, psi2p.staged_remote(
                    (query.get("role") or [""])[0],
                    (query.get("id") or [""])[0],
                ))
            except psi2p.Psi2PError as exc:
                self._json(404, {"error": str(exc)})
            return
        if path == "/api/psi2p/staged/live":
            query = parse_qs(parsed.query)
            raw_age = (query.get("max_age") or ["1800"])[0]
            try:
                max_age = float(raw_age)
            except (TypeError, ValueError):
                max_age = 1800.0
            try:
                self._json(200, psi2p.staged_live(
                    (query.get("role") or [""])[0],
                    max_age,
                ))
            except psi2p.Psi2PError as exc:
                self._json(400, {"ok": False, "error": str(exc), "items": [], "total": 0})
            return
        if path == "/api/psi2p/node/staged":
            if not psi2p.authorized(self.headers):
                self._json(401, {"error": "节点令牌无效"})
                return
            query = parse_qs(parsed.query)
            try:
                self._json(200, psi2p.staged_info((query.get("id") or [""])[0]))
            except psi2p.Psi2PError as exc:
                self._json(404, {"error": str(exc)})
            return
        if path == "/api/psi2p/node/staged/live":
            if not psi2p.authorized(self.headers):
                self._json(401, {"error": "节点令牌无效"})
                return
            query = parse_qs(parsed.query)
            raw_age = (query.get("max_age") or ["1800"])[0]
            try:
                max_age = float(raw_age)
            except (TypeError, ValueError):
                max_age = 1800.0
            try:
                self._json(200, psi2p.list_staged(
                    (query.get("role") or [""])[0],
                    max_age,
                ))
            except psi2p.Psi2PError as exc:
                self._json(400, {"ok": False, "role": (query.get("role") or [""])[0], "items": [], "total": 0, "error": str(exc)})
            return
        if path == "/api/psi2p/node/status":
            if not psi2p.authorized(self.headers):
                self._json(401, {"error": "节点令牌无效"})
                return
            query = parse_qs(parsed.query)
            try:
                self._json(200, psi2p.node_status((query.get("run_id") or [""])[0]))
            except psi2p.Psi2PError as exc:
                self._json(404, {"error": str(exc)})
            return
        if path == "/api/psi2p/node/pubkey":
            try:
                self._json(200, psi2p.upload_public_key())
            except Exception as exc:  # noqa: BLE001 - key setup is environment-specific
                self._json(503, {"error": str(exc)})
            return
        if path == "/api/psi2p/relay/status":
            if not psi2p.authorized(self.headers):
                self._json(401, {"error": "节点令牌无效"})
                return
            query = parse_qs(parsed.query)
            try:
                self._json(200, psi2p.relay_status((query.get("relay_id") or [""])[0]))
            except psi2p.Psi2PError as exc:
                self._json(404, {"error": str(exc)})
            return
        if path == "/api/distributed/status":
            query = parse_qs(parsed.query)
            refresh = (query.get("refresh") or ["0"])[0].lower() in {"1", "true", "yes"}
            self._json(200, distributed.status(force=refresh))
            return
        if path == "/api/distributed/progress":
            self._json(200, distributed.progress())
            return
        if path == "/api/distributed/probe":
            self._json(200, distributed.probe())
            return
        if path == "/api/node/pubkey.pem":
            try:
                material = upload_crypto.agent_public_material()
                self._download("node-pubkey.pem", material["key"].encode("ascii"), "application/x-pem-file")
            except ValueError as exc:
                self._json(503, {"error": str(exc)})
            except Exception as exc:  # noqa: BLE001
                self._json(500, {"error": f"节点公钥不可用：{exc}"})
            return
        if path == "/api/node/pubkey":
            try:
                self._json(200, upload_crypto.agent_public_material())
            except ValueError as exc:
                self._json(503, {"error": str(exc)})
            except Exception as exc:  # noqa: BLE001
                self._json(500, {"error": f"节点公钥不可用：{exc}"})
            return
        if path.startswith("/api/node/"):
            if not node_agent.authorized(self.headers):
                self._json(401, {"error": "节点令牌无效"})
                return
            if path == "/api/node/status":
                self._json(200, node_agent.node_status())
                return
            if path == "/api/node/run":
                query = parse_qs(parsed.query)
                run_id = (query.get("run_id") or [""])[0]
                include_hashes = (query.get("include_hashes") or ["0"])[0].lower() in {"1", "true", "yes"}
                try:
                    self._json(200, node_agent.status(run_id, include_hashes=include_hashes))
                except ValueError as exc:
                    self._json(404, {"error": str(exc)})
                return
            if path == "/api/node/staged":
                query = parse_qs(parsed.query)
                staged_id = (query.get("id") or [""])[0]
                try:
                    if staged_id:
                        self._json(200, node_agent.staged_info(staged_id))
                    else:
                        max_age = (query.get("max_age") or ["300"])[0]
                        self._json(200, {
                            "ok": True,
                            "node": node_agent.NODE_NAME,
                            "staged": node_agent.list_staged(max_age),
                        })
                except ValueError as exc:
                    self._json(404, {"error": str(exc)})
                return
            if path == "/api/node/profile":
                query = parse_qs(parsed.query)
                staged_id = (query.get("id") or [""])[0]
                try:
                    self._json(200, node_agent.profile(staged_id))
                except ValueError as exc:
                    self._json(404, {"error": str(exc)})
                return
            self._json(404, {"error": "未知节点接口"})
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
                "distributed": distributed.status(force=refresh),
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
                "distributed": distributed.config_summary(),
                "distributed_active": bool(distributed.progress().get("active")),
                "active": bool(progress().get("active")) or remote.is_inflight()
                          or bool(distributed.progress().get("active")),
            })
            return
        if path == "/api/version":
            self._json(200, server_info(self.server.demo_host, self.server.demo_port, backend=effective_backend()))
            return
        if path == "/api/agent/audit":
            query = parse_qs(parsed.query)
            limit = (query.get("limit") or ["20"])[0]
            self._json(200, {"runs": agent_demo.history(limit)})
            return
        if path == "/api/agent/staged/live":
            query = parse_qs(parsed.query)
            max_age = (query.get("max_age") or ["300"])[0]
            try:
                self._json(200, distributed.live_staged(max_age))
            except Exception as exc:  # noqa: BLE001
                self._json(500, {"error": f"自动发现上传失败：{exc}"})
            return
        if path == "/api/agent/pubkey":
            try:
                self._json(200, upload_crypto.agent_public_material())
            except ValueError as exc:
                self._json(503, {"error": str(exc)})
            except Exception as exc:  # noqa: BLE001
                self._json(500, {"error": f"公钥不可用：{exc}"})
            return
        if path == "/api/agent/config":
            self._json(200, agent_demo.llm_status())
            return
        if path == "/api/selfcheck":
            self._json(200, selfcheck(self.server.demo_host, self.server.demo_port))
            return
        if path == "/api/progress":
            if distributed.progress().get("active"):
                snapshot = distributed.progress()
            elif remote.is_inflight():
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
            if remote.configured() and not paper_path_local_ready():
                try:
                    self._json(200, remote.proxy_paper_bench())
                except RuntimeError as exc:
                    self._json(200, {"available": False, "error": str(exc)})
            else:
                self._json(200, run_paper_gs())
            return
        if path == "/api/paper-path":
            query = parse_qs(parsed.query)
            run = (query.get("run") or ["0"])[0].lower()
            stage = (query.get("stage") or [""])[0].lower()
            if not stage:
                stage = "gs" if run in {"1", "true", "yes"} else (run if run in {"psi", "fcount"} else "")
            if stage not in {"", "gs", "psi", "fcount", "all"}:
                self._json(400, {"error": "stage must be gs, fcount, psi, or all"})
                return
            try:
                fcount_n = int((query.get("n") or ["0"])[0]) or None
                fcount_rounds = int((query.get("rounds") or ["0"])[0]) or None
                raw_target = (query.get("target") or query.get("k") or [""])[0]
                fcount_target = int(raw_target) if raw_target != "" else None
                raw_max_set = (query.get("max_set") or ["0"])[0]
                fcount_max_set = int(raw_max_set) or None
            except ValueError:
                self._json(400, {"error": "n/rounds/target/max_set must be integers"})
                return
            if remote.configured() and not paper_path_local_ready():
                try:
                    self._json(200, remote.proxy_paper_path(stage=stage, params={
                        "n": fcount_n,
                        "rounds": fcount_rounds,
                        "target": fcount_target,
                        "max_set": fcount_max_set,
                    }))
                except RuntimeError as exc:
                    self._json(200, {"mode": "paper-2party", "stages": [], "error": str(exc)})
            else:
                self._json(200, paper_path_status(
                    run_gs=stage in {"gs", "all"},
                    run_fcount=stage in {"fcount", "all"},
                    run_psi=stage in {"psi", "all"},
                    fcount_n=fcount_n,
                    fcount_rounds=fcount_rounds,
                    fcount_target=fcount_target,
                    fcount_max_set=fcount_max_set,
                ))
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
        if path == "/api/paper-path/run":
            try:
                payload = self._body()
            except RequestError as exc:
                self._json(exc.status, {"error": exc.message})
                return
            stage = str(payload.get("stage", "psi")).lower()
            if stage not in {"gs", "psi", "fcount", "all"}:
                self._json(400, {"error": "stage must be gs, fcount, psi, or all"})
                return
            n = payload.get("n")
            if n is not None:
                try:
                    n = int(n)
                except (TypeError, ValueError):
                    self._json(400, {"error": "n must be an integer"})
                    return
            threads = payload.get("threads")
            if threads is not None:
                try:
                    threads = int(threads)
                except (TypeError, ValueError):
                    self._json(400, {"error": "threads must be an integer"})
                    return
            rounds = payload.get("rounds")
            if rounds is not None:
                try:
                    rounds = int(rounds)
                except (TypeError, ValueError):
                    self._json(400, {"error": "rounds must be an integer"})
                    return
            raw_target = payload.get("target", payload.get("k"))
            target = None
            if raw_target is not None:
                try:
                    target = int(raw_target)
                except (TypeError, ValueError):
                    self._json(400, {"error": "target must be an integer"})
                    return
            max_set = payload.get("max_set")
            if max_set is not None:
                try:
                    max_set = int(max_set)
                except (TypeError, ValueError):
                    self._json(400, {"error": "max_set must be an integer"})
                    return
            if remote.configured() and not paper_path_local_ready():
                try:
                    self._json(200, remote.proxy_paper_path_run(
                        stage=stage, n=n, threads=threads, rounds=rounds,
                        target=target, max_set=max_set))
                except RuntimeError as exc:
                    self._json(200, {"mode": "paper-2party", "stages": [], "error": str(exc)})
            else:
                try:
                    self._json(200, paper_path_status(
                        run_gs=stage in {"gs", "all"},
                        run_fcount=stage in {"fcount", "all"},
                        run_psi=stage in {"psi", "all"},
                        psi_n=n,
                        psi_threads=threads,
                        fcount_n=n,
                        fcount_rounds=rounds,
                        fcount_target=target,
                        fcount_max_set=max_set,
                    ))
                except Exception as exc:  # noqa: BLE001 - surface to the demo UI
                    self._json(500, {"mode": "paper-2party", "stages": [], "error": str(exc)})
            return
        if path == "/api/cancel":
            if distributed.progress().get("active"):
                payload = distributed.cancel()
            elif remote.is_inflight():
                try:
                    payload = remote.proxy_cancel()
                except RuntimeError as exc:
                    payload = {"cancelled": False, "message": str(exc)}
            else:
                payload = cancel()
            self._json(200, payload)
            return
        if path.startswith("/api/psi2p/"):
            if not psi2p.authorized(self.headers):
                self._json(401, {"error": "节点令牌无效"})
                return
            try:
                payload = self._body()
            except RequestError as exc:
                self._json(exc.status, {"error": exc.message})
                return
            try:
                if path == "/api/psi2p/node/gs":
                    self._json(200, psi2p.gs_snapshot(
                        str(payload.get("stage_id", "")),
                        int(payload.get("a") or 0),
                        int(payload.get("b") or 0),
                        int(payload.get("bits") or 0),
                        payload.get("challenges"),
                    ))
                elif path == "/api/psi2p/node/stage":
                    self._json(200, psi2p.stage_upload(payload))
                elif path == "/api/psi2p/node/sample":
                    self._json(200, psi2p.node_sample(payload))
                elif path == "/api/psi2p/node/start":
                    self._json(200, psi2p.start_node_run(payload))
                elif path == "/api/psi2p/node/cancel":
                    self._json(200, psi2p.cancel_node_run(str(payload.get("run_id", ""))))
                elif path == "/api/psi2p/node/discard":
                    self._json(200, psi2p.discard_staged(str(payload.get("stage_id", ""))))
                elif path == "/api/psi2p/relay/start":
                    self._json(200, psi2p.relay_start(payload))
                elif path == "/api/psi2p/relay/stop":
                    self._json(200, psi2p.relay_stop(str(payload.get("relay_id", ""))))
                elif path == "/api/psi2p/run":
                    self._json(200, psi2p.run_distributed(payload))
                elif path == "/api/psi2p/sample":
                    self._json(200, psi2p.stage_pair_samples())
                elif path == "/api/psi2p/selftest":
                    self._json(200, psi2p.selftest(
                        rounds=int(payload.get("rounds") or 8),
                        size=int(payload.get("size") or 100),
                        threads=int(payload.get("threads") or 4),
                    ))
                elif path == "/api/psi2p/cancel":
                    run_id = str(payload.get("run_id", ""))
                    self._json(200, psi2p.cancel_node_run(run_id))
                else:
                    self._json(404, {"error": "未知两方 PSI 接口"})
            except psi2p.Psi2PError as exc:
                self._json(400, {"error": str(exc)})
            except (ValueError, TypeError) as exc:
                self._json(400, {"error": str(exc)})
            except Exception as exc:  # noqa: BLE001
                self._json(500, {"error": f"两方 PSI 接口异常：{exc}"})
            return
        if path == "/api/component/register":
            try:
                payload = self._body()
            except RequestError as exc:
                self._json(exc.status, {"error": exc.message})
                return
            try:
                self._json(200, component.register(payload))
            except ValueError as exc:
                self._json(400, {"error": str(exc)})
            return
        if path == "/api/distributed/probe":
            self._json(200, distributed.probe())
            return
        if path == "/api/distributed/run":
            try:
                payload = self._body(MAX_THREE_PARTY_BODY)
            except RequestError as exc:
                self._json(exc.status, {"error": exc.message})
                return
            try:
                self._json(200, distributed.run(payload))
            except distributed.DistributedError as exc:
                self._json(409 if "已有" in str(exc) else 400, {"error": str(exc)})
            except (ValueError, RuntimeError) as exc:
                self._json(400, {"error": str(exc)})
            except Exception as exc:  # noqa: BLE001 - surface to the demo UI
                self._json(500, {"error": f"分布式控制面异常：{exc}"})
            return
        if path == "/api/distributed/cancel":
            self._json(200, distributed.cancel())
            return
        if path.startswith("/api/node/"):
            if not node_agent.authorized(self.headers):
                self._json(401, {"error": "节点令牌无效"})
                return
            try:
                payload = self._body()
            except RequestError as exc:
                self._json(exc.status, {"error": exc.message})
                return
            try:
                if path == "/api/node/stage":
                    self._json(200, node_agent.stage(payload))
                elif path == "/api/node/start":
                    self._json(200, node_agent.start(payload))
                elif path == "/api/node/cancel":
                    self._json(200, node_agent.cancel(str(payload.get("run_id", ""))))
                elif path == "/api/node/probe":
                    self._json(200, node_agent.probe(payload))
                else:
                    self._json(404, {"error": "未知节点接口"})
            except node_agent.NodeBusy as exc:
                self._json(409, {"error": str(exc)})
            except node_agent.NodeError as exc:
                self._json(503, {"error": str(exc)})
            except (ValueError, RuntimeError) as exc:
                self._json(400, {"error": str(exc)})
            except Exception as exc:  # noqa: BLE001
                self._json(500, {"error": f"节点代理异常：{exc}"})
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
        if path == "/api/agent/sample-upload":
            try:
                payload = self._body()
                self._json(200, agent_samples.stage_bundled_samples(str(payload.get("dataset") or "small")))
            except RequestError as exc:
                self._json(exc.status, {"error": exc.message})
            except (ValueError, RuntimeError) as exc:
                self._json(400, {"error": str(exc)})
            except Exception as exc:  # noqa: BLE001
                self._json(500, {"error": f"内置样例上传失败：{exc}"})
            return
        if path == "/api/agent/staged":
            try:
                payload = self._body()
                self._json(200, distributed.inspect_staged(
                    payload.get("role"),
                    str(payload.get("id", "")),
                ))
            except RequestError as exc:
                self._json(exc.status, {"error": exc.message})
            except distributed.DistributedError as exc:
                self._json(400, {"error": str(exc)})
            except (ValueError, RuntimeError) as exc:
                self._json(400, {"error": str(exc)})
            except Exception as exc:  # noqa: BLE001
                self._json(500, {"error": f"暂存核对失败：{exc}"})
            return
        if path in {"/api/agent/run", "/api/agent/revoke", "/api/agent/contrast"}:
            try:
                payload = self._body()
                if path == "/api/agent/run":
                    result = agent_demo.run_agent(payload, _execute_psi, distributed.profiles)
                elif path == "/api/agent/contrast":
                    result = agent_demo.contrast(payload)
                else:
                    result = agent_demo.revoke(str(payload.get("run_id", "")))
                self._json(200, result)
            except RequestError as exc:
                self._json(exc.status, {"error": exc.message})
            except ValueError as exc:
                self._json(400, {"error": str(exc)})
            except Exception as exc:  # noqa: BLE001 - surface a short demo error
                self._json(500, {"error": f"Agent 运行失败：{exc}"})
            return
        if path != "/api/run":
            self._json(404, {"error": "未知接口"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length > MAX_THREE_PARTY_BODY:
                self._json(413, {"error": "请求体过大（上限 112 MiB）"})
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
            result = _execute_psi(payload)
            self._json(200, result)
        except json.JSONDecodeError:
            self._json(400, {"error": "请求体不是合法 JSON"})
        except Exception as exc:  # noqa: BLE001 - surface the message to the demo UI
            self._json(400, {"error": str(exc)})


class DemoServer(ThreadingHTTPServer):
    """Threaded server that remembers the bind address for diagnostics."""

    daemon_threads = True
    # On Windows SO_REUSEADDR lets several stale consoles bind the same port and
    # silently serve old code.  Refuse a second bind instead.
    allow_reuse_address = os.name != "nt"

    def __init__(self, address, handler, demo_host: str, demo_port: int):
        super().__init__(address, handler)
        self.demo_host = demo_host
        self.demo_port = demo_port


def _tls_material(cert: str, key: str) -> tuple[str, str]:
    """Explicit --tls-cert/--tls-key wins; otherwise reuse the node identity."""
    if cert and key and os.path.isfile(cert) and os.path.isfile(key):
        return cert, key
    info = psi2p.tls_info()
    if info.get("enabled") and info.get("cert") and info.get("key"):
        return str(info["cert"]), str(info["key"])
    return "", ""


def _wrap_tls(server: ThreadingHTTPServer, cert: str, key: str) -> None:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    if hasattr(ssl, "TLSVersion"):
        context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(cert, key)
    server.socket = context.wrap_socket(server.socket, server_side=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--tls-port", type=int,
                        default=int(os.environ.get("PSI_TLS_PORT", "0") or 0))
    parser.add_argument("--tls-cert", default=os.environ.get("PSI_TLS_CERT", ""))
    parser.add_argument("--tls-key", default=os.environ.get("PSI_TLS_KEY", ""))
    args = parser.parse_args()
    try:
        lock_path = acquire_port_lock()
    except RuntimeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr, flush=True)
        raise SystemExit(1) from None
    try:
        httpd = DemoServer((args.host, args.port), Handler, args.host, args.port)
    except OSError as exc:
        print(
            f"ERROR: 端口 {args.host}:{args.port} 已被占用（{exc}）；请先关闭旧的 demo 进程再启动。",
            file=sys.stderr,
            flush=True,
        )
        raise SystemExit(1) from None
    tls_httpd = None
    if args.tls_port and args.tls_port != args.port:
        cert, key = _tls_material(args.tls_cert, args.tls_key)
        if cert and key:
            try:
                tls_httpd = DemoServer((args.host, args.tls_port), Handler, args.host, args.tls_port)
                _wrap_tls(tls_httpd, cert, key)
                print(f"tls: https://{args.host}:{args.tls_port} cert={cert}", flush=True)
            except OSError as exc:
                tls_httpd = None
                print(f"tls: cannot listen on {args.tls_port}: {exc}", file=sys.stderr, flush=True)
        else:
            print("tls: PSI_TLS_PORT set but no certificate is available", file=sys.stderr, flush=True)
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
    if tls_httpd is not None:
        threading.Thread(target=tls_httpd.serve_forever, daemon=True).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nbye", flush=True)


if __name__ == "__main__":
    main()

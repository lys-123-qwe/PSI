"""Blind TCP relay for the two-party PSI demo.

The relay only forwards bytes between Bob and Alice.  It does not parse,
decode, log, or persist payloads; it exposes byte counters so the demo can
show that the relay carried protocol traffic rather than plaintext sets.

This is a transport adapter, not a cryptographic protocol.  The PSI messages
are produced by the unmodified BlazingFastPSI ``alice`` binary.
"""

from __future__ import annotations

import selectors
import socket
import threading
import time
from typing import Any


class TcpRelay:
    def __init__(self, listen_host: str, listen_port: int,
                 target_host: str, target_port: int) -> None:
        self.listen_host = listen_host
        self.listen_port = int(listen_port)
        self.target_host = target_host
        self.target_port = int(target_port)
        self._stop = threading.Event()
        self._lock = threading.RLock()
        self._listen: socket.socket | None = None
        self._pairs: dict[socket.socket, socket.socket] = {}
        self._thread: threading.Thread | None = None
        self._started_at = 0.0
        self._connections = 0
        self._active = 0
        self._errors = 0
        self._up = 0
        self._down = 0

    @property
    def port(self) -> int:
        return self.listen_port

    def start(self) -> None:
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind((self.listen_host, self.listen_port))
        listener.listen(16)
        self._listen = listener
        self.listen_port = int(listener.getsockname()[1])
        self._started_at = time.time()
        self._thread = threading.Thread(target=self._accept_loop, name="psi2p-relay", daemon=True)
        self._thread.start()

    def _accept_loop(self) -> None:
        assert self._listen is not None
        while not self._stop.is_set():
            try:
                client, _addr = self._listen.accept()
            except OSError:
                break
            threading.Thread(target=self._handle, args=(client,), daemon=True).start()

    def _handle(self, client: socket.socket) -> None:
        upstream: socket.socket | None = None
        try:
            upstream = socket.create_connection((self.target_host, self.target_port), timeout=10)
            upstream.settimeout(None)
            client.settimeout(None)
            with self._lock:
                self._connections += 1
                self._active += 1
                self._pairs[client] = upstream
                self._pairs[upstream] = client
            self._pipe(client, upstream)
        except OSError:
            with self._lock:
                self._errors += 1
        finally:
            with self._lock:
                for sock in (client, upstream):
                    if sock is None:
                        continue
                    try:
                        self._pairs.pop(sock, None)
                    except KeyError:
                        pass
                if upstream is not None:
                    self._active = max(0, self._active - 1)
            for sock in (client, upstream):
                if sock is None:
                    continue
                try:
                    sock.close()
                except OSError:
                    pass

    def _pipe(self, client: socket.socket, upstream: socket.socket) -> None:
        selector = selectors.DefaultSelector()
        selector.register(client, selectors.EVENT_READ, "up")
        selector.register(upstream, selectors.EVENT_READ, "down")
        try:
            while not self._stop.is_set():
                events = selector.select(timeout=0.5)
                if not events:
                    continue
                for key, _mask in events:
                    source = key.fileobj
                    data = source.recv(65536)
                    if not data:
                        return
                    if key.data == "up":
                        upstream.sendall(data)
                        with self._lock:
                            self._up += len(data)
                    else:
                        client.sendall(data)
                        with self._lock:
                            self._down += len(data)
        finally:
            try:
                selector.close()
            except OSError:
                pass

    def stats(self) -> dict[str, Any]:
        with self._lock:
            return {
                "listen_host": self.listen_host,
                "listen_port": self.listen_port,
                "target_host": self.target_host,
                "target_port": self.target_port,
                "connections": self._connections,
                "active": self._active,
                "errors": self._errors,
                "bytes_client_to_target": self._up,
                "bytes_target_to_client": self._down,
                "bytes_forwarded": self._up + self._down,
                "started_at": self._started_at,
                "uptime_s": round(max(0.0, time.time() - self._started_at), 3) if self._started_at else 0.0,
                "payload_logged": False,
                "plaintext_inspected": False,
                "note": "只转发 TCP 字节流并计数，不解析、不记录内容。",
            }

    def stop(self) -> None:
        self._stop.set()
        if self._listen is not None:
            # close() alone does not wake a thread blocked in accept(); the
            # kernel keeps the listening socket (and the port) alive until the
            # blocked call returns.  shutdown() forces that wake-up.
            try:
                self._listen.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                self._listen.close()
            except OSError:
                pass
            self._listen = None
        with self._lock:
            sockets = list(self._pairs.keys())
        for sock in sockets:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass

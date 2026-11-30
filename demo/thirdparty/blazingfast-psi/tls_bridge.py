"""TLS bridge for the two-party PSI transport.

The upstream BlazingFastPSI ``alice`` binary only speaks plain TCP.  This
adapter puts a TLS channel with a pinned peer certificate underneath it
without touching the protocol code:

* Alice: peer --TLS--> [bridge] --loopback TCP--> psi binary (listening)
* Bob:   psi binary --loopback TCP--> [bridge] --TLS--> peer

Scope: TLS protects confidentiality, integrity and server authentication of
the transport.  The PSI messages themselves are already cryptographic; this is
defence in depth so a relay or a network sniff cannot read or silently alter
the protocol bytes.
"""

from __future__ import annotations

import hashlib
import selectors
import socket
import ssl
import threading
import time

# OpenSSL X509_V_FLAG_NO_CHECK_TIME.  The peer identity is decided by the
# SHA-256 certificate pin fetched at run time, so lab VM clock drift must not
# break the handshake.  Signature/chain checks remain enabled.
_NO_CHECK_TIME = 0x200000


class TlsBridge:
    def __init__(
        self,
        mode: str,
        listen_host: str = "127.0.0.1",
        port: int = 0,
        target_host: str = "127.0.0.1",
        target_port: int = 0,
        certfile: str = "",
        keyfile: str = "",
        cafile: str = "",
        pin_sha256: str = "",
        connect_timeout: float = 25.0,
    ) -> None:
        if mode not in {"server", "client"}:
            raise ValueError("mode must be server or client")
        self.mode = mode
        self.listen_host = listen_host
        self.port = int(port)
        self.target_host = target_host
        self.target_port = int(target_port)
        self.certfile = certfile
        self.keyfile = keyfile
        self.cafile = cafile
        self.pin_sha256 = str(pin_sha256 or "").lower()
        self.connect_timeout = connect_timeout

        self._stop = threading.Event()
        self._listener = None
        self._thread = None
        self._lock = threading.RLock()
        self._handler_lock = threading.Lock()
        self._handlers: set[threading.Thread] = set()
        self.connections = 0
        self.errors = 0
        self.error = ""
        self.tls_version = ""
        self.cipher = ""
        self.peer_digest = ""
        self.client_auth = False

    def start(self) -> "TlsBridge":
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((self.listen_host, self.port))
        sock.listen(16)
        self._listener = sock
        self.port = int(sock.getsockname()[1])
        self._thread = threading.Thread(target=self._accept_loop, name=f"psi2p-tls-{self.mode}", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._listener is not None:
            try:
                self._listener.close()
            except OSError:
                pass

    def wait_idle(self, timeout: float = 30.0) -> bool:
        """Wait until every active tunnel has drained and closed."""
        deadline = time.time() + max(0.0, timeout)
        while time.time() < deadline:
            with self._handler_lock:
                if not self._handlers:
                    return True
            time.sleep(0.05)
        with self._handler_lock:
            return not self._handlers

    def stats(self) -> dict:
        with self._lock:
            return {
                "mode": self.mode,
                "listen_port": self.port,
                "connections": self.connections,
                "errors": self.errors,
                "tls_version": self.tls_version,
                "cipher": self.cipher,
                "peer_cert_sha256": self.peer_digest,
                "pin_sha256": self.pin_sha256,
                "client_auth": bool(self.client_auth),
                "mutual": bool(self.mode == "server" and self.client_auth),
                "cert_time_checked": False,
                "error": self.error,
            }

    def _server_context(self) -> ssl.SSLContext:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(self.certfile, self.keyfile)
        if self.cafile:
            ctx.load_verify_locations(cafile=self.cafile)
            ctx.verify_mode = ssl.CERT_REQUIRED
            ctx.verify_flags |= _NO_CHECK_TIME
            self.client_auth = True
        return ctx

    def _client_context(self) -> ssl.SSLContext:
        ctx = ssl.create_default_context(ssl.Purpose.SERVER_AUTH, cafile=self.cafile or None)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_REQUIRED
        ctx.verify_flags |= _NO_CHECK_TIME
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        if self.certfile and self.keyfile:
            ctx.load_cert_chain(self.certfile, self.keyfile)
        return ctx

    def _accept_loop(self) -> None:
        server_ctx = self._server_context() if self.mode == "server" else None
        while not self._stop.is_set():
            try:
                conn, _addr = self._listener.accept()
            except OSError:
                break
            threading.Thread(
                target=self._handle,
                args=(conn, server_ctx),
                name="psi2p-tls-conn",
                daemon=True,
            ).start()

    def _handle(self, conn: socket.socket, server_ctx) -> None:
        me = threading.current_thread()
        with self._handler_lock:
            self._handlers.add(me)
        with self._lock:
            self.connections += 1
        try:
            if self.mode == "server":
                conn.settimeout(20.0)
                tls = server_ctx.wrap_socket(conn, server_side=True)
                tls.settimeout(None)
                self._record(tls)
                target = self._dial_target()
                self._pump(tls, target)
            else:
                target = self._dial_peer()
                self._record(target)
                self._pump(conn, target)
        except Exception as exc:  # noqa: BLE001 - report into the run payload
            with self._lock:
                self.errors += 1
                self.error = f"{type(exc).__name__}: {exc}"
            try:
                conn.close()
            except OSError:
                pass
        finally:
            with self._handler_lock:
                self._handlers.discard(me)

    def _record(self, tls: ssl.SSLSocket) -> None:
        with self._lock:
            self.tls_version = tls.version() or ""
            cipher = tls.cipher()
            self.cipher = cipher[0] if cipher else ""
            der = tls.getpeercert(binary_form=True) or b""
            if not der:
                if self.pin_sha256:
                    raise ssl.SSLError("peer did not present a certificate")
                return
            digest = hashlib.sha256(der).hexdigest()
            self.peer_digest = digest
            if self.pin_sha256 and digest != self.pin_sha256:
                raise ssl.SSLError(f"peer certificate pin mismatch: {digest} != {self.pin_sha256}")

    def _dial_target(self) -> socket.socket:
        deadline = time.time() + self.connect_timeout
        last = None
        while time.time() < deadline and not self._stop.is_set():
            try:
                sock = socket.create_connection((self.target_host, self.target_port), timeout=5)
                sock.settimeout(None)
                return sock
            except OSError as exc:
                last = exc
                time.sleep(0.2)
        raise OSError(f"cannot reach local PSI binary at {self.target_host}:{self.target_port}: {last}")

    def _dial_peer(self) -> ssl.SSLSocket:
        ctx = self._client_context()
        deadline = time.time() + self.connect_timeout
        last = None
        while time.time() < deadline and not self._stop.is_set():
            raw = None
            try:
                raw = socket.create_connection((self.target_host, self.target_port), timeout=5)
                raw.settimeout(20.0)
                tls = ctx.wrap_socket(raw, server_hostname=self.target_host)
                tls.settimeout(None)
                return tls
            except (OSError, ssl.SSLError) as exc:
                last = exc
                if raw is not None:
                    try:
                        raw.close()
                    except OSError:
                        pass
                time.sleep(0.2)
        raise OSError(f"TLS connect to {self.target_host}:{self.target_port} failed: {last}")

    def _pump(self, left: socket.socket, right: socket.socket) -> None:
        selector = selectors.DefaultSelector()
        selector.register(left, selectors.EVENT_READ, right)
        selector.register(right, selectors.EVENT_READ, left)
        open_count = 2
        try:
            while open_count > 0 and not self._stop.is_set():
                for key, _mask in selector.select(timeout=0.5):
                    src = key.fileobj
                    dst = key.data
                    try:
                        chunk = src.recv(65536)
                    except (OSError, ssl.SSLError):
                        chunk = b""
                    if not chunk:
                        try:
                            selector.unregister(src)
                        except KeyError:
                            pass
                        open_count -= 1
                        try:
                            dst.shutdown(socket.SHUT_WR)
                        except OSError:
                            pass
                        continue
                    try:
                        dst.sendall(chunk)
                    except OSError:
                        return
        finally:
            selector.close()
            for sock in (left, right):
                try:
                    sock.close()
                except OSError:
                    pass

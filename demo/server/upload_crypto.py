"""Application-layer envelope encryption for browser uploads.

The transport is already HTTPS, but the demo also seals each upload before it
leaves the browser:

* the browser generates a random 64-byte secret, split into an AES-256 key and
  an HMAC-SHA256 key;
* the payload is encrypted with AES-256-CTR and authenticated with
  HMAC-SHA256 (encrypt-then-MAC);
* the two keys are wrapped with the node's RSA-OAEP public key.

Only the node's OpenSSL binary is required.  This matters because the lab
servers carry old, partially broken Python crypto packages; OpenSSL 1.1.1 is
already present and is used for the existing TLS certificates.

The control plane never sees the ciphertext or the keys.  The node decrypts in
memory to build the PSI input, but only the 32-bit hashes are written to the
staging file.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
from typing import Any

ALG = "RSA-OAEP-256+A256CTR+HMAC-SHA256"
VERSION = 1
ALG_V2 = "RSA-OAEP-256+SHA256CTR+HMAC-SHA256"
VERSION_V2 = 2
KEY_BITS = 2048
KEY_MATERIAL = 64
MAX_SKEW = float(os.environ.get("PSI2P_ENVELOPE_MAX_SKEW", "3600"))
_NONCE_RE = re.compile(r"^[0-9a-f]{16,64}$")


def _find_openssl() -> str:
    candidates = []
    explicit = os.environ.get("PSI_OPENSSL", "").strip()
    if explicit:
        candidates.append(explicit)
    found = shutil.which("openssl")
    if found:
        candidates.append(found)
    program_files = os.environ.get("ProgramFiles", r"C:\Program Files")
    program_files_x86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    candidates.extend([
        r"C:\Program Files\Git\usr\bin\openssl.exe",
        r"C:\Program Files\Git\mingw64\bin\openssl.exe",
        r"C:\Program Files (x86)\Git\usr\bin\openssl.exe",
        r"C:\Program Files\OpenSSL-Win64\bin\openssl.exe",
        os.path.join(program_files, "Git", "usr", "bin", "openssl.exe"),
        os.path.join(program_files, "Git", "mingw64", "bin", "openssl.exe"),
        os.path.join(program_files_x86, "Git", "usr", "bin", "openssl.exe"),
        os.path.join(program_files, "OpenSSL-Win64", "bin", "openssl.exe"),
        "/usr/bin/openssl",
        "/usr/local/bin/openssl",
    ])
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    return ""


_OPENSSL = _find_openssl()

_LOCK = threading.Lock()
_KEY_CACHE: dict[str, Any] = {}
_SEEN: dict[str, float] = {}


def _env(name: str, fallback: str = "") -> str:
    return os.environ.get(name, fallback).strip()


def require_envelope() -> bool:
    raw = _env("PSI2P_REQUIRE_ENVELOPE", "1").lower()
    return raw not in {"0", "false", "off", "no"}


def _state_dir() -> str:
    path = _env("PSI2P_UPLOAD_KEY_DIR") or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "state", "upload")
    os.makedirs(path, mode=0o700, exist_ok=True)
    if os.name == "posix":
        try:
            os.chmod(path, 0o700)
        except OSError:
            pass
    return path


def _key_paths() -> tuple[str, str]:
    base = _state_dir()
    return os.path.join(base, "upload.key"), os.path.join(base, "upload.pem")


def _run(args: list[str], data: bytes | None = None, timeout: float = 60.0) -> bytes:
    if not _OPENSSL:
        raise ValueError("节点缺少 openssl，无法启用上传信封加密")
    proc = subprocess.run(
        args, input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        timeout=timeout, check=False)
    if proc.returncode != 0:
        detail = proc.stderr.decode("utf-8", "replace").strip().splitlines()
        raise ValueError("openssl 失败：%s" % (detail[-1] if detail else proc.returncode))
    return proc.stdout


def _oaep_args() -> list[str]:
    return [
        "-pkeyopt", "rsa_padding_mode:oaep",
        "-pkeyopt", "rsa_oaep_md:sha256",
        "-pkeyopt", "rsa_mgf1_md:sha256",
    ]


def _ensure_key() -> dict[str, Any]:
    if not _OPENSSL:
        raise ValueError("节点缺少 openssl，无法启用上传信封加密")
    with _LOCK:
        if _KEY_CACHE:
            return _KEY_CACHE
        key_path, public_path = _key_paths()
        if not (os.path.isfile(key_path) and os.path.isfile(public_path)):
            old_umask = None
            if os.name == "posix":
                old_umask = os.umask(0o077)
            try:
                _run([_OPENSSL, "genpkey", "-algorithm", "RSA",
                      "-pkeyopt", "rsa_keygen_bits:%d" % KEY_BITS,
                      "-out", key_path], timeout=120)
                _run([_OPENSSL, "pkey", "-in", key_path, "-pubout",
                      "-out", public_path])
            finally:
                if old_umask is not None:
                    os.umask(old_umask)
            if os.name == "posix":
                try:
                    os.chmod(key_path, 0o600)
                    os.chmod(public_path, 0o644)
                except OSError:
                    pass
        with open(public_path, "r", encoding="ascii", errors="replace") as handle:
            public_pem = handle.read()
        der = _run([_OPENSSL, "pkey", "-pubin", "-in", public_path, "-outform", "DER"])
        _KEY_CACHE.clear()
        _KEY_CACHE.update({
            "key_path": key_path,
            "public_path": public_path,
            "public_pem": public_pem,
            "fingerprint": hashlib.sha256(der).hexdigest(),
        })
        return _KEY_CACHE


def public_material() -> dict[str, Any]:
    """Public half of the upload key, fetched by the browser over HTTPS."""
    info = _ensure_key()
    return {
        "ok": True,
        "enabled": True,
        "version": VERSION,
        "alg": ALG,
        "key": info["public_pem"],
        "fingerprint": info["fingerprint"],
        "key_size": KEY_BITS,
        "note": "浏览器用这把公钥封装 AES/HMAC 密钥；私钥只保存在节点本地。",
    }


def agent_public_material() -> dict[str, Any]:
    """Public material for the Agent page envelope (v2 or HTTPS v1)."""
    info = _ensure_key()
    return {
        "ok": True,
        "enabled": True,
        "version": VERSION_V2,
        "accepts": [VERSION, VERSION_V2],
        "alg": ALG_V2,
        "fallback_alg": ALG,
        "key": info["public_pem"],
        "fingerprint": info["fingerprint"],
        "key_size": KEY_BITS,
        "note": "页面只上传密文；节点解密后只保留 32-hex 标签哈希做门限计数，不落盘、不回显。",
    }


def describe() -> dict[str, Any]:
    enabled = bool(_OPENSSL)
    data: dict[str, Any] = {
        "enabled": enabled,
        "required": require_envelope(),
        "version": VERSION,
        "alg": ALG,
        "key_size": KEY_BITS,
    }
    if enabled:
        try:
            data["fingerprint"] = _ensure_key()["fingerprint"]
        except Exception as exc:  # noqa: BLE001
            data["enabled"] = False
            data["reason"] = str(exc)
    else:
        data["reason"] = "未找到 openssl"
    return data


def _b64decode(value: Any, field: str) -> bytes:
    if not isinstance(value, str) or not value:
        raise ValueError("信封字段 %s 缺失" % field)
    try:
        return base64.b64decode(value.encode("ascii"), validate=True)
    except Exception:
        raise ValueError("信封字段 %s 不是合法 base64" % field) from None


def _prune_seen(now: float) -> None:
    if len(_SEEN) > 4096:
        for nonce in [key for key, stamp in _SEEN.items() if now - stamp > MAX_SKEW * 2]:
            _SEEN.pop(nonce, None)


def open_envelope(envelope: Any, role: str) -> str:
    """Decrypt one browser envelope, binding it to the upload role."""
    if not isinstance(envelope, dict):
        raise ValueError("缺少加密信封")
    if int(envelope.get("v") or 0) != VERSION:
        raise ValueError("不支持的加密信封版本")
    if str(envelope.get("alg") or "") != ALG:
        raise ValueError("不支持的加密算法：%s" % envelope.get("alg"))
    try:
        ts = int(envelope.get("ts") or 0)
    except (TypeError, ValueError):
        raise ValueError("信封时间戳不合法") from None
    now = time.time()
    if abs(now - ts) > MAX_SKEW:
        raise ValueError("信封时间戳超出允许范围，请检查浏览器与节点时钟")
    nonce = str(envelope.get("nonce") or "")
    if not _NONCE_RE.match(nonce):
        raise ValueError("信封 nonce 不合法")
    with _LOCK:
        _prune_seen(now)
        if nonce in _SEEN:
            raise ValueError("该信封已使用过，拒绝重放")
    aad_text = "psi2p-v1|%s|%d|%s" % (role, ts, nonce)
    aad = aad_text.encode("ascii")
    if str(envelope.get("aad") or "") not in ("", aad_text):
        raise ValueError("信封 AAD 与角色/时间戳不一致")
    wrapped = _b64decode(envelope.get("key"), "key")
    iv = _b64decode(envelope.get("iv"), "iv")
    ciphertext = _b64decode(envelope.get("ct"), "ct")
    mac = _b64decode(envelope.get("mac"), "mac")
    if len(iv) != 16:
        raise ValueError("信封 IV 必须是 16 字节")
    if len(mac) != 32:
        raise ValueError("信封 MAC 必须是 32 字节")
    info = _ensure_key()
    with tempfile.TemporaryDirectory(prefix="psi2p-open-") as tmp:
        wrapped_path = os.path.join(tmp, "wrapped.bin")
        with open(wrapped_path, "wb") as handle:
            handle.write(wrapped)
        material = _run([_OPENSSL, "pkeyutl", "-decrypt", "-inkey", info["key_path"],
                         "-in", wrapped_path] + _oaep_args())
    if len(material) != KEY_MATERIAL:
        raise ValueError("信封密钥长度不正确")
    aes_key, mac_key = material[:32], material[32:]
    expected = hmac.new(mac_key, aad + iv + ciphertext, hashlib.sha256).digest()
    if not hmac.compare_digest(expected, mac):
        raise ValueError("信封完整性校验失败：密文被篡改或角色不匹配")
    with tempfile.TemporaryDirectory(prefix="psi2p-open-") as tmp:
        ct_path = os.path.join(tmp, "cipher.bin")
        with open(ct_path, "wb") as handle:
            handle.write(ciphertext)
        plaintext = _run([_OPENSSL, "enc", "-d", "-aes-256-ctr",
                          "-K", aes_key.hex(), "-iv", iv.hex(), "-in", ct_path])
    with _LOCK:
        _SEEN[nonce] = now
    try:
        return plaintext.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError("信封正文不是 UTF-8 文本") from None


def seal(public_pem: str, text: str, role: str) -> dict[str, Any]:
    """Test-client helper: produce the same envelope a browser would."""
    if not _OPENSSL:
        raise ValueError("测试端缺少 openssl")
    material = os.urandom(KEY_MATERIAL)
    aes_key, mac_key = material[:32], material[32:]
    iv = os.urandom(16)
    nonce = secrets.token_hex(16)
    ts = int(time.time())
    aad_text = "psi2p-v1|%s|%d|%s" % (role, ts, nonce)
    aad = aad_text.encode("ascii")
    with tempfile.TemporaryDirectory(prefix="psi2p-seal-") as tmp:
        plain_path = os.path.join(tmp, "plain.txt")
        with open(plain_path, "wb") as handle:
            handle.write(str(text).encode("utf-8"))
        ciphertext = _run([_OPENSSL, "enc", "-aes-256-ctr",
                           "-K", aes_key.hex(), "-iv", iv.hex(), "-in", plain_path])
    mac = hmac.new(mac_key, aad + iv + ciphertext, hashlib.sha256).digest()
    with tempfile.TemporaryDirectory(prefix="psi2p-pub-") as tmp:
        pub_path = os.path.join(tmp, "public.pem")
        with open(pub_path, "w", encoding="ascii") as handle:
            handle.write(str(public_pem))
        material_path = os.path.join(tmp, "material.bin")
        with open(material_path, "wb") as handle:
            handle.write(material)
        wrapped = _run([_OPENSSL, "pkeyutl", "-encrypt", "-pubin", "-inkey", pub_path,
                        "-in", material_path] + _oaep_args())
    return {
        "v": VERSION,
        "alg": ALG,
        "key": base64.b64encode(wrapped).decode("ascii"),
        "iv": base64.b64encode(iv).decode("ascii"),
        "ct": base64.b64encode(ciphertext).decode("ascii"),
        "mac": base64.b64encode(mac).decode("ascii"),
        "ts": ts,
        "nonce": nonce,
        "aad": aad_text,
    }


def _unwrap_material(wrapped: bytes) -> bytes:
    info = _ensure_key()
    with tempfile.TemporaryDirectory(prefix="psi2p-open-") as tmp:
        wrapped_path = os.path.join(tmp, "wrapped.bin")
        with open(wrapped_path, "wb") as handle:
            handle.write(wrapped)
        material = _run([_OPENSSL, "pkeyutl", "-decrypt", "-inkey", info["key_path"],
                         "-in", wrapped_path] + _oaep_args())
    if len(material) != KEY_MATERIAL:
        raise ValueError("信封密钥长度不正确")
    return material


def _sha256_ctr(key: bytes, iv: bytes, data: bytes) -> bytes:
    """SHA-256-CTR used by the pure-JS Agent fallback (no WebCrypto)."""
    out = bytearray(len(data))
    for offset in range(0, len(data), 32):
        counter = (offset // 32).to_bytes(4, "big")
        block = hashlib.sha256(key + iv + counter).digest()
        chunk = data[offset:offset + 32]
        for index, value in enumerate(chunk):
            out[offset + index] = value ^ block[index]
    return bytes(out)


def open_envelope_v2(envelope: Any, role: str) -> str:
    """Decrypt the Agent page envelope (v2, SHA-256-CTR fallback path)."""
    if not isinstance(envelope, dict):
        raise ValueError("缺少加密信封")
    if int(envelope.get("v") or 0) != VERSION_V2:
        raise ValueError("不支持的加密信封版本")
    if str(envelope.get("alg") or "") != ALG_V2:
        raise ValueError("不支持的加密算法：%s" % envelope.get("alg"))
    try:
        ts = int(envelope.get("ts") or 0)
    except (TypeError, ValueError):
        raise ValueError("信封时间戳不合法") from None
    now = time.time()
    if abs(now - ts) > MAX_SKEW:
        raise ValueError("信封时间戳超出允许范围，请检查浏览器与节点时钟")
    nonce = str(envelope.get("nonce") or "")
    if not _NONCE_RE.match(nonce):
        raise ValueError("信封 nonce 不合法")
    with _LOCK:
        _prune_seen(now)
        if nonce in _SEEN:
            raise ValueError("该信封已使用过，拒绝重放")
    aad_text = "agent-v1|%s|%d|%s" % (role, ts, nonce)
    aad = aad_text.encode("ascii")
    if str(envelope.get("aad") or "") != aad_text:
        raise ValueError("信封 AAD 与角色/时间戳不一致")
    wrapped = _b64decode(envelope.get("key"), "key")
    iv = _b64decode(envelope.get("iv"), "iv")
    ciphertext = _b64decode(envelope.get("ct"), "ct")
    mac = _b64decode(envelope.get("mac"), "mac")
    if len(iv) != 16:
        raise ValueError("信封 IV 必须是 16 字节")
    if len(mac) != 32:
        raise ValueError("信封 MAC 必须是 32 字节")
    material = _unwrap_material(wrapped)
    encryption_key, mac_key = material[:32], material[32:]
    expected = hmac.new(mac_key, aad + iv + ciphertext, hashlib.sha256).digest()
    if not hmac.compare_digest(expected, mac):
        raise ValueError("信封完整性校验失败：密文被篡改或角色不匹配")
    plaintext = _sha256_ctr(encryption_key, iv, ciphertext)
    with _LOCK:
        _SEEN[nonce] = now
    try:
        return plaintext.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError("信封正文不是 UTF-8 文本") from None


def open_upload(envelope: Any, role: str) -> str:
    """Accept both HTTPS WebCrypto (v1) and pure-HTTP fallback (v2) envelopes."""
    try:
        version = int((envelope or {}).get("v") or 0) if isinstance(envelope, dict) else 0
    except (TypeError, ValueError):
        version = 0
    if version == VERSION:
        return open_envelope(envelope, role)
    if version == VERSION_V2:
        return open_envelope_v2(envelope, role)
    raise ValueError("不支持的加密信封版本")


def seal_v2(public_pem: str, text: str, role: str) -> dict[str, Any]:
    """Test-client helper matching demo/web/agent-envelope.js."""
    if not _OPENSSL:
        raise ValueError("测试端缺少 openssl")
    material = os.urandom(KEY_MATERIAL)
    encryption_key, mac_key = material[:32], material[32:]
    iv = os.urandom(16)
    nonce = secrets.token_hex(16)
    ts = int(time.time())
    aad_text = "agent-v1|%s|%d|%s" % (role, ts, nonce)
    aad = aad_text.encode("ascii")
    ciphertext = _sha256_ctr(encryption_key, iv, str(text).encode("utf-8"))
    mac = hmac.new(mac_key, aad + iv + ciphertext, hashlib.sha256).digest()
    with tempfile.TemporaryDirectory(prefix="psi2p-pub-") as tmp:
        pub_path = os.path.join(tmp, "public.pem")
        with open(pub_path, "w", encoding="ascii") as handle:
            handle.write(str(public_pem))
        material_path = os.path.join(tmp, "material.bin")
        with open(material_path, "wb") as handle:
            handle.write(material)
        wrapped = _run([_OPENSSL, "pkeyutl", "-encrypt", "-pubin", "-inkey", pub_path,
                        "-in", material_path] + _oaep_args())
    return {
        "v": VERSION_V2,
        "alg": ALG_V2,
        "key": base64.b64encode(wrapped).decode("ascii"),
        "iv": base64.b64encode(iv).decode("ascii"),
        "ct": base64.b64encode(ciphertext).decode("ascii"),
        "mac": base64.b64encode(mac).decode("ascii"),
        "ts": ts,
        "nonce": nonce,
        "aad": aad_text,
    }

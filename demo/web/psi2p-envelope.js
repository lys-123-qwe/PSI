/* Browser-side envelope encryption for PSI uploads.
 *
 * The page must be opened over HTTPS (a secure context) so WebCrypto is
 * available.  The AES key only exists in this tab; the node receives the
 * wrapped key and the AES-CTR/HMAC ciphertext.
 */
(() => {
  "use strict";

  const ALG = "RSA-OAEP-256+A256CTR+HMAC-SHA256";
  const VERSION = 1;
  const encoder = new TextEncoder();

  function toB64(buffer) {
    const bytes = new Uint8Array(buffer);
    let binary = "";
    const chunk = 0x8000;
    for (let index = 0; index < bytes.length; index += chunk) {
      binary += String.fromCharCode.apply(null, bytes.subarray(index, index + chunk));
    }
    return btoa(binary);
  }

  function pemToBytes(pem) {
    const body = String(pem || "")
      .replace(/-----BEGIN PUBLIC KEY-----/g, "")
      .replace(/-----END PUBLIC KEY-----/g, "")
      .replace(/\s+/g, "");
    if (!body) throw new Error("节点公钥为空");
    const binary = atob(body);
    const bytes = new Uint8Array(binary.length);
    for (let index = 0; index < binary.length; index += 1) bytes[index] = binary.charCodeAt(index);
    return bytes;
  }

  function hex(bytes) {
    return Array.from(bytes, (value) => value.toString(16).padStart(2, "0")).join("");
  }

  function concat(parts) {
    const total = parts.reduce((sum, part) => sum + part.length, 0);
    const out = new Uint8Array(total);
    let offset = 0;
    for (const part of parts) {
      out.set(part, offset);
      offset += part.length;
    }
    return out;
  }

  function ready() {
    return Boolean(window.isSecureContext && window.crypto && window.crypto.subtle);
  }

  async function importKey(publicPem) {
    if (!ready()) throw new Error("浏览器端加密需要 HTTPS 安全上下文（或 localhost）。");
    return window.crypto.subtle.importKey(
      "spki",
      pemToBytes(publicPem),
      { name: "RSA-OAEP", hash: "SHA-256" },
      false,
      ["encrypt"],
    );
  }

  async function seal(text, role, publicPem) {
    const publicKey = await importKey(publicPem);
    const material = window.crypto.getRandomValues(new Uint8Array(64));
    const aesKey = await window.crypto.subtle.importKey(
      "raw", material.slice(0, 32), { name: "AES-CTR" }, false, ["encrypt"]);
    const macKey = await window.crypto.subtle.importKey(
      "raw", material.slice(32, 64), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
    const iv = window.crypto.getRandomValues(new Uint8Array(16));
    const nonceBytes = window.crypto.getRandomValues(new Uint8Array(16));
    const nonce = hex(nonceBytes);
    const ts = Math.floor(Date.now() / 1000);
    const aadText = `psi2p-v1|${role}|${ts}|${nonce}`;
    const aad = encoder.encode(aadText);
    const ciphertext = await window.crypto.subtle.encrypt(
      { name: "AES-CTR", counter: iv, length: 128 },
      aesKey,
      encoder.encode(String(text || "")),
    );
    const mac = await window.crypto.subtle.sign(
      "HMAC", macKey, concat([aad, iv, new Uint8Array(ciphertext)]));
    const wrapped = await window.crypto.subtle.encrypt(
      { name: "RSA-OAEP" }, publicKey, material);
    return {
      v: VERSION,
      alg: ALG,
      key: toB64(wrapped),
      iv: toB64(iv),
      ct: toB64(ciphertext),
      mac: toB64(mac),
      ts,
      nonce,
      aad: aadText,
    };
  }

  window.PsiEnvelope = { ready, seal, ALG };
})();

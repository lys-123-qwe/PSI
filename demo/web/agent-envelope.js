/* Agent upload envelope.
 *
 * Preferred path: reuse PsiEnvelope (RSA-OAEP-256 + AES-256-CTR + HMAC-SHA256)
 * when the page is a secure context.  On plain HTTP lab addresses WebCrypto is
 * unavailable, so fall back to RSA-OAEP-256 + SHA-256-CTR + HMAC-SHA256 using
 * the local sha256.js implementation.  Both paths send only ciphertext; the
 * plaintext never leaves this tab.
 */
(() => {
  "use strict";

  const VERSION = 2;
  const ALG = "RSA-OAEP-256+SHA256CTR+HMAC-SHA256";
  const encoder = new TextEncoder();

  function randomBytes(length) {
    const bytes = new Uint8Array(length);
    window.crypto.getRandomValues(bytes);
    return bytes;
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

  function toB64(bytes) {
    let binary = "";
    const chunk = 0x8000;
    for (let index = 0; index < bytes.length; index += chunk) {
      binary += String.fromCharCode.apply(null, bytes.subarray(index, index + chunk));
    }
    return btoa(binary);
  }

  function toHex(bytes) {
    return Array.from(bytes, (value) => value.toString(16).padStart(2, "0")).join("");
  }

  function hexToBytes(text) {
    const clean = String(text || "");
    const out = new Uint8Array(clean.length / 2);
    for (let index = 0; index < out.length; index += 1) {
      out[index] = parseInt(clean.slice(index * 2, index * 2 + 2), 16);
    }
    return out;
  }

  function sha256(bytes) {
    return hexToBytes(window.sha256BytesHex(bytes));
  }

  function hmacSha256(key, data) {
    let normalized = key;
    if (normalized.length > 64) normalized = sha256(normalized);
    const inner = new Uint8Array(64);
    const outer = new Uint8Array(64);
    for (let index = 0; index < 64; index += 1) {
      const value = normalized[index] || 0;
      inner[index] = value ^ 0x36;
      outer[index] = value ^ 0x5c;
    }
    return sha256(concat([outer, sha256(concat([inner, data]))]));
  }

  function sha256Ctr(key, iv, data) {
    const out = new Uint8Array(data.length);
    for (let offset = 0; offset < data.length; offset += 32) {
      const counter = new Uint8Array(4);
      new DataView(counter.buffer).setUint32(0, Math.floor(offset / 32), false);
      const block = sha256(concat([key, iv, counter]));
      const limit = Math.min(32, data.length - offset);
      for (let index = 0; index < limit; index += 1) {
        out[offset + index] = data[offset + index] ^ block[index];
      }
    }
    return out;
  }

  function pemToDer(pem) {
    const body = String(pem || "")
      .replace(/-----BEGIN PUBLIC KEY-----/g, "")
      .replace(/-----END PUBLIC KEY-----/g, "")
      .replace(/\s+/g, "");
    if (!body) throw new Error("节点公钥为空");
    const binary = atob(body);
    const der = new Uint8Array(binary.length);
    for (let index = 0; index < binary.length; index += 1) der[index] = binary.charCodeAt(index);
    return der;
  }

  function tlv(der, position) {
    const tag = der[position];
    let offset = position + 1;
    let length = der[offset];
    offset += 1;
    if (length & 0x80) {
      const count = length & 0x7f;
      length = 0;
      for (let index = 0; index < count; index += 1) {
        length = (length * 256) + der[offset];
        offset += 1;
      }
    }
    return { tag, start: offset, end: offset + length };
  }

  function bytesToBigInt(bytes) {
    let value = 0n;
    for (const byte of bytes) value = (value << 8n) | BigInt(byte);
    return value;
  }

  function bigIntToBytes(value, length) {
    const out = new Uint8Array(length);
    let current = value;
    for (let index = length - 1; index >= 0; index -= 1) {
      out[index] = Number(current & 255n);
      current >>= 8n;
    }
    return out;
  }

  function parsePublicKey(pem) {
    const der = pemToDer(pem);
    const outer = tlv(der, 0);
    const algorithm = tlv(der, outer.start);
    const bitString = tlv(der, algorithm.end);
    const rsa = tlv(der, bitString.start + 1);
    const modulus = tlv(der, rsa.start);
    const exponent = tlv(der, modulus.end);
    const n = bytesToBigInt(der.slice(modulus.start, modulus.end));
    return {
      n,
      e: bytesToBigInt(der.slice(exponent.start, exponent.end)),
      size: Math.ceil(n.toString(2).length / 8),
    };
  }

  function mgf1(seed, length) {
    const out = new Uint8Array(length);
    let counter = 0;
    for (let offset = 0; offset < length; offset += 32) {
      const counterBytes = new Uint8Array(4);
      new DataView(counterBytes.buffer).setUint32(0, counter, false);
      counter += 1;
      const digest = sha256(concat([seed, counterBytes]));
      out.set(digest.subarray(0, Math.min(32, length - offset)), offset);
    }
    return out;
  }

  function oaepEncode(message, size) {
    const hashLength = 32;
    if (message.length > size - (2 * hashLength) - 2) throw new Error("信封密钥材料过长");
    const labelHash = sha256(new Uint8Array(0));
    const db = new Uint8Array(size - hashLength - 1);
    db.set(labelHash, 0);
    const padding = size - message.length - (2 * hashLength) - 2;
    db[hashLength + padding] = 0x01;
    db.set(message, hashLength + padding + 1);
    const seed = randomBytes(hashLength);
    const dbMask = mgf1(seed, db.length);
    for (let index = 0; index < db.length; index += 1) db[index] ^= dbMask[index];
    const seedMask = mgf1(db, hashLength);
    const maskedSeed = new Uint8Array(hashLength);
    for (let index = 0; index < hashLength; index += 1) maskedSeed[index] = seed[index] ^ seedMask[index];
    return concat([new Uint8Array([0]), maskedSeed, db]);
  }

  function rsaEncrypt(message, key) {
    const encoded = oaepEncode(message, key.size);
    const value = bytesToBigInt(encoded);
    let result = 1n;
    let base = value % key.n;
    let exponent = key.e;
    while (exponent > 0n) {
      if (exponent & 1n) result = (result * base) % key.n;
      base = (base * base) % key.n;
      exponent >>= 1n;
    }
    return bigIntToBytes(result, key.size);
  }

  function sealFallback(text, role, publicPem) {
    const key = parsePublicKey(publicPem);
    const material = randomBytes(64);
    const encryptionKey = material.slice(0, 32);
    const macKey = material.slice(32, 64);
    const iv = randomBytes(16);
    const nonce = toHex(randomBytes(16));
    const ts = Math.floor(Date.now() / 1000);
    const aadText = `agent-v1|${role}|${ts}|${nonce}`;
    const plaintext = encoder.encode(String(text || ""));
    const ciphertext = sha256Ctr(encryptionKey, iv, plaintext);
    const mac = hmacSha256(macKey, concat([encoder.encode(aadText), iv, ciphertext]));
    const wrapped = rsaEncrypt(material, key);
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

  async function seal(text, role, publicPem) {
    if (!window.crypto || !window.crypto.getRandomValues) {
      throw new Error("浏览器不支持安全随机数，无法加密上传");
    }
    if (window.PsiEnvelope && window.PsiEnvelope.ready && window.PsiEnvelope.ready()) {
      const envelope = await window.PsiEnvelope.seal(text, role, publicPem);
      return { ...envelope, transport: "RSA-OAEP-256+AES-256-CTR+HMAC-SHA256" };
    }
    const envelope = sealFallback(text, role, publicPem);
    return { ...envelope, transport: ALG };
  }

  window.AgentEnvelope = { ready: () => Boolean(window.crypto && window.crypto.getRandomValues), seal, ALG };
})();

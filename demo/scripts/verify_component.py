#!/usr/bin/env python3
"""Verify the component page, per-component evidence and adapter packages.

Example::

    python demo/scripts/verify_component.py --control http://127.0.0.1:8787
"""

from __future__ import annotations

import argparse
import io
import json
import sys
import zipfile
from typing import Any
from urllib import error, request


def fetch(url: str, timeout: float = 20.0) -> tuple[int, bytes]:
    req = request.Request(url, method="GET")
    try:
        with request.urlopen(req, timeout=timeout) as response:
            return response.status, response.read()
    except error.HTTPError as exc:
        return exc.code, exc.read()


def get_json(url: str) -> tuple[int, dict[str, Any]]:
    code, body = fetch(url)
    try:
        data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        data = {"error": "not json"}
    return code, data if isinstance(data, dict) else {"data": data}


def main() -> int:
    parser = argparse.ArgumentParser(description="组件清单/证据/接入包验收")
    parser.add_argument("--control", default="http://127.0.0.1:8787")
    args = parser.parse_args()
    base = args.control.rstrip("/")
    problems = []

    code, versions = get_json(base + "/api/component/versions")
    names = [item.get("name") for item in (versions.get("components") or [])]
    print("versions", code, names)
    if code != 200 or "ptpsi-qin3" not in names or "blazingfast-psi-2p" not in names:
        problems.append("组件列表缺少 ptpsi-qin3 或 blazingfast-psi-2p")

    code, batch = get_json(base + "/api/component/evidence")
    print("qin3-evidence", code, batch.get("kind"), batch.get("passed"), "/", batch.get("groups"))
    if code != 200 or not batch.get("ok") or batch.get("kind") != "batch":
        problems.append("三方证据接口异常")
    elif batch.get("passed") != batch.get("groups"):
        problems.append("三方证据不是全通过")

    code, two = get_json(base + "/api/component/evidence?name=blazingfast-psi-2p")
    print("two-evidence", code, two.get("kind"), two.get("passed"), "/", two.get("groups"))
    if code != 200 or not two.get("ok") or two.get("kind") != "psi2p-tls":
        problems.append("两方证据接口异常")
    elif two.get("passed") != two.get("groups"):
        problems.append("两方证据不是全通过")
    else:
        for item in two.get("records") or []:
            if not (item.get("upload_https") and item.get("upload_envelope") and item.get("mutual")
                    and item.get("plaintext_loopback_only") and item.get("staged_cleared")):
                problems.append(f"两方 {item.get('transport')} 的 HTTPS/信封/TLS/清理字段未通过")

    code, _ = get_json(base + "/api/component/evidence?name=not-a-component")
    print("unknown-evidence", code)
    if code != 404:
        problems.append("未知组件没有返回 404")

    for name in ("ptpsi-qin3", "blazingfast-psi-2p"):
        code, body = fetch(base + f"/api/component/package?name={name}")
        try:
            archive = zipfile.ZipFile(io.BytesIO(body))
            entries = archive.namelist()
        except Exception:
            entries = []
        print("package", name, code, len(body), entries)
        if code != 200 or not {"component.json", "ADAPTER.md", "checksums.txt"}.issubset(set(entries)):
            problems.append(f"{name} 接入包内容不完整")

    print("problems", problems)
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())

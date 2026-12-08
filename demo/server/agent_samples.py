"""Stage the bundled synthetic medical samples onto the participant nodes.

The console acts as the three participants for demo convenience only.  It reads
the repository's bundled synthetic CSV files, hashes them locally, seals each
payload with the target node's RSA public key (same envelope path as
participant_upload.py), and posts them to the nodes.  No user data and no real
patient data are involved.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
DEMO = os.path.dirname(HERE)
SCRIPTS = os.path.join(DEMO, "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

import distributed  # noqa: E402
import participant_upload  # noqa: E402
import upload_crypto  # noqa: E402

SAMPLES = {0: "med_A.csv", 1: "med_B.csv", 2: "med_C.csv"}


def stage_bundled_samples(dataset: str = "small") -> dict[str, Any]:
    if dataset not in {"small", ""}:
        raise ValueError("当前只内置 500 行医疗样例（dataset=small）")
    cfg = distributed.config_summary()
    roles = {int(item["role"]): item for item in (cfg.get("roles") or [])}
    staged: dict[str, dict[str, Any]] = {}
    for role in (0, 1, 2):
        node = roles.get(role) or {}
        url = str(node.get("url") or "").strip().rstrip("/")
        if not url:
            raise ValueError(f"P{role} 未配置节点地址，无法载入内置样例")
        path = os.path.join(DEMO, "web", "samples", "agent", SAMPLES[role])
        if not os.path.isfile(path):
            raise ValueError(f"内置样例缺失：{SAMPLES[role]}")
        hashes, records, schema, label = participant_upload.load_structured(
            path, "tag", False, "comma", role, "med-auto", "", "cohort",
        )
        if not records:
            raise ValueError(f"内置样例 {SAMPLES[role]} 没有生成分析字段")
        bundle = {
            "v": 3,
            "mode": "elements+profile",
            "elements": hashes,
            "records": records,
            "schema": schema,
        }
        plaintext = json.dumps(bundle, ensure_ascii=False, separators=(",", ":"))
        digest = hashlib.sha256(plaintext.encode("utf-8")).hexdigest()[:16]
        public_pem, fingerprint = participant_upload.get_public_key(url, "", 15.0)
        envelope = upload_crypto.seal_v2(public_pem, plaintext, f"node-p{role}")
        payload = {
            "role": role,
            "scenario": "med",
            "ttl": 1800,
            "count": len(hashes),
            "digest": digest,
            "profile_records": len(records),
            "profile_scope": str(schema.get("scope") or "cohort"),
            "profile_fields": list(schema.get("fields") or []),
            "source": label,
            "public_key_fingerprint": fingerprint,
            "created_at": int(__import__("time").time()),
            "envelope": envelope,
        }
        result = participant_upload.post_json(url + "/api/node/stage", payload, 30.0)
        staged_id = str(result.get("staged_id") or "")
        if not staged_id:
            raise ValueError(f"P{role} 节点没有返回 staged_id")
        staged[str(role)] = {
            "id": staged_id,
            "node": result.get("node") or node.get("node") or "",
            "count": int(result.get("count") or len(hashes)),
            "profile_records": int(result.get("profile_records") or len(records)),
            "profile_scope": str(result.get("profile_scope") or schema.get("scope") or "cohort"),
        }
    return {
        "ok": True,
        "dataset": "small",
        "note": "仓库内置合成样例（500 行 / 400 共同），控制台以参与方身份走同一条 RSA+AES 加密上传链路",
        "staged": staged,
    }

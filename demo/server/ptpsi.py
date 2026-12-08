from __future__ import annotations

"""Two-party probabilistic set-size test (Goldwasser-Sipser, CCS'23 GS).

This is the gate that makes the flow pTPSI rather than TPSI:

1. Both nodes expose only an ell-bit hash image of their staged set.
2. The control plane intersects those images and counts, over ``rounds``
   random challenges y, how often some common element hashes to y.
3. If the count exceeds tau the set-size test accepts and the demo proceeds
   to PSI; otherwise the only output is bottom.

The hash is h(x) = high_bits((a*x + b) mod 2^32), with a odd and (a, b)
sampled per run.  Only ell-bit images leave each node, never elements.
"""

import json
import math
import os
import secrets
import ssl
import time
from typing import Any
from urllib import request


_DEMO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_CA_BUNDLE = os.path.join(_DEMO, "state", "tls", "trusted.pem")
_OPENERS: dict[str, Any] = {}


def _opener(url: str):
    if not str(url).lower().startswith("https://"):
        return request.build_opener(request.ProxyHandler({}))
    bundle = os.environ.get("PSI2P_CA_BUNDLE") or _CA_BUNDLE
    if not os.path.isfile(bundle):
        raise RuntimeError("缺少 HTTPS 信任包 demo/state/tls/trusted.pem")
    key = "%s:%s" % (os.path.abspath(bundle), os.path.getmtime(bundle))
    opener = _OPENERS.get(key)
    if opener is None:
        context = ssl.create_default_context(cafile=bundle)
        context.check_hostname = False
        context.verify_mode = ssl.CERT_REQUIRED
        if hasattr(ssl, "TLSVersion"):
            context.minimum_version = ssl.TLSVersion.TLSv1_2
        opener = request.build_opener(
            request.ProxyHandler({}), request.HTTPSHandler(context=context))
        _OPENERS.clear()
        _OPENERS[key] = opener
    return opener


def _post(url: str, payload: dict[str, Any], timeout: float = 60.0) -> dict[str, Any]:
    body = json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    token = os.environ.get("PSI_NODE_TOKEN", "")
    if token:
        headers["X-PSI-Node-Token"] = token
    req = request.Request(
        url.rstrip("/") + "/api/psi2p/node/gs",
        data=body,
        headers=headers,
    )
    with _opener(url).open(req, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def parameters(threshold: int) -> tuple[int, float]:
    """Return (ell, p) with 2^(ell-2) <= threshold <= 2^(ell-1), p in [1/4, 1/2]."""
    if threshold < 1:
        raise ValueError("threshold must be >= 1")
    ell = max(2, int(math.ceil(math.log2(threshold))) + 1)
    while ell > 2 and 2 ** (ell - 2) > threshold:
        ell -= 1
    while threshold > 2 ** (ell - 1):
        ell += 1
    p = threshold / float(2 ** ell)
    return ell, p


def rounds_for(threshold: int, delta: float = 0.05, ceiling: int = 20000) -> int:
    """Repetitions needed for the paper's bound to be at most ``delta``.

    Theorem 2.6 gives ``Pr[false reject] <= exp(-p*R/96)`` at |S| >= T and
    ``Pr[false accept] <= exp(-p*R/72)`` at |S| <= T/2.  Solving the looser
    one for R yields R >= 72*ln(1/delta)/p; we use 96 to make both sides
    meet ``delta``.
    """
    _, p = parameters(int(threshold))
    need = int(math.ceil(96.0 * math.log(1.0 / delta) / p))
    return max(200, min(need, int(ceiling)))


def gs_plan(
    threshold: int,
    rounds: int | None = None,
    floor: int = 200,
    ceiling: int = 20000,
    default_rounds: int | str | None = None,
    delta: float = 0.05,
) -> dict[str, Any]:
    """Paper parameters plus the guarantee bands users keep asking about.

    CCS'23 Theorem 2.6 only promises a factor-2 separation: with T = k,
    * |A n B| >= T     -> accept w.h.p.
    * |A n B| <= T/2   -> accept with probability at most exp(-p*R/72)
    * T/2 < |A n B| < T is the *ambiguous band*: either answer is allowed.
    """
    threshold = int(threshold)
    ell, p = parameters(threshold)
    raw = rounds if rounds not in (None, "") else (default_rounds if default_rounds not in (None, "") else rounds_for(threshold, delta=delta, ceiling=ceiling))
    try:
        total = int(raw)
    except (TypeError, ValueError):
        total = int(default_rounds or 200)
    total = max(int(floor), min(total, int(ceiling)))
    tau = int(total * 5.0 * p / 8.0)
    reject_at_most = max(1, threshold // 2)
    return {
        "threshold": threshold,
        "ell": ell,
        "space": 2 ** ell,
        "p": round(p, 6),
        "rounds": total,
        "tau": tau,
        "bands": {
            "accept_at_least": threshold,
            "reject_at_most": reject_at_most,
            "ambiguous_low": reject_at_most,
            "ambiguous_high": threshold,
            "note": (
                f"|A∩B| ≥ {threshold}：高概率通过；|A∩B| ≤ {reject_at_most}：高概率只回 ⊥；"
                f"{reject_at_most} < |A∩B| < {threshold} 是论文的模糊区，通过或 ⊥ 都符合协议。"
            ),
        },
        "confidence": {
            "false_reject_max": round(math.exp(-p * total / 96.0), 4),
            "false_accept_max": round(math.exp(-p * total / 72.0), 4),
            "method": "CCS'23 Thm 2.6: Pr[accept] ≥ 1-exp(-pR/96) at f≥k; Pr[accept] ≤ exp(-pR/72) at f≤k/2",
        },
        "rounds_recommended": rounds_for(threshold, delta=delta, ceiling=ceiling),
    }


def size_test(
    alice_url: str,
    bob_url: str,
    alice_stage: str,
    bob_stage: str,
    threshold: int,
    rounds: int | None = None,
) -> dict[str, Any]:
    """Run the (rounds, tau, ell)-GS test over two staged sets."""
    plan = gs_plan(
        int(threshold), rounds, floor=200, ceiling=20000,
        default_rounds=os.environ.get("PSI2P_GS_ROUNDS", "2000"),
    )
    ell, p = plan["ell"], plan["p"]
    total = plan["rounds"]

    started = time.time()
    a = secrets.randbits(32) | 1
    b = secrets.randbits(32)
    challenges = [secrets.randbits(ell) for _ in range(total)]
    alice = _post(alice_url, {
        "stage_id": alice_stage, "a": a, "b": b, "bits": ell,
        "challenges": challenges,
    })
    bob = _post(bob_url, {
        "stage_id": bob_stage, "a": a, "b": b, "bits": ell,
        "challenges": challenges,
    })
    alice_buckets = alice.get("buckets") or {}
    bob_buckets = bob.get("buckets") or {}
    hits = 0
    for y in challenges:
        left = set(alice_buckets.get(str(y), []))
        right = set(bob_buckets.get(str(y), []))
        if left & right:
            hits += 1

    space = 2 ** ell
    tau = plan["tau"]
    accept = hits > tau
    estimated = (hits / float(total)) * space if total else 0.0
    return {
        "ok": True,
        "stage": "gs",
        "protocol": "Goldwasser-Sipser parallel repetition (CCS'23 pTPSI size test)",
        "threshold": int(threshold),
        "ell": ell,
        "p": round(p, 6),
        "space": space,
        "rounds": total,
        "tau": tau,
        "hits": hits,
        "elapsed_s": round(time.time() - started, 3),
        "accept": bool(accept),
        "decision": "accept" if accept else "reject",
        "estimated_intersection": round(estimated, 1),
        "bands": plan["bands"],
        "confidence": plan["confidence"],
        "rounds_recommended": plan["rounds_recommended"],
        "filtered_a": sum(len(v) for v in alice_buckets.values()),
        "filtered_b": sum(len(v) for v in bob_buckets.values()),
        "nonempty_a": len(alice_buckets),
        "nonempty_b": len(bob_buckets),
        "hint": (
            "GS 通过，继续进行 PSI 求交。"
            if accept else
            "GS 未达到门限概率，按 pTPSI 只输出 ⊥，不启动 PSI。"
        ),
        "note": (
            "各节点只返回 ell 位哈希像；控制面没有收到任何一方的元素或明文。"
            "论文的 MPC 版本由 2/M-PC 计算 GS，本演示在控制面完成同分布统计。"
        ),
    }

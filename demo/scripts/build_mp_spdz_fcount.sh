#!/usr/bin/env bash
# Build MP-SPDZ and run the official F-count-SPDZ structure sample.
#
#   bash demo/scripts/build_mp_spdz_fcount.sh
#   PAPER_MP_SPDZ_DIR=~/TPSST/MP-SPDZ bash demo/scripts/build_mp_spdz_fcount.sh --semi2k
#
# This only proves the circuit and the JSON contract.  It is not the paper's
# optimised 2^20 F-count.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
MP_SPDZ="${PAPER_MP_SPDZ_DIR:-$HOME/TPSST/MP-SPDZ}"
JOBS="${JOBS:-$(nproc 2>/dev/null || echo 4)}"
MODE="emulate"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --semi2k) MODE="semi2k" ;;
    --mp-spdz) MP_SPDZ="$2"; shift ;;
    --jobs) JOBS="$2"; shift ;;
    -h|--help) sed -n '2,12p' "$0"; exit 0 ;;
    *) echo "unknown arg: $1" >&2; exit 2 ;;
  esac
  shift
done

[[ "$(uname -s)" == "Linux" ]] || { echo "run this on Linux" >&2; exit 1; }
[[ -f "$MP_SPDZ/compile.py" ]] || { echo "not an MP-SPDZ tree: $MP_SPDZ" >&2; exit 1; }

echo "[1/2] building compile.py and $MODE"
if [[ "$MODE" == "semi2k" ]]; then
  make -C "$MP_SPDZ" -j"$JOBS" compile.py semi2k-party.x
  if [[ ! -f "$MP_SPDZ/Player-Data/P0.pem" || ! -f "$MP_SPDZ/Player-Data/P1.pem" ]]; then
    echo "setting up semi2k SSL certificates"
    bash "$MP_SPDZ/Scripts/setup-ssl.sh" 2 || {
      echo "warning: setup-ssl.sh failed; run_fcount.py will retry with openssl" >&2
    }
  fi
else
  make -C "$MP_SPDZ" -j"$JOBS" compile.py emulate.x
fi

echo "[2/2] running 12-round sample (10 should pass, 13 should reject)"
python3 "$ROOT/demo/thirdparty/ptpsi-ccs23/fcount/run_fcount.py" --circuit official \
  --mp-spdz "$MP_SPDZ" \
  --mpc "$ROOT/demo/thirdparty/ptpsi-ccs23/F-count-SPDZ.mpc" \
  --input-a "$ROOT/demo/thirdparty/ptpsi-ccs23/fcount/samples/a.txt" \
  --input-b "$ROOT/demo/thirdparty/ptpsi-ccs23/fcount/samples/b.txt" \
  --rounds 12 --max-set 8 --target 10 --protocol "$MODE"

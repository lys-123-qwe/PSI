#!/usr/bin/env bash
# Build the pinned two-party BlazingFastPSI online phase.
#
# The upstream repository does not ship submodule contents in its archive, so
# this script clones the pinned commit and its three runtime submodules.  It
# overlays our small alice.cpp/hash.h patch (file input + JSON result) and
# leaves the protocol code untouched.
set -euo pipefail

COMMIT="e5eef38457c8df06cadb1988123a2b5976fd5af6"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
BUILD_DIR="${PAPER_PSI_BUILD_DIR:-$HOME/psi-demo/paper-psi}"
SRC="$BUILD_DIR/blazingfast"
DEPS="$BUILD_DIR/deps"

if [[ "$(uname -s)" != "Linux" ]]; then
  echo "This builder targets Linux. Windows should use the bundled fake-runner tests only." >&2
  exit 1
fi

for tool in git cmake make gcc g++; do
  if ! command -v "$tool" >/dev/null 2>&1; then
    echo "Missing build tool: $tool" >&2
    echo "On Debian/Ubuntu: sudo apt-get install -y build-essential cmake git libssl-dev libgmp-dev libomp-dev" >&2
    exit 1
  fi
done

mkdir -p "$BUILD_DIR"
if [[ ! -d "$SRC/.git" ]]; then
  git clone https://github.com/BlazingFastPSI/BlazingFastPSI.git "$SRC"
fi
git -C "$SRC" fetch --all --tags
git -C "$SRC" checkout "$COMMIT"
git -C "$SRC" submodule update --init emp-tool emp-ot PackedArray

echo "[1/4] overlay demo patch"
cp "$ROOT/demo/thirdparty/blazingfast-psi/src/alice.cpp" "$SRC/src/alice.cpp"
cp "$ROOT/demo/thirdparty/blazingfast-psi/src/hash.h" "$SRC/src/hash.h"

echo "[2/4] build emp-tool"
pushd "$SRC/emp-tool" >/dev/null
cmake . -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$DEPS"
make -j"$(nproc)"
make install
popd >/dev/null

echo "[3/4] compile alice"
CXX="${CXX:-g++}" 
if command -v g++-10 >/dev/null 2>&1; then CXX="g++-10"; fi
CXXFLAGS=(
  -O3 -fopenmp -Wall -std=c++17 -march=native -maes -mrdseed
  -Wno-ignored-attributes
  -I"$SRC/emp-tool" -I"$SRC/emp-ot" -I"$SRC/PackedArray"
  -I"$DEPS/include" -I/usr/local/include
)

"$CXX" "${CXXFLAGS[@]}" -c "$SRC/src/alice.cpp" -o "$SRC/src/alice.o"
gcc -O3 -DNDEBUG -I"$SRC/PackedArray" \
  -c "$SRC/PackedArray/PackedArraySIMD.c" -o "$SRC/src/PackedArraySIMD.o"
"$CXX" -fopenmp -L"$DEPS/lib" -L"$SRC/emp-tool" \
  -Wl,-rpath,"$DEPS/lib" \
  -o "$SRC/src/alice" "$SRC/src/alice.o" "$SRC/src/PackedArraySIMD.o" \
  -lemp-tool -lssl -lcrypto -lgmp
cp "$SRC/src/alice" "$SRC/src/bob"

echo "[4/4] smoke test (3 common elements)"
python3 "$ROOT/demo/thirdparty/blazingfast-psi/run_psi.py" \
  --alice "$SRC/src/alice" --sample --threads 4

cat <<EOF

Built: $SRC/src/alice

Use it with the demo server:
  export PAPER_PSI_ALICE_BIN="$SRC/src/alice"
  python3 demo/server/app.py --host 0.0.0.0 --port 8787

Or run one 2^20 benchmark directly:
  python3 demo/thirdparty/blazingfast-psi/run_psi.py \\
    --alice "$SRC/src/alice" --input-a a.txt --input-b b.txt --threads 32

Scope: two-party exact PSI, cardinality only, semi-honest, local benchmark.
It is not Qin-3 and it is not the CCS'23 three-party threshold protocol.
EOF

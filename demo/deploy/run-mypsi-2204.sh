#!/usr/bin/env bash
# Launch the patched Qin-3 frontend on Ubuntu 18.04.
#
# The binary was built on Ubuntu 22.04 and needs glibc 2.29 / libntl.so.44
# (NTL 11).  The host only has glibc 2.27 and libntl.so.35, so run it with the
# bundled 22.04 runtime copied next to the binary.  No system library is
# modified.
set -euo pipefail
ROOT=/home/ubuntu/psi-demo
exec "$ROOT/runtime-2204/ld-linux-x86-64.so.2" \
  --library-path "$ROOT/runtime-2204" \
  "$ROOT/runtime-2204/myPSI-frontend-patched" "$@"

#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

IMAGE="freevnc-tester"
if [ "${REBUILD:-0}" = "1" ] || ! docker image inspect "$IMAGE" >/dev/null 2>&1; then
  docker build -t "$IMAGE" -f packaging/Dockerfile packaging
fi

docker run --rm \
  -v "$ROOT":/src \
  -w /src \
  -e XDG_RUNTIME_DIR=/tmp/runtime-root \
  "$IMAGE" \
  bash -lc 'mkdir -p /tmp/runtime-root && chmod 700 /tmp/runtime-root && bash tests/integration_linux.sh'

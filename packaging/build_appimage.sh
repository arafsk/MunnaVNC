#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

PLATFORM="${PLATFORM:-}"
if [ -n "$PLATFORM" ]; then
  TAG_SUFFIX="${PLATFORM#linux/}"
  TAG_SUFFIX="${TAG_SUFFIX//\//-}"
else
  TAG_SUFFIX="$(uname -m)"
fi
IMAGE="${FREEVNC_BUILDER_IMAGE:-freevnc-builder-${TAG_SUFFIX}}"

BUILD_ARGS=()
RUN_ARGS=(--rm -v "$ROOT":/src -w /src)
if [ -n "$PLATFORM" ]; then
  BUILD_ARGS+=(--platform "$PLATFORM")
  RUN_ARGS+=(--platform "$PLATFORM")
fi

if [ "${REBUILD:-0}" = "1" ] || ! docker image inspect "$IMAGE" >/dev/null 2>&1; then
  docker build "${BUILD_ARGS[@]}" -t "$IMAGE" -f packaging/Dockerfile packaging
fi

docker run "${RUN_ARGS[@]}" "$IMAGE" bash -lc 'bash packaging/build_inside.sh'

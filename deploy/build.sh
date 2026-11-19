#!/bin/sh
# Build every image with provenance (audit F-25, D-184): the extension commit always reaches the image labels and
# /internal/v1/health (never "unknown"). Run from the repository root:  sudo -E deploy/build.sh [--ml]
set -eu
cd "$(dirname "$0")/.."
CDP_EXTENSION_COMMIT=$(git rev-parse --short=12 HEAD)
if ! git diff --quiet -- cowrie/extension; then CDP_EXTENSION_COMMIT="${CDP_EXTENSION_COMMIT}-dirty"; fi
export CDP_EXTENSION_COMMIT
[ "${1:-}" = "--ml" ] && export AI_CORE_DOCKERFILE=ai_core/Dockerfile.ml
mkdir -p reports/build
LOG="reports/build/build-$(date -u +%Y%m%dT%H%M%SZ).log"
{ echo "commit=$CDP_EXTENSION_COMMIT ai_core_dockerfile=${AI_CORE_DOCKERFILE:-ai_core/Dockerfile}"
  docker compose build cowrie
  docker compose --profile application build; } 2>&1 | tee "$LOG"
echo "build log kept in $LOG (includes the extension's trial results)"

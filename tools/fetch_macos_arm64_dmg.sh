#!/usr/bin/env bash
# Download a macos-arm64-dmg artifact from GitHub Actions into dist/.
# Requires: gh CLI authenticated (`gh auth login`). Pin the run:
#   UAVRC_GITHUB_RUN_ID=123 ./tools/fetch_macos_arm64_dmg.sh
# See docs/GITHUB_MACOS_ARM64.md.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

if ! command -v gh >/dev/null 2>&1; then
  echo "ERROR: install GitHub CLI (gh) and run: gh auth login" >&2
  exit 1
fi

REPO="${UAVRC_GITHUB_REPO:-uosunyin/uavrc_emmc_ufs_tool}"
BRANCH="${UAVRC_GITHUB_BRANCH:-macos}"
RUN_ID="${UAVRC_GITHUB_RUN_ID:-}"

if [[ -z "$RUN_ID" ]]; then
  RUN_ID="$(gh run list -R "$REPO" -b "$BRANCH" -w macos-arm64 --limit 1 --json databaseId -q '.[0].databaseId')"
fi
if [[ -z "$RUN_ID" || "$RUN_ID" == "null" ]]; then
  echo "ERROR: no macos-arm64 workflow run found on $REPO ($BRANCH)." >&2
  exit 1
fi

mkdir -p "$ROOT/dist"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

echo "Downloading macos-arm64-dmg from run $RUN_ID …"
gh run download "$RUN_ID" -R "$REPO" -n macos-arm64-dmg -D "$TMP"

shopt -s nullglob
dmgs=("$TMP"/*.dmg)
if ((${#dmgs[@]} == 0)); then
  echo "ERROR: artifact zip contained no .dmg" >&2
  exit 1
fi

for src in "${dmgs[@]}"; do
  dest="$ROOT/dist/$(basename "$src")"
  cp "$src" "$dest"
  echo "OK: $dest ($(du -h "$dest" | awk '{print $1}'))"
done

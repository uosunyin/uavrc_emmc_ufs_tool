#!/usr/bin/env bash
# Sync the current macos working tree into a slim GitHub clone (no commit/push).
# See docs/GITHUB_MACOS_ARM64.md.
#
# UAVRC_GITHUB_REWRITE=1  → orphan init (wipes local export .git; used once to
# replace GitHub history). Daily use: omit it, clone + rsync, fast-forward.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

REPO="${UAVRC_GITHUB_REPO_SSH:-git@github.com:uosunyin/uavrc_emmc_ufs_tool.git}"
BRANCH="${UAVRC_GITHUB_BRANCH:-macos}"
EXPORT_DIR="${UAVRC_GITHUB_EXPORT_DIR:-/tmp/uavrc-github-macos}"
REWRITE="${UAVRC_GITHUB_REWRITE:-}"

if [[ "$(git rev-parse --abbrev-ref HEAD)" != "macos" ]]; then
  echo "WARN: current branch is $(git rev-parse --abbrev-ref HEAD), expected macos." >&2
fi

if [[ "$REWRITE" == "1" ]]; then
  echo "REWRITE=1: orphan init at $EXPORT_DIR (do not reuse old GitHub history)."
  rm -rf "$EXPORT_DIR"
  mkdir -p "$EXPORT_DIR"
  git init -b "$BRANCH" "$EXPORT_DIR"
  git -C "$EXPORT_DIR" remote add origin "$REPO"
elif [[ -d "$EXPORT_DIR/.git" ]]; then
  echo "Updating existing clone $EXPORT_DIR …"
  git -C "$EXPORT_DIR" fetch origin "$BRANCH"
  git -C "$EXPORT_DIR" checkout "$BRANCH"
  git -C "$EXPORT_DIR" reset --hard "origin/$BRANCH"
else
  rm -rf "$EXPORT_DIR"
  echo "Cloning $REPO ($BRANCH) → $EXPORT_DIR …"
  git clone --depth 1 -b "$BRANCH" "$REPO" "$EXPORT_DIR"
fi

rsync -a --delete \
  --exclude '.git' \
  --exclude 'backend/' \
  --exclude 'dash/' \
  --exclude 'landingpage/' \
  --exclude 'dist/' --exclude 'venv/' --exclude 'venv-macos11/' --exclude 'build/' \
  --exclude 'analysis_results/' \
  --exclude 'extend/MiPiTester Plus/' \
  --exclude 'workspace/mipi_io/' \
  --exclude '.cursor/' \
  --exclude '__pycache__/' \
  --exclude '*.pyc' \
  --exclude '.DS_Store' \
  --exclude 'config/web_allowlist.json' \
  --exclude 'config/web_apps_runtime_state.json' \
  --exclude 'config/web_store_cache.json' \
  --exclude 'config/web_app_icons/' \
  "$ROOT/" "$EXPORT_DIR/"

for forbidden in backend dash landingpage; do
  if [[ -e "$EXPORT_DIR/$forbidden" ]]; then
    echo "ERROR: $forbidden leaked into $EXPORT_DIR" >&2
    exit 1
  fi
done

echo "OK: slim tree at $EXPORT_DIR"
if [[ "$REWRITE" == "1" ]]; then
  echo "Next (history rewrite, GitHub only):"
  echo "  cd $EXPORT_DIR"
  echo "  git add -A && git status -sb"
  echo "  # confirm no backend/ dash/ landingpage/ or files >100MB"
  echo "  git commit -m \"Publish desktop-only macos snapshot without backend or landing site.\""
  echo "  git push --force origin $BRANCH"
else
  echo "Next:"
  echo "  cd $EXPORT_DIR"
  echo "  git add -A && git status -sb"
  echo "  git commit -m \"Export macos branch for GitHub Actions.\""
  echo "  git push origin $BRANCH"
fi

#!/usr/bin/env bash
# Build host-arch .app (+ optional notarized DMG) on macOS 13+ mainline.
# Intel → *_macos_x86_64.dmg ; Apple Silicon → *_macos_arm64.dmg
# macOS 11–12 Intel Legacy: ./build_macos_legacy.sh (do not reuse this script).
# Usage:
#   ./build_macos.sh
#   UAVRC_CODESIGN_IDENTITY="Developer ID Application: …" UAVRC_NOTARIZE=1 ./build_macos.sh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "ERROR: build_macos.sh must run on macOS." >&2
  exit 1
fi

HOST_ARCH="$(uname -m)"
case "$HOST_ARCH" in
  arm64) MAC_ARCH="arm64" ;;
  x86_64) MAC_ARCH="x86_64" ;;
  *)
    echo "ERROR: unsupported host arch $HOST_ARCH (need arm64 or x86_64)." >&2
    exit 1
    ;;
esac
export UAVRC_MAC_ARCH="$MAC_ARCH"
export MACOSX_DEPLOYMENT_TARGET="${MACOSX_DEPLOYMENT_TARGET:-13.0}"

_pick_python() {
  if [[ -n "${PYTHON:-}" && -x "${PYTHON}" ]]; then
    echo "$PYTHON"
    return
  fi
  if [[ -n "${PYTHON:-}" ]]; then
    command -v "$PYTHON" && return
  fi
  local candidate
  for candidate in \
    "$ROOT/venv/bin/python" \
    "$HOME/.local/uavrc-python312/bin/python3.12" \
    /usr/local/opt/python@3.12/bin/python3.12 \
    /opt/homebrew/opt/python@3.12/bin/python3.12 \
    python3.12 \
    python3
  do
    if [[ -x "$candidate" ]]; then
      echo "$candidate"
      return
    fi
    if command -v "$candidate" >/dev/null 2>&1; then
      command -v "$candidate"
      return
    fi
  done
  echo "python3"
}

PYTHON="$(_pick_python)"
PY_VER="$("$PYTHON" -c 'import sys; print(f"{sys.version_info[0]}.{sys.version_info[1]}")')"
PY_MAJOR="${PY_VER%%.*}"
PY_MINOR="${PY_VER#*.}"
if [[ "$PY_MAJOR" -lt 3 || "$PY_MINOR" -lt 10 ]]; then
  echo "ERROR: need Python 3.10+ (got $PY_VER from $PYTHON)." >&2
  exit 1
fi

if [[ ! -d "$ROOT/venv" ]]; then
  "$PYTHON" -m venv "$ROOT/venv"
fi
# shellcheck disable=SC1091
source "$ROOT/venv/bin/activate"
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python -m pip install pyinstaller pillow

SPEC="$ROOT/packaging/uavrc_desktop_macos.spec"
HELPER="$ROOT/app/disk_backend/macos_helper_main.py"
GPT_TOOL="$ROOT/tools/gpt_tool.py"
[[ -f "$SPEC" ]] || { echo "missing $SPEC"; exit 1; }
[[ -f "$HELPER" ]] || { echo "missing $HELPER"; exit 1; }
[[ -f "$GPT_TOOL" ]] || { echo "missing $GPT_TOOL"; exit 1; }
python "$ROOT/tools/check_macos_helper_bundle.py" || exit 1

APP_VERSION="$(python - <<'PY'
import re
from pathlib import Path
t = Path("app/main.py").read_text(encoding="utf-8")
m = re.search(r'APP_VERSION\s*=\s*"([^"]+)"', t)
print(m.group(1) if m else "0.0.0")
PY
)"
export UAVRC_APP_VERSION="$APP_VERSION"
export UAVRC_EXE_BASENAME="UAVRC_EMMC_UFS_Tool_v${APP_VERSION}"
export UAVRC_APP_NAME="${UAVRC_APP_NAME:-UAVRC EMMC UFS Tool}"
export UAVRC_BUNDLE_ID="${UAVRC_BUNDLE_ID:-cn.uosun.uavrc.desktop}"

ICON_PNG="$ROOT/assets/uavrc_logo.png"
ICON_ICNS="$ROOT/build/uavrc.icns"
if [[ -f "$ICON_PNG" ]]; then
  mkdir -p "$ROOT/build/uavrc.iconset"
  for sz in 16 32 64 128 256 512; do
    sips -z "$sz" "$sz" "$ICON_PNG" --out "$ROOT/build/uavrc.iconset/icon_${sz}x${sz}.png" >/dev/null
    dbl=$((sz * 2))
    sips -z "$dbl" "$dbl" "$ICON_PNG" --out "$ROOT/build/uavrc.iconset/icon_${sz}x${sz}@2x.png" >/dev/null
  done
  if iconutil -c icns "$ROOT/build/uavrc.iconset" -o "$ICON_ICNS" 2>/dev/null; then
    export UAVRC_ICON_ICNS="$ICON_ICNS"
  fi
fi

rm -rf "$ROOT/build/pyinstaller"
LEGACY_BACKUP=""
if [[ -d "$ROOT/dist/macos11" ]]; then
  LEGACY_BACKUP="$(mktemp -d)"
  cp -R "$ROOT/dist/macos11" "$LEGACY_BACKUP/"
fi
# Keep every already-tracked mainline DMG (same-arch older versions and the
# other-arch SKU). A version bump must not delete previously checked-in packages.
MAINLINE_DMG_BACKUP=""
if [[ -d "$ROOT/dist" ]]; then
  MAINLINE_DMG_BACKUP="$(mktemp -d)"
  shopt -s nullglob
  for f in "$ROOT/dist"/UAVRC_EMMC_UFS_Tool_v*_macos_*.dmg; do
    cp -p "$f" "$MAINLINE_DMG_BACKUP/"
  done
  shopt -u nullglob
  if [[ -z "$(ls -A "$MAINLINE_DMG_BACKUP" 2>/dev/null || true)" ]]; then
    rm -rf "$MAINLINE_DMG_BACKUP"
    MAINLINE_DMG_BACKUP=""
  fi
fi
if [[ -d "$ROOT/dist" ]]; then
  chmod -R u+w "$ROOT/dist" 2>/dev/null || true
  rm -rf "$ROOT/dist"/* "$ROOT/dist"/.[!.]* 2>/dev/null || true
fi
mkdir -p "$ROOT/dist"
if [[ -n "$LEGACY_BACKUP" && -d "$LEGACY_BACKUP/macos11" ]]; then
  cp -R "$LEGACY_BACKUP/macos11" "$ROOT/dist/"
  rm -rf "$LEGACY_BACKUP"
fi
if [[ -n "$MAINLINE_DMG_BACKUP" ]]; then
  cp -p "$MAINLINE_DMG_BACKUP/"*.dmg "$ROOT/dist/"
  rm -rf "$MAINLINE_DMG_BACKUP"
  echo "Restored historical mainline DMG(s) under dist/."
fi
echo "Building ${UAVRC_APP_NAME}.app (v${APP_VERSION}, ${MAC_ARCH}; min macOS ${MACOSX_DEPLOYMENT_TARGET})…"
python -m PyInstaller --noconfirm --clean --distpath "$ROOT/dist" --workpath "$ROOT/build/pyinstaller" "$SPEC"

APP_PATH="dist/${UAVRC_APP_NAME}.app"
[[ -d "$APP_PATH" ]] || { echo "ERROR: .app not produced at $APP_PATH"; exit 1; }

echo "Repairing Qt WebEngine framework layout…"
python "$ROOT/tools/repair_macos_webengine_bundle.py" "$APP_PATH" || exit 1

ENTITLEMENTS="$ROOT/packaging/macos/entitlements.plist"
IDENTITY="${UAVRC_CODESIGN_IDENTITY:-}"
if [[ -n "$IDENTITY" ]]; then
  echo "Codesigning with: $IDENTITY"
  find "$APP_PATH" -type f \( -name "*.dylib" -o -name "*.so" -o -name "Python" -o -perm +111 \) | while read -r f; do
    codesign --force --options runtime --timestamp --entitlements "$ENTITLEMENTS" --sign "$IDENTITY" "$f" 2>/dev/null || true
  done
  codesign --force --deep --options runtime --timestamp --entitlements "$ENTITLEMENTS" --sign "$IDENTITY" "$APP_PATH"
  codesign --verify --deep --strict "$APP_PATH"
else
  echo "WARN: UAVRC_CODESIGN_IDENTITY unset — ad-hoc sign for local test only."
  codesign --force --deep --entitlements "$ENTITLEMENTS" --sign - "$APP_PATH" || true
fi

# Let Launch Services / ad-hoc signature settle before exec.
sleep 2
echo "Privilege-helper bundle smoke…"
python "$ROOT/tools/check_macos_helper_bundle.py" --app "$APP_PATH" || exit 1

DMG_NAME="UAVRC_EMMC_UFS_Tool_v${APP_VERSION}_macos_${MAC_ARCH}.dmg"
DMG_PATH="dist/${DMG_NAME}"
STAGE="dist/dmg_stage"
rm -rf "$STAGE"
mkdir -p "$STAGE"
cp -R "$APP_PATH" "$STAGE/"
ln -sf /Applications "$STAGE/Applications"
hdiutil create -volname "UAVRC" -srcfolder "$STAGE" -ov -format UDZO "$DMG_PATH"
rm -rf "$STAGE"
echo "DMG: $DMG_PATH"

if [[ "${UAVRC_NOTARIZE:-0}" == "1" ]]; then
  PROFILE="${UAVRC_NOTARY_PROFILE:-}"
  if [[ -z "$PROFILE" ]]; then
    echo "ERROR: set UAVRC_NOTARY_PROFILE (notarytool keychain profile)" >&2
    exit 1
  fi
  echo "Submitting for notarization…"
  xcrun notarytool submit "$DMG_PATH" --keychain-profile "$PROFILE" --wait
  xcrun stapler staple "$DMG_PATH"
  xcrun stapler staple "$APP_PATH" || true
  echo "Notarization complete."
fi

echo "OK: $APP_PATH"
echo "OK: $DMG_PATH"
echo "See docs/MAC_CLIENT.md for privilege-helper / Gatekeeper / dual-SKU notes."

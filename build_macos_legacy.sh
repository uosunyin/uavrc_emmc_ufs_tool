#!/usr/bin/env bash
# Intel macOS 11–12 Legacy SKU. Isolated from the macOS 13+ mainline.
# Requires Python 3.11 + host arch x86_64. Does not wipe dist/ mainline packages.
# Usage:
#   ./build_macos_legacy.sh
#   UAVRC_CODESIGN_IDENTITY="Developer ID Application: …" UAVRC_NOTARIZE=1 ./build_macos_legacy.sh
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "ERROR: build_macos_legacy.sh must run on macOS." >&2
  exit 1
fi

HOST_ARCH="$(uname -m)"
if [[ "$HOST_ARCH" != "x86_64" ]]; then
  echo "ERROR: Legacy SKU is Intel-only (need x86_64 host, got $HOST_ARCH)." >&2
  echo "Do not cross-compile. See docs/MAC_CLIENT.md §6.3." >&2
  exit 1
fi
export UAVRC_MAC_ARCH="x86_64"
export UAVRC_MAC_SKU="macos11"
export UAVRC_MACOS_MIN="${UAVRC_MACOS_MIN:-11.0}"
export MACOSX_DEPLOYMENT_TARGET="${MACOSX_DEPLOYMENT_TARGET:-11.0}"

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
    "$ROOT/venv-macos11/bin/python" \
    "$HOME/.local/uavrc-python311/bin/python3.11" \
    /usr/local/opt/python@3.11/bin/python3.11 \
    /opt/homebrew/opt/python@3.11/bin/python3.11 \
    python3.11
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
  echo ""
}

PYTHON="$(_pick_python)"
if [[ -z "$PYTHON" ]]; then
  echo "ERROR: need Python 3.11 for the Legacy SKU (set PYTHON=…/python3.11)." >&2
  exit 1
fi
PY_VER="$("$PYTHON" -c 'import sys; print(f"{sys.version_info[0]}.{sys.version_info[1]}")')"
if [[ "$PY_VER" != "3.11" ]]; then
  echo "ERROR: Legacy build needs Python 3.11 (got $PY_VER from $PYTHON)." >&2
  exit 1
fi

VENV="$ROOT/venv-macos11"
if [[ ! -d "$VENV" ]]; then
  "$PYTHON" -m venv "$VENV"
fi
# shellcheck disable=SC1091
source "$VENV/bin/activate"
python -m pip install --upgrade pip
python -m pip install -r requirements-macos11-legacy.txt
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

DIST_SKU="$ROOT/dist/macos11/v${APP_VERSION}"
WORKPATH="$ROOT/build/pyinstaller-macos11"
rm -rf "$WORKPATH"
if [[ -d "$DIST_SKU" ]]; then
  chmod -R u+w "$DIST_SKU" 2>/dev/null || true
  rm -rf "$DIST_SKU"
fi
mkdir -p "$DIST_SKU"
echo "Building Legacy ${UAVRC_APP_NAME}.app (v${APP_VERSION}, x86_64; min macOS ${MACOSX_DEPLOYMENT_TARGET})…"
echo "Output directory: $DIST_SKU"
python -m PyInstaller --noconfirm --clean --distpath "$DIST_SKU" --workpath "$WORKPATH" "$SPEC"

APP_PATH="${DIST_SKU}/${UAVRC_APP_NAME}.app"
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

sleep 2
echo "Privilege-helper bundle smoke…"
python "$ROOT/tools/check_macos_helper_bundle.py" --app "$APP_PATH" || exit 1

DMG_NAME="UAVRC_EMMC_UFS_Tool_v${APP_VERSION}_macos11_x86_64.dmg"
DMG_PATH="${DIST_SKU}/${DMG_NAME}"
STAGE="${DIST_SKU}/dmg_stage"
rm -rf "$STAGE"
mkdir -p "$STAGE"
cp -R "$APP_PATH" "$STAGE/"
ln -sf /Applications "$STAGE/Applications"
hdiutil create -volname "UAVRC Legacy" -srcfolder "$STAGE" -ov -format UDZO "$DMG_PATH"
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
echo "Run: python tools/check_macos11_legacy.py --app \"$APP_PATH\""
echo "See docs/MAC_CLIENT.md §6.3 for Big Sur acceptance. Unverified builds stay internal."

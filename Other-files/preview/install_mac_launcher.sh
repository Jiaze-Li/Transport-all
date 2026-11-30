#!/usr/bin/env bash
set -euo pipefail

if [[ "$(uname -s)" != "Darwin" ]]; then
    echo "This installer is for macOS only." >&2
    exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEFAULT_CHECKOUT="$(cd "$SCRIPT_DIR/../.." && pwd)"
CONFIG_DIR="${HOME}/.config/ppms-preview"
CONFIG_FILE="${CONFIG_DIR}/checkout_path"

CHECKOUT_DIR="${1:-$DEFAULT_CHECKOUT}"
CHECKOUT_DIR="$(cd "$CHECKOUT_DIR" && pwd)"
APP_PATH="${2:-$HOME/Desktop/PPMS Preview.app}"

if [[ ! -x "$CHECKOUT_DIR/Other-files/preview/preview.sh" ]]; then
    echo "Expected preview.sh at: $CHECKOUT_DIR/Other-files/preview/preview.sh" >&2
    exit 1
fi

mkdir -p "$CONFIG_DIR"
printf '%s\n' "$CHECKOUT_DIR" > "$CONFIG_FILE"

MACOS_DIR="$APP_PATH/Contents/MacOS"
RESOURCES_DIR="$APP_PATH/Contents/Resources"
mkdir -p "$MACOS_DIR" "$RESOURCES_DIR"

ICON_SRC="$CHECKOUT_DIR/Other-files/assets/Transport_PPMS_icon.png"
ICON_KEY=""
if [[ -f "$ICON_SRC" ]] && command -v sips >/dev/null 2>&1 && command -v iconutil >/dev/null 2>&1; then
    ICONSET_TMP="$(mktemp -d)"
    ICONSET_DIR="$ICONSET_TMP/PPMSPreview.iconset"
    mkdir -p "$ICONSET_DIR"
    for size in 16 32 128 256 512; do
        sips -z "$size" "$size" "$ICON_SRC" --out "$ICONSET_DIR/icon_${size}x${size}.png" >/dev/null
        size2=$((size * 2))
        sips -z "$size2" "$size2" "$ICON_SRC" --out "$ICONSET_DIR/icon_${size}x${size}@2x.png" >/dev/null
    done
    if iconutil -c icns "$ICONSET_DIR" -o "$RESOURCES_DIR/PPMSPreview.icns" >/dev/null 2>&1; then
        ICON_KEY="    <key>CFBundleIconFile</key>
    <string>PPMSPreview</string>"
    fi
    rm -rf "$ICONSET_TMP"
fi

cat > "$APP_PATH/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleExecutable</key>
    <string>ppms-preview-launcher</string>
    <key>CFBundleIdentifier</key>
    <string>local.transport.ppms.preview</string>
    <key>CFBundleName</key>
    <string>PPMS Preview</string>
    <key>CFBundlePackageType</key>
    <string>APPL</string>
    <key>CFBundleShortVersionString</key>
    <string>1.0</string>
${ICON_KEY}
</dict>
</plist>
PLIST

cat > "$MACOS_DIR/ppms-preview-launcher" <<'LAUNCHER'
#!/usr/bin/env bash
set -euo pipefail

export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:${PATH:-}"

CONFIG_FILE="${HOME}/.config/ppms-preview/checkout_path"
CHECKOUT_DIR=""
if [[ -f "$CONFIG_FILE" ]]; then
    CHECKOUT_DIR="$(tr -d '\r\n' < "$CONFIG_FILE")"
fi

if [[ -z "$CHECKOUT_DIR" || ! -x "$CHECKOUT_DIR/Other-files/preview/preview.sh" ]]; then
    CHECKOUT_DIR="$(osascript -e 'POSIX path of (choose folder with prompt "Select your Transport-PPMS checkout folder:")' 2>/dev/null || true)"
    CHECKOUT_DIR="${CHECKOUT_DIR%/}"
    if [[ -z "$CHECKOUT_DIR" || ! -x "$CHECKOUT_DIR/Other-files/preview/preview.sh" ]]; then
        osascript -e 'display alert "PPMS Preview Error" message "Valid Transport-PPMS checkout with Other-files/preview/preview.sh was not selected." as critical' >/dev/null 2>&1 || true
        exit 1
    fi
    mkdir -p "$(dirname "$CONFIG_FILE")"
    printf '%s\n' "$CHECKOUT_DIR" > "$CONFIG_FILE"
fi

ACTION="$(osascript - "$CHECKOUT_DIR" <<'APPLESCRIPT' 2>/dev/null || true
on run argv
    set checkoutPath to item 1 of argv
    set dlg to display dialog ("PPMS Isolated Local Preview" & return & "Checkout: " & checkoutPath) ¬
        buttons {"Stop Preview", "Refresh Preview", "Open Preview"} ¬
        default button "Open Preview" ¬
        with title "PPMS Preview"
    return button returned of dlg
end run
APPLESCRIPT
)"

[[ -n "$ACTION" ]] || exit 0

SCRIPT="$CHECKOUT_DIR/Other-files/preview/preview.sh"
case "$ACTION" in
    "Open Preview") cmd="open" ;;
    "Refresh Preview") cmd="refresh" ;;
    "Stop Preview") cmd="stop" ;;
    *) exit 0 ;;
esac

if ! OUTPUT="$("$SCRIPT" "$cmd" 2>&1)"; then
    osascript - "$OUTPUT" <<'APPLESCRIPT' >/dev/null 2>&1 || true
on run argv
    display alert "PPMS Preview Error" message (item 1 of argv) as critical
end run
APPLESCRIPT
    exit 1
fi

if [[ "$cmd" == "stop" ]]; then
    osascript -e 'display notification "Isolated PPMS preview containers stopped." with title "PPMS Preview"' >/dev/null 2>&1 || true
fi
LAUNCHER

chmod +x "$MACOS_DIR/ppms-preview-launcher"
touch "$APP_PATH"
LSREGISTER="/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"
if [[ -x "$LSREGISTER" ]]; then
    "$LSREGISTER" -f "$APP_PATH" >/dev/null 2>&1 || true
fi

echo "Installed macOS launcher: $APP_PATH"
echo "Configured checkout:      $CHECKOUT_DIR ($CONFIG_FILE)"
echo "No login item or auto-start was configured. Drag the app to your Dock if desired."

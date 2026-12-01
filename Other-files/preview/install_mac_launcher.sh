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

MACOS_PLIST_HELPER="/usr/libexec/PlistBuddy"
if ! command -v osacompile >/dev/null 2>&1 || ! command -v codesign >/dev/null 2>&1 || [[ ! -x "$MACOS_PLIST_HELPER" ]]; then
    echo "macOS osacompile, codesign, and PlistBuddy are required." >&2
    exit 1
fi

BUILD_TMP="$(mktemp -d)"
cleanup() {
    rm -rf "$BUILD_TMP"
}
trap cleanup EXIT

TMP_APP="$BUILD_TMP/PPMS Preview.app"
APPLESCRIPT_SRC="$BUILD_TMP/launcher.applescript"

cat > "$APPLESCRIPT_SRC" <<'APPLESCRIPT'
on run
    set checkoutPath to do shell script "f=\"$HOME/.config/ppms-preview/checkout_path\"; [ -f \"$f\" ] && tr -d '\\r\\n' < \"$f\" || true"
    set scriptValid to false
    if checkoutPath is not "" then
        set scriptValid to (do shell script "test -x " & quoted form of (checkoutPath & "/Other-files/preview/preview.sh") & " && echo ok || true") is "ok"
    end if

    if not scriptValid then
        try
            set chosenFolder to choose folder with prompt "Select your Transport-PPMS checkout folder:"
            set checkoutPath to POSIX path of chosenFolder
            if checkoutPath ends with "/" and length of checkoutPath > 1 then
                set checkoutPath to text 1 thru -2 of checkoutPath
            end if
        on error number -128
            return
        end try

        set scriptValid to (do shell script "test -x " & quoted form of (checkoutPath & "/Other-files/preview/preview.sh") & " && echo ok || true") is "ok"
        if not scriptValid then
            display alert "PPMS Preview Error" message "Valid Transport-PPMS checkout with Other-files/preview/preview.sh was not selected." as critical
            return
        end if

        do shell script "mkdir -p \"$HOME/.config/ppms-preview\" && printf '%s\\n' " & quoted form of checkoutPath & " > \"$HOME/.config/ppms-preview/checkout_path\""
    end if

    try
        set dlg to display dialog ("PPMS Isolated Local Preview" & return & "Checkout: " & checkoutPath) ¬
            buttons {"Stop Preview", "Refresh Preview", "Open Preview"} ¬
            default button "Open Preview" ¬
            with title "PPMS Preview"
        set actionName to button returned of dlg
    on error number -128
        return
    end try

    if actionName is "Open Preview" then
        set cmd to "open"
    else if actionName is "Refresh Preview" then
        set cmd to "refresh"
    else if actionName is "Stop Preview" then
        set cmd to "stop"
    else
        return
    end if

    set cmdArgs to quoted form of cmd
    if cmd is "stop" then
        set cmdArgs to quoted form of "stop" & " --quit-idle-docker"
    end if

    set scriptPath to checkoutPath & "/Other-files/preview/preview.sh"
    try
        set cmdOutput to do shell script "export PATH=\"/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:${PATH:-}\"; " & quoted form of scriptPath & " " & cmdArgs & " 2>&1"
    on error errMsg
        display alert "PPMS Preview Error" message errMsg as critical
        return
    end try

    if cmd is "stop" then
        set stopSummary to cmdOutput
        if stopSummary is "" then
            set stopSummary to "Isolated PPMS preview containers stopped."
        end if
        display notification stopSummary with title "PPMS Preview"
    end if
end run
APPLESCRIPT

osacompile -o "$TMP_APP" "$APPLESCRIPT_SRC"

INFO_PLIST="$TMP_APP/Contents/Info.plist"
set_plist_string() {
    local key="$1"
    local value="$2"
    if "$MACOS_PLIST_HELPER" -c "Print :$key" "$INFO_PLIST" >/dev/null 2>&1; then
        "$MACOS_PLIST_HELPER" -c "Set :$key $value" "$INFO_PLIST"
    else
        "$MACOS_PLIST_HELPER" -c "Add :$key string $value" "$INFO_PLIST"
    fi
}

set_plist_string "CFBundleIdentifier" "local.transport.ppms.preview"
set_plist_string "CFBundleName" "PPMS Preview"
set_plist_string "CFBundleShortVersionString" "1.0"
set_plist_string "NSDownloadsFolderUsageDescription" "PPMS Preview needs access to your Downloads folder to run the preview scripts in your Transport-PPMS checkout."

ICON_SRC="$CHECKOUT_DIR/Other-files/assets/Transport_PPMS_macos_icon.png"
if [[ -f "$ICON_SRC" ]] && command -v sips >/dev/null 2>&1 && command -v iconutil >/dev/null 2>&1; then
    ICONSET_DIR="$BUILD_TMP/PPMSPreview.iconset"
    mkdir -p "$ICONSET_DIR"
    for size in 16 32 128 256 512; do
        sips -z "$size" "$size" "$ICON_SRC" --out "$ICONSET_DIR/icon_${size}x${size}.png" >/dev/null
        size2=$((size * 2))
        sips -z "$size2" "$size2" "$ICON_SRC" --out "$ICONSET_DIR/icon_${size}x${size}@2x.png" >/dev/null
    done
    if iconutil -c icns "$ICONSET_DIR" -o "$TMP_APP/Contents/Resources/PPMSPreview.icns" >/dev/null 2>&1; then
        # The applet's stock Assets.car would shadow the icns on recent macOS.
        rm -f "$TMP_APP/Contents/Resources/applet.icns" "$TMP_APP/Contents/Resources/Assets.car"
        set_plist_string "CFBundleIconFile" "PPMSPreview"
        "$MACOS_PLIST_HELPER" -c "Delete :CFBundleIconName" "$INFO_PLIST" >/dev/null 2>&1 || true
    fi
fi

codesign --force --deep --sign - "$TMP_APP"
codesign --verify --deep --strict "$TMP_APP"

mkdir -p "$(dirname "$APP_PATH")"
rm -rf "$APP_PATH"
mv "$TMP_APP" "$APP_PATH"
touch "$APP_PATH"
LSREGISTER="/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"
if [[ -x "$LSREGISTER" ]]; then
    "$LSREGISTER" -f "$APP_PATH" >/dev/null 2>&1 || true
fi

echo "Installed macOS launcher: $APP_PATH"
echo "Configured checkout:      $CHECKOUT_DIR ($CONFIG_FILE)"
echo "No login item or auto-start was configured. Drag the app to your Dock if desired."

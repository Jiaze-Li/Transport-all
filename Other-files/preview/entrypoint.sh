#!/bin/sh
set -eu

DISPLAY_NUM="${PPMS_PREVIEW_DISPLAY:-:99}"
SCREEN_GEOM="${PPMS_PREVIEW_SCREEN:-1920x1080x24}"
SCRATCH_DIR="${PPMS_PREVIEW_SCRATCH_DIR:-/scratch}"
export DISPLAY="$DISPLAY_NUM"
export HOME="$SCRATCH_DIR/home"
mkdir -p "$HOME" "$SCRATCH_DIR"

Xvfb "$DISPLAY_NUM" -screen 0 "$SCREEN_GEOM" -dpi 96 -nolisten tcp &
XVFB_PID=$!

cleanup() {
    kill "$APP_PID" "$WS_PID" "$VNC_PID" "$WM_PID" "$XVFB_PID" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

# Wait briefly for Xvfb socket
i=0
while [ "$i" -lt 30 ]; do
    if [ -S "/tmp/.X11-unix/X${DISPLAY_NUM#:}" ]; then
        break
    fi
    i=$((i + 1))
    sleep 0.1
done

openbox &
WM_PID=$!

x11vnc -display "$DISPLAY_NUM" -localhost -nopw -forever -shared -rfbport 5900 -quiet &
VNC_PID=$!

websockify --web=/usr/share/novnc 0.0.0.0:6080 127.0.0.1:5900 &
WS_PID=$!

MOCK_FLAG=""
if [ "${PPMS_PREVIEW_MOCK_CONNECTED:-0}" = "1" ]; then
    MOCK_FLAG="--mock-connected"
fi

python3 -m transport.ppms.preview --scratch-dir "$SCRATCH_DIR" $MOCK_FLAG &
APP_PID=$!

wait "$APP_PID"

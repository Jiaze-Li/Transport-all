#!/bin/sh
set -eu

DISPLAY_NUM="${PPMS_PREVIEW_DISPLAY:-:99}"
SCREEN_GEOM="${PPMS_PREVIEW_SCREEN:-1920x1080x24}"
SCRATCH_DIR="${PPMS_PREVIEW_SCRATCH_DIR:-/scratch}"
SOCK_PATH="${PPMS_PREVIEW_SOCK_PATH:-/run/ppms-preview/novnc.sock}"
export DISPLAY="$DISPLAY_NUM"
export HOME="$SCRATCH_DIR/home"
mkdir -p "$HOME" "$SCRATCH_DIR" "$(dirname "$SOCK_PATH")"

# Mandatory startup isolation self-check: refuse to start if any guard fails.
python3 - <<'PY'
import socket
import sys
from pathlib import Path

# 1. /app must be read-only
try:
    Path("/app/.preview_write_test").write_text("x", encoding="utf-8")
    print("ISOLATION FAIL: /app is writable", file=sys.stderr)
    sys.exit(1)
except OSError:
    pass

# 2. No non-loopback routes should exist (--network none)
route_file = Path("/proc/net/route")
if route_file.is_file():
    lines = [ln.strip() for ln in route_file.read_text(encoding="utf-8").splitlines()[1:] if ln.strip()]
    if lines:
        print(f"ISOLATION FAIL: unexpected network routes present: {lines}", file=sys.stderr)
        sys.exit(1)

# 3. Outbound connections to controlled test endpoints must fail (no real lab IPs)
for host, port in (("192.0.2.1", 80), ("host.docker.internal", 80)):
    try:
        s = socket.create_connection((host, port), timeout=1.0)
        s.close()
        print(f"ISOLATION FAIL: outbound connection succeeded to {host}:{port}", file=sys.stderr)
        sys.exit(1)
    except OSError:
        pass

# 4. Hardware driver modules must be blocked by preview import guard
from transport.ppms.preview import PreviewIsolationError, install_preview_hardware_guard

install_preview_hardware_guard()
for mod in ("pyvisa", "zhinst", "MultiPyVu", "clr", "pythonnet", "System"):
    try:
        __import__(mod)
        print(f"ISOLATION FAIL: hardware module {mod} was importable", file=sys.stderr)
        sys.exit(1)
    except PreviewIsolationError:
        pass
PY

Xvfb "$DISPLAY_NUM" -screen 0 "$SCREEN_GEOM" -dpi 96 -nolisten tcp &
XVFB_PID=$!

cleanup() {
    kill "$APP_PID" "$BRIDGE_PID" "$WS_PID" "$VNC_PID" "$WM_PID" "$XVFB_PID" 2>/dev/null || true
    rm -f "$SOCK_PATH" 2>/dev/null || true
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

websockify --web=/usr/share/novnc 127.0.0.1:6080 127.0.0.1:5900 &
WS_PID=$!

# Expose loopback-only noVNC over a Unix domain socket for the proxy container.
python3 - "$SOCK_PATH" <<'PY' &
import os
import socket
import sys
import threading

sock_path = sys.argv[1]
try:
    os.unlink(sock_path)
except FileNotFoundError:
    pass

def pipe(src, dst):
    try:
        while True:
            data = src.recv(65536)
            if not data:
                break
            dst.sendall(data)
    except OSError:
        pass
    finally:
        for s in (src, dst):
            try:
                s.close()
            except OSError:
                pass

srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
srv.bind(sock_path)
os.chmod(sock_path, 0o660)
srv.listen(32)
while True:
    client, _ = srv.accept()
    try:
        upstream = socket.create_connection(("127.0.0.1", 6080), timeout=5)
        upstream.settimeout(None)
    except OSError:
        client.close()
        continue
    threading.Thread(target=pipe, args=(client, upstream), daemon=True).start()
    threading.Thread(target=pipe, args=(upstream, client), daemon=True).start()
PY
BRIDGE_PID=$!

MOCK_FLAG=""
if [ "${PPMS_PREVIEW_MOCK_CONNECTED:-0}" = "1" ]; then
    MOCK_FLAG="--mock-connected"
fi

python3 -m transport.ppms.preview --scratch-dir "$SCRATCH_DIR" $MOCK_FLAG &
APP_PID=$!

wait "$APP_PID"

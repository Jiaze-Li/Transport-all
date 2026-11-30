#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
IMAGE_NAME="${PPMS_PREVIEW_IMAGE:-transport-ppms-preview:local}"
SOCK_VOL="${PPMS_PREVIEW_SOCK_VOL:-ppms-preview-sock}"
APP_CONTAINER="${PPMS_PREVIEW_APP_CONTAINER:-ppms-preview-app}"
PROXY_CONTAINER="${PPMS_PREVIEW_PROXY_CONTAINER:-ppms-preview-proxy}"
PORT="${PPMS_PREVIEW_PORT:-6080}"
SCRATCH_DIR="${PPMS_PREVIEW_SCRATCH_DIR:-$SCRIPT_DIR/.scratch}"

usage() {
    cat <<EOF
Usage: $(basename "$0") <command> [options]

Commands:
  start [--mock-connected]    Build if needed and start isolated preview
  stop                        Stop and remove preview containers and socket volume
  rebuild [--mock-connected]  Rebuild image from current checkout and restart
  status                      Show container status, browser URL, and context path
  verify-isolation            Verify --network none, read-only /app, and import guard
EOF
}

ensure_image() {
    local rev
    rev="$(git -C "$REPO_ROOT" rev-parse --short HEAD 2>/dev/null || echo unknown)"
    if [[ -n "$(git -C "$REPO_ROOT" status --porcelain 2>/dev/null || true)" ]]; then
        rev="${rev}-dirty"
    fi
    export PPMS_PREVIEW_REVISION="$rev"
    if ! docker image inspect "$IMAGE_NAME" >/dev/null 2>&1; then
        docker build -t "$IMAGE_NAME" -f "$SCRIPT_DIR/Dockerfile" "$REPO_ROOT"
    fi
}

stop_preview() {
    docker rm -f "$PROXY_CONTAINER" "$APP_CONTAINER" >/dev/null 2>&1 || true
    docker volume rm "$SOCK_VOL" >/dev/null 2>&1 || true
}

start_preview() {
    local mock_connected="0"
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --mock-connected) mock_connected="1"; shift ;;
            *) echo "Unknown option: $1" >&2; exit 2 ;;
        esac
    done

    ensure_image
    stop_preview
    mkdir -p "$SCRATCH_DIR"
    docker volume create "$SOCK_VOL" >/dev/null

    local rev
    rev="${PPMS_PREVIEW_REVISION:-$(git -C "$REPO_ROOT" rev-parse --short HEAD 2>/dev/null || echo unknown)}"

    # --network none gives kernel-level zero-network isolation (loopback only).
    # entrypoint.sh runs a mandatory isolation self-check before starting the UI.
    docker run -d \
        --name "$APP_CONTAINER" \
        --network none \
        --read-only \
        --tmpfs /tmp:rw,noexec,nosuid \
        --cap-drop=ALL \
        --security-opt=no-new-privileges:true \
        -e PPMS_PREVIEW_REVISION="$rev" \
        -e PPMS_PREVIEW_MOCK_CONNECTED="$mock_connected" \
        -e PPMS_PREVIEW_SCRATCH_DIR=/scratch \
        -e PPMS_PREVIEW_SOCK_PATH=/run/ppms-preview/novnc.sock \
        -v "$REPO_ROOT:/app:ro" \
        -v "$SCRATCH_DIR:/scratch:rw" \
        -v "$SOCK_VOL:/run/ppms-preview:rw" \
        "$IMAGE_NAME" >/dev/null

    sleep 1
    if [[ "$(docker inspect -f '{{.State.Running}}' "$APP_CONTAINER" 2>/dev/null || echo false)" != "true" ]]; then
        echo "PPMS preview failed startup isolation or initialization:" >&2
        docker logs "$APP_CONTAINER" >&2 || true
        stop_preview
        exit 1
    fi

    # Loopback-only proxy container forwarding 127.0.0.1:$PORT <-> Unix socket.
    docker run -d \
        --name "$PROXY_CONTAINER" \
        --read-only \
        --cap-drop=ALL \
        --security-opt=no-new-privileges:true \
        --entrypoint python3 \
        -p "127.0.0.1:${PORT}:6080" \
        -v "$SOCK_VOL:/run/ppms-preview:rw" \
        "$IMAGE_NAME" \
        -c '
import socket, threading
SOCK_PATH = "/run/ppms-preview/novnc.sock"
def pipe(src, dst):
    try:
        while data := src.recv(65536):
            dst.sendall(data)
    except OSError:
        pass
    finally:
        for s in (src, dst):
            try: s.close()
            except OSError: pass
srv = socket.socket()
srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
srv.bind(("0.0.0.0", 6080))
srv.listen(32)
while True:
    c, _ = srv.accept()
    try:
        u = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        u.connect(SOCK_PATH)
    except OSError:
        c.close()
        continue
    threading.Thread(target=pipe, args=(c, u), daemon=True).start()
    threading.Thread(target=pipe, args=(u, c), daemon=True).start()
' >/dev/null

    echo "PPMS preview started (rev $rev)."
    echo "Open in browser: http://127.0.0.1:${PORT}/vnc.html?autoconnect=1&resize=scale"
    echo "UI context file: $SCRATCH_DIR/preview_state.json"
}

verify_isolation() {
    docker exec "$APP_CONTAINER" python3 -c '
import socket, sys
from pathlib import Path

try:
    Path("/app/.preview_write_test").write_text("x", encoding="utf-8")
    print("FAIL: /app is writable", file=sys.stderr)
    sys.exit(1)
except OSError:
    print("OK: /app is read-only")

route_file = Path("/proc/net/route")
if route_file.is_file():
    lines = [ln.strip() for ln in route_file.read_text(encoding="utf-8").splitlines()[1:] if ln.strip()]
    if lines:
        print(f"FAIL: unexpected network routes: {lines}", file=sys.stderr)
        sys.exit(1)
    print("OK: no non-loopback network routes (--network none)")

for host, port in (("192.0.2.1", 80), ("host.docker.internal", 80)):
    try:
        s = socket.create_connection((host, port), timeout=1.0)
        s.close()
        print(f"FAIL: outbound connection succeeded to {host}:{port}", file=sys.stderr)
        sys.exit(1)
    except OSError:
        print(f"OK: outbound blocked to {host}:{port}")

from transport.ppms.preview import install_preview_hardware_guard, PreviewIsolationError
install_preview_hardware_guard()
for mod in ("pyvisa", "zhinst", "MultiPyVu", "clr", "pythonnet", "System"):
    try:
        __import__(mod)
        print(f"FAIL: module {mod} was importable", file=sys.stderr)
        sys.exit(1)
    except PreviewIsolationError:
        print(f"OK: hardware module {mod} blocked")
'
}

cmd="${1:-}"
shift || true
case "$cmd" in
    start)
        start_preview "$@"
        ;;
    stop)
        stop_preview
        echo "PPMS preview stopped."
        ;;
    rebuild)
        stop_preview
        docker build -t "$IMAGE_NAME" -f "$SCRIPT_DIR/Dockerfile" "$REPO_ROOT"
        start_preview "$@"
        ;;
    status)
        docker ps --filter "name=ppms-preview-" --format "table {{.Names}}\t{{.Status}}\t{{.Ports}}"
        echo "URL: http://127.0.0.1:${PORT}/vnc.html?autoconnect=1&resize=scale"
        echo "Context: $SCRATCH_DIR/preview_state.json"
        ;;
    verify-isolation)
        verify_isolation
        ;;
    *)
        usage
        exit 2
        ;;
esac

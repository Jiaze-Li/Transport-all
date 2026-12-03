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
CHECKOUT_CONFIG_FILE="${PPMS_PREVIEW_CONFIG_FILE:-$HOME/.config/ppms-preview/checkout_path}"
PREVIEW_URL="http://127.0.0.1:${PORT}/vnc.html?autoconnect=1&resize=scale"

usage() {
    cat <<EOF
Usage: $(basename "$0") <command> [options]

Commands:
  open [--mock-connected]     Start Docker/preview if needed (auto-rebuild on Dockerfile/entrypoint change) and open browser
  refresh [--mock-connected]  Safely fast-forward clean primary baseline (local-only on dev worktrees), restart, and open browser
  start [--mock-connected]    Build if needed and start isolated preview
  stop [--quit-idle-docker]   Stop and remove preview containers and socket volume (optionally quit idle Docker Desktop)
  use [path]                  Select the active Transport-PPMS worktree for the desktop launcher (default: current checkout)
  rebuild [--mock-connected]  Force image rebuild from current checkout and restart
  status                      Show container status, browser URL, and context path
  verify-isolation            Verify --network none, read-only /app, and import guard
EOF
}

build_fingerprint() {
    python3 - "$SCRIPT_DIR/Dockerfile" "$SCRIPT_DIR/entrypoint.sh" <<'PY'
import hashlib, sys
from pathlib import Path
h = hashlib.sha256()
for path in sys.argv[1:]:
    h.update(Path(path).read_bytes())
print(h.hexdigest()[:16])
PY
}

source_fingerprint() {
    python3 - "$REPO_ROOT" <<'PY'
import hashlib, sys
from pathlib import Path
root = Path(sys.argv[1])
h = hashlib.sha256()
files = []
entry = root / "Transport_PPMS.py"
if entry.is_file():
    files.append(entry)
transport_dir = root / "transport"
if transport_dir.is_dir():
    files.extend(sorted(p for p in transport_dir.rglob("*.py") if p.is_file()))
for path in files:
    h.update(path.relative_to(root).as_posix().encode("utf-8"))
    h.update(b"\0")
    h.update(path.read_bytes())
print(h.hexdigest()[:16])
PY
}

current_revision() {
    local rev
    rev="$(git -C "$REPO_ROOT" rev-parse --short HEAD 2>/dev/null || echo unknown)"
    if [[ -n "$(git -C "$REPO_ROOT" status --porcelain 2>/dev/null || true)" ]]; then
        rev="${rev}-dirty"
    fi
    echo "$rev"
}

ensure_docker() {
    if docker info >/dev/null 2>&1; then
        return 0
    fi
    if [[ "$(uname -s)" == "Darwin" ]]; then
        if ! open -g -a Docker >/dev/null 2>&1; then
            echo "Could not launch Docker Desktop. Please install or open Docker Desktop." >&2
            exit 1
        fi
        echo "Waiting for Docker Desktop engine..."
        local i=0
        while [[ "$i" -lt 60 ]]; do
            if docker info >/dev/null 2>&1; then
                return 0
            fi
            sleep 1
            i=$((i + 1))
        done
        echo "Docker Desktop engine did not become ready within 60 seconds." >&2
        exit 1
    fi
    echo "Docker daemon is not running." >&2
    exit 1
}

build_image() {
    local fp
    fp="$(build_fingerprint)"
    docker build \
        --label "ppms.preview.build_hash=$fp" \
        -t "$IMAGE_NAME" \
        -f "$SCRIPT_DIR/Dockerfile" \
        "$REPO_ROOT"
}

ensure_image() {
    local expected_fp current_fp
    expected_fp="$(build_fingerprint)"
    current_fp="$(docker image inspect -f '{{index .Config.Labels "ppms.preview.build_hash"}}' "$IMAGE_NAME" 2>/dev/null || true)"
    if [[ "$current_fp" != "$expected_fp" ]]; then
        echo "Building preview image (fingerprint $expected_fp)..."
        build_image
    fi
}

wait_for_browser_ready() {
    local check_url="http://127.0.0.1:${PORT}/vnc.html"
    local i=0
    while [[ "$i" -lt 30 ]]; do
        if python3 - "$check_url" <<'PY' >/dev/null 2>&1; then
import sys, urllib.request
with urllib.request.urlopen(sys.argv[1], timeout=1.0) as resp:
    sys.exit(0 if resp.status == 200 else 1)
PY
            return 0
        fi
        if [[ "$(docker inspect -f '{{.State.Running}}' "$APP_CONTAINER" 2>/dev/null || echo false)" != "true" ]]; then
            echo "PPMS preview container exited during startup:" >&2
            docker logs "$APP_CONTAINER" >&2 || true
            return 1
        fi
        sleep 0.5
        i=$((i + 1))
    done
    echo "Timed out waiting for noVNC browser endpoint at $check_url" >&2
    docker logs "$APP_CONTAINER" >&2 || true
    return 1
}

open_browser() {
    if [[ "$(uname -s)" == "Darwin" ]]; then
        open "$PREVIEW_URL"
    elif command -v xdg-open >/dev/null 2>&1; then
        xdg-open "$PREVIEW_URL" >/dev/null 2>&1 || true
    fi
}

is_preview_current() {
    local app_running proxy_running expected_fp image_fp container_checkout expected_src container_src
    app_running="$(docker inspect -f '{{.State.Running}}' "$APP_CONTAINER" 2>/dev/null || echo false)"
    proxy_running="$(docker inspect -f '{{.State.Running}}' "$PROXY_CONTAINER" 2>/dev/null || echo false)"
    [[ "$app_running" == "true" && "$proxy_running" == "true" ]] || return 1

    expected_fp="$(build_fingerprint)"
    image_fp="$(docker image inspect -f '{{index .Config.Labels "ppms.preview.build_hash"}}' "$IMAGE_NAME" 2>/dev/null || true)"
    [[ "$image_fp" == "$expected_fp" ]] || return 1

    container_checkout="$(docker inspect -f '{{index .Config.Labels "ppms.preview.checkout"}}' "$APP_CONTAINER" 2>/dev/null || true)"
    [[ "$container_checkout" == "$REPO_ROOT" ]] || return 1

    expected_src="$(source_fingerprint)"
    container_src="$(docker inspect -f '{{index .Config.Labels "ppms.preview.source_hash"}}' "$APP_CONTAINER" 2>/dev/null || true)"
    [[ "$container_src" == "$expected_src" ]] || return 1

    python3 - "http://127.0.0.1:${PORT}/vnc.html" <<'PY' >/dev/null 2>&1
import sys, urllib.request
with urllib.request.urlopen(sys.argv[1], timeout=1.0) as resp:
    sys.exit(0 if resp.status == 200 else 1)
PY
}

stop_preview() {
    local existing_containers remaining_containers existing_volumes remaining_volumes
    if ! existing_containers="$(docker ps -a --format '{{.Names}}')"; then
        return 1
    fi
    for name in "$PROXY_CONTAINER" "$APP_CONTAINER"; do
        if printf '%s\n' "$existing_containers" | grep -Fxq "$name"; then
            docker rm -f "$name" >/dev/null
        fi
    done
    if ! remaining_containers="$(docker ps -a --format '{{.Names}}')"; then
        return 1
    fi
    for name in "$PROXY_CONTAINER" "$APP_CONTAINER"; do
        if printf '%s\n' "$remaining_containers" | grep -Fxq "$name"; then
            echo "Failed to remove preview container: $name" >&2
            return 1
        fi
    done

    if ! existing_volumes="$(docker volume ls --format '{{.Name}}')"; then
        return 1
    fi
    if printf '%s\n' "$existing_volumes" | grep -Fxq "$SOCK_VOL"; then
        docker volume rm "$SOCK_VOL" >/dev/null
    fi
    if ! remaining_volumes="$(docker volume ls --format '{{.Name}}')"; then
        return 1
    fi
    if printf '%s\n' "$remaining_volumes" | grep -Fxq "$SOCK_VOL"; then
        echo "Failed to remove preview socket volume: $SOCK_VOL" >&2
        return 1
    fi
}

quit_idle_docker_desktop() {
    if [[ "$(uname -s)" != "Darwin" ]]; then
        echo "PPMS preview stopped."
        return 0
    fi
    if [[ -n "${DOCKER_HOST:-}" && "${DOCKER_HOST}" != unix://* ]]; then
        echo "PPMS preview stopped. Non-local DOCKER_HOST (${DOCKER_HOST}); leaving Docker running."
        return 0
    fi
    local ctx_name ctx_host docker_os running_containers
    ctx_name="$(docker context show 2>/dev/null || true)"
    ctx_host="$(docker context inspect "$ctx_name" --format '{{.Endpoints.docker.Host}}' 2>/dev/null || true)"
    if [[ -z "$ctx_name" || -z "$ctx_host" || "$ctx_host" != unix://* ]]; then
        echo "PPMS preview stopped. Docker context is not a local Unix socket; leaving Docker running."
        return 0
    fi
    docker_os="$(docker info --format '{{.OperatingSystem}}' 2>/dev/null || true)"
    if [[ "$docker_os" != "Docker Desktop" ]]; then
        echo "PPMS preview stopped. Active Docker engine is not Docker Desktop; leaving Docker running."
        return 0
    fi
    if ! running_containers="$(docker ps -q 2>/dev/null)"; then
        echo "PPMS preview stopped, but could not verify remaining containers; leaving Docker Desktop running."
        return 0
    fi
    if [[ -n "$running_containers" ]]; then
        echo "PPMS preview stopped. Other containers are still running; leaving Docker Desktop running."
        return 0
    fi
    if osascript -e 'tell application id "com.docker.docker" to quit' >/dev/null 2>&1; then
        echo "PPMS preview stopped and Docker Desktop quit (no other running containers)."
    else
        echo "PPMS preview stopped, but failed to quit Docker Desktop; Docker is still running."
    fi
}

use_checkout() {
    local target="${1:-$REPO_ROOT}"
    if [[ ! -d "$target" ]]; then
        echo "Checkout directory does not exist: $target" >&2
        exit 1
    fi
    target="$(cd "$target" && pwd)"
    if [[ ! -x "$target/Other-files/preview/preview.sh" ]] || [[ ! -f "$target/Transport_PPMS.py" ]]; then
        echo "Invalid Transport-PPMS checkout (missing Transport_PPMS.py or executable Other-files/preview/preview.sh): $target" >&2
        exit 1
    fi
    local cfg_dir tmp_cfg
    cfg_dir="$(dirname "$CHECKOUT_CONFIG_FILE")"
    mkdir -p "$cfg_dir"
    tmp_cfg="$(mktemp "$cfg_dir/.checkout_path.XXXXXX")"
    printf '%s\n' "$target" > "$tmp_cfg"
    mv "$tmp_cfg" "$CHECKOUT_CONFIG_FILE"
    echo "Selected PPMS preview checkout: $target"
}

start_preview() {
    local mock_connected="0"
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --mock-connected) mock_connected="1"; shift ;;
            *) echo "Unknown option: $1" >&2; exit 2 ;;
        esac
    done

    ensure_docker
    ensure_image
    stop_preview
    mkdir -p "$SCRATCH_DIR"
    docker volume create "$SOCK_VOL" >/dev/null

    local rev src_fp
    rev="$(current_revision)"
    src_fp="$(source_fingerprint)"

    # --network none gives kernel-level zero-network isolation (loopback only).
    # entrypoint.sh runs a mandatory isolation self-check before starting the UI.
    docker run -d \
        --name "$APP_CONTAINER" \
        --network none \
        --read-only \
        --tmpfs /tmp:rw,noexec,nosuid \
        --cap-drop=ALL \
        --security-opt=no-new-privileges:true \
        --label "ppms.preview.checkout=$REPO_ROOT" \
        --label "ppms.preview.source_hash=$src_fp" \
        -e PPMS_PREVIEW_REVISION="$rev" \
        -e PPMS_PREVIEW_MOCK_CONNECTED="$mock_connected" \
        -e PPMS_PREVIEW_SCRATCH_DIR=/scratch \
        -e PPMS_PREVIEW_SOCK_PATH=/run/ppms-preview/novnc.sock \
        -v "$REPO_ROOT:/app:ro" \
        -v "$SCRATCH_DIR:/scratch:rw" \
        -v "$SOCK_VOL:/run/ppms-preview:rw" \
        "$IMAGE_NAME" >/dev/null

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

    if ! wait_for_browser_ready; then
        stop_preview
        exit 1
    fi

    echo "PPMS preview started (rev $rev)."
    echo "Open in browser: $PREVIEW_URL"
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

refresh_preview() {
    if [[ "${PPMS_PREVIEW_REFRESH_SYNCED:-0}" != "1" ]]; then
        local sync_json sync_rc sync_status sync_msg
        set +e
        sync_json="$(python3 "$SCRIPT_DIR/refresh_sync.py" --repo "$REPO_ROOT" --json)"
        sync_rc=$?
        set -e

        if [[ -n "$sync_json" ]]; then
            sync_status="$(python3 -c 'import json,sys; print(json.load(sys.stdin).get("status") or "")' <<<"$sync_json" 2>/dev/null || true)"
            sync_msg="$(python3 -c 'import json,sys; print(json.load(sys.stdin).get("message") or "")' <<<"$sync_json" 2>/dev/null || true)"
        else
            sync_status=""
            sync_msg=""
        fi

        if [[ "$sync_rc" -ne 0 ]]; then
            if [[ -n "$sync_msg" ]]; then
                echo "$sync_msg" >&2
            else
                echo "Refresh blocked: baseline sync check failed." >&2
            fi
            exit 1
        fi

        if [[ -n "$sync_msg" ]]; then
            echo "$sync_msg"
        fi

        if [[ "$sync_status" == "updated" ]]; then
            PPMS_PREVIEW_REFRESH_SYNCED=1 exec "$REPO_ROOT/Other-files/preview/preview.sh" refresh "$@"
        fi
    fi

    start_preview "$@"
    open_browser
}

cmd="${1:-}"
shift || true
case "$cmd" in
    open)
        ensure_docker
        if is_preview_current; then
            echo "PPMS preview is already running and current."
        else
            start_preview "$@"
        fi
        open_browser
        ;;
    refresh)
        refresh_preview "$@"
        ;;
    start)
        start_preview "$@"
        ;;
    stop)
        quit_idle="0"
        while [[ $# -gt 0 ]]; do
            case "$1" in
                --quit-idle-docker) quit_idle="1"; shift ;;
                *) echo "Unknown option: $1" >&2; exit 2 ;;
            esac
        done
        if ! docker info >/dev/null 2>&1; then
            echo "Docker is not running; PPMS preview is already stopped."
            exit 0
        fi
        stop_preview
        if [[ "$quit_idle" == "1" ]]; then
            quit_idle_docker_desktop
        else
            echo "PPMS preview stopped."
        fi
        ;;
    use)
        if [[ $# -gt 1 ]]; then
            echo "Usage: $(basename "$0") use [path]" >&2
            exit 2
        fi
        use_checkout "${1:-$REPO_ROOT}"
        ;;
    rebuild)
        ensure_docker
        stop_preview
        build_image
        start_preview "$@"
        ;;
    status)
        docker ps --filter "name=ppms-preview-" --format "table {{.Names}}\t{{.Status}}\t{{.Ports}}"
        echo "URL: $PREVIEW_URL"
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

# Local PPMS UI Preview

Isolated browser-based preview of the real `Transport_PPMS` Tkinter UI for local interactive requirement discussion on macOS.

The laboratory Windows PC is production-only and is never accessed, configured, or used by this workflow.

## Quick start (on developer Mac with Docker)

### Option A: macOS Desktop / Dock shortcut (recommended for daily use)

Install the lightweight `.app` shortcut once, pointing it at your main `Transport-PPMS` checkout (not a temporary PR worktree):

```bash
./Other-files/preview/install_mac_launcher.sh /path/to/Transport-PPMS
```

This creates `~/Desktop/PPMS Preview.app` (which you can drag to the Dock) and stores the checkout path in `~/.config/ppms-preview/checkout_path`. No login item, background daemon, or auto-start is installed.

Double-clicking **PPMS Preview.app** offers three actions:
- **Open Preview**: starts Docker Desktop if needed, waits for its engine, automatically builds/rebuilds the image only if `Dockerfile` or `entrypoint.sh` changed, starts the isolated preview if not already current, verifies browser readiness, and opens `http://127.0.0.1:6080/vnc.html?autoconnect=1&resize=scale`. If already healthy and current, it simply opens the browser.
- **Refresh Preview**:
  - When the selected checkout is the clean, non-detached primary `Transport-PPMS` baseline worktree with no in-progress Git operation and a verified `Jiaze-Li/Transport-all` remote, `refresh` fetches `Transport-PPMS` from that fork on the host, updates strictly by fast-forward (never merge commit, rebase, reset, stash, force, branch switch, or push), restarts the isolated preview from the updated source (re-executing `preview.sh` once if it changed), and opens the browser. If blocked (dirty worktree, ahead/diverged, wrong/unverified remote, fetch failure, or active Git operation), it preserves local files and any running preview and reports the reason through the launcher error alert.
  - When the selected checkout is a development/PR worktree, a non-`Transport-PPMS` branch, or detached HEAD, `refresh` restarts against the selected local code only without mutating Git or switching checkouts.
  - `Open Preview`, `Start`, `Stop`, and `Rebuild` never perform remote Git sync. Network access is limited to the host-side `Refresh Preview` sync; the preview container stays `--network none`.
- **Stop Preview**: stops and removes only `ppms-preview-app`, `ppms-preview-proxy`, and `ppms-preview-sock`, and gracefully quits local Docker Desktop if no other running containers remain (leaving Docker running if other containers exist or status/context is uncertain, and never launching Docker if already stopped).

To switch the permanent desktop launcher to a different worktree without reinstalling `PPMS Preview.app`:

```bash
./Other-files/preview/preview.sh use [path]
```

### Preview handoff before human acceptance

For any PR whose acceptance involves interactive or observable Preview behavior:
1. Select the clean task worktree at the exact submitted PR HEAD with `./Other-files/preview/preview.sh use <task-worktree>` before asking for human acceptance (no merge required to preview a PR).
2. The user clicks **Refresh Preview** in **PPMS Preview.app** to inspect the PR's revision and acceptance behavior.
3. After separately authorized merge, retarget the launcher back to the primary `Transport-PPMS` baseline checkout with `./Other-files/preview/preview.sh use <baseline-checkout>` before removing the task worktree.

### Option B: CLI (implementation & debugging)

```bash
# Open (starts Docker/preview if needed, auto-rebuilds on build-input change, opens browser)
./Other-files/preview/preview.sh open

# Refresh against current checkout (safe baseline fast-forward or local-only dev refresh)
./Other-files/preview/preview.sh refresh

# Start isolated preview (disconnected mock instruments by default, or --mock-connected)
./Other-files/preview/preview.sh start

# Inspect / verify / stop
./Other-files/preview/preview.sh status
./Other-files/preview/preview.sh verify-isolation
./Other-files/preview/preview.sh rebuild [--mock-connected]
./Other-files/preview/preview.sh stop
```

## Architecture and isolation

1. **Opt-in composition seam (`transport/ppms/preview.py`)**
   - Production `Transport_PPMS.py` / `transport.ppms.app.main()` / `AppShell(root)` retain their exact production behavior.
   - Preview is launched explicitly via `python3 -m transport.ppms.preview`.
   - When active, `AppShell` displays a prominent amber banner (`PREVIEW MODE — ISOLATED MOCK INSTRUMENTS (NO HARDWARE ACCESS) | rev <sha>`), and a `Connect Mock` / `Disconnect Mock` toggle. The UI context is exported automatically to `preview_state.json`; there is no manual copy button.
2. **Code-level fail-closed hardware isolation**
   - `install_preview_hardware_guard()` installs a `sys.meta_path` import blocker that rejects `pyvisa`, `zhinst`, `MultiPyVu`, `clr`, `pythonnet`, and `System`.
   - `PPMSAppState` controllers are replaced with `PreviewEnvironmentController`, `PreviewVisaController`, and `PreviewZurichController`. Any unknown or unsupported attribute/method raises `PreviewUnsupportedError` (fail closed, no fallback to real controllers).
   - Disposable preview files (Helium history CSV, `preview_state.json`) are directed to `--scratch-dir` (`/scratch` in container, `Other-files/preview/.scratch/` on host).
3. **Container-level runtime isolation**
   - `ppms-preview-app` runs as non-root (`uid 1000`) with `--network none` (loopback only — zero eth0, zero gateway, zero host/LAN/internet route), `--read-only` root filesystem, `--cap-drop=ALL`, `--security-opt=no-new-privileges:true`, read-only repo mount (`/app:ro`), and writable scratch mount (`/scratch:rw`).
   - `entrypoint.sh` runs an automatic startup isolation self-check (verifying `/app` is read-only, `/proc/net/route` has no non-loopback routes, outbound connections to controlled test endpoints `192.0.2.1:80` / `host.docker.internal:80` fail, and `install_preview_hardware_guard()` blocks hardware modules) and refuses to start if any check fails.
   - A separate `ppms-preview-proxy` container mounts only the shared Unix socket volume (`ppms-preview-sock`), binds `127.0.0.1:6080` (loopback only), and forwards noVNC traffic over the Unix socket to `ppms-preview-app`.

## Supported interactions, mock states, and unsupported actions

- **Supported**:
  - Browsing `PPMS` and `Log` tabs.
  - Switching scan modes (`Field`, `Temperature`, `Field+Temperature`, `Angle`, etc.) and editing parameters.
  - Opening dialogs (`PPMS Macro`, `ConnectionOverview`, scan start confirmation, folder/stem dialogs).
  - Toggling `Connect Mock` / `Disconnect Mock` in the preview banner or clicking individual Connect/Disconnect buttons to inspect enabled vs. disabled control states.
  - Automatic export of the lightweight UI context snapshot (`preview_state.json`).
- **Mock states**:
  - Mock PPMS environment reports `300.0 K` (`Preview Mock (Stable)`) and `0.0 Oe` (`Preview Mock (Persistent)`), updating in-memory targets if `Set Temp` / `Set Field` is clicked.
  - Mock 6221 / 2400 / SR830-1..3 / Zurich MFLI report `Connected (Preview Mock)` with zeroed sample readbacks.
- **Unsupported (fail closed)**:
  - Live scan execution (`Start Scan` validates parameters and shows confirmation dialogs, then stops with a preview notice before submitting any scan).
  - Macro execution (`PPMS Macro` validates scripts, then stops with a preview notice instead of running hardware commands).
  - Motor movement/debug actions (`_ppms_motor_action` stops with a preview notice).
  - Real instrument discovery, VISA/GPIB/USB/serial I/O, MultiVu/QDInstrument, and Zurich LabOne connections.

## UI context snapshot (`preview_state.json`)

While preview is running, `AppShell` atomically writes `Other-files/preview/.scratch/preview_state.json` every ~1 second with:
- `preview_mode`, `source_revision`, `updated_at`, `mock_connected`
- `current_tab`, `scan_mode`, `open_dialog`
- `visible_selections` (backend, scan mode, lock-in checkboxes, acquisition time, Zurich harmonic/time constant)

## Verification

- Formal automated tests for preview seams and isolation run on GitHub Actions (`Other-files/test_ppms_preview.py`).
- Local manual browser preview validation by the developer is required for visual/interactive acceptance and is marked unverified until performed on the developer's Mac.

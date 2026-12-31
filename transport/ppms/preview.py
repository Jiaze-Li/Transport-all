"""Isolated opt-in preview runtime for local browser-based PPMS UI inspection.

This module provides a fail-closed preview composition seam for ``AppShell``:
- Blocks real instrument driver imports (pyvisa, zhinst, MultiPyVu, pythonnet/clr, System).
- Replaces ``PPMSAppState`` controllers with in-memory mock controllers that
  cannot open network sockets, VISA sessions, DLLs, or subprocess bridges.
- Directs all disposable preview files (Helium CSV, context snapshot) to a
  dedicated scratch directory.
- Exports a lightweight read-only ``preview_state.json`` UI context snapshot
  using atomic writes.
"""

from __future__ import annotations

import argparse
import importlib.abc
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from transport.ppms.controllers.environment import (
    PPMS_DEFAULT_HOST,
    PPMS_DEFAULT_PORT,
)
from transport.ppms.engine.planning import PPMS_SR830_KEYS, PPMS_SR830_LABELS
from transport.ppms.protocol import (
    PPMS_FIELD_APPROACH_DEFAULT,
    PPMS_FIELD_END_MODE_DRIVEN,
    PPMS_FIELD_END_MODE_PERSISTENT,
    PPMS_TEMPERATURE_APPROACH_DEFAULT,
    normalize_ppms_field_command,
    normalize_ppms_temperature_command,
    ppms_field_approach_label,
    ppms_field_mode_label,
    ppms_temperature_approach_label,
)

BLOCKED_HARDWARE_MODULES = frozenset(
    {
        "pyvisa",
        "zhinst",
        "MultiPyVu",
        "clr",
        "pythonnet",
        "System",
    }
)


class PreviewIsolationError(RuntimeError):
    """Raised when preview mode blocks a real hardware driver or endpoint."""


class PreviewUnsupportedError(RuntimeError):
    """Raised when an unknown or unsupported hardware operation is invoked in preview."""


class _HardwareImportBlocker(importlib.abc.MetaPathFinder):
    """Fail-closed sys.meta_path finder blocking real instrument driver imports."""

    def find_spec(self, fullname: str, path=None, target=None):
        root_name = fullname.split(".", 1)[0]
        if root_name in BLOCKED_HARDWARE_MODULES:
            raise PreviewIsolationError(
                f"Blocked real hardware module '{fullname}' in isolated PPMS preview mode"
            )
        return None


_GUARD_LOCK = threading.Lock()
_GUARD_INSTALLED = False


def install_preview_hardware_guard() -> None:
    """Install a process-wide import blocker for real instrument driver packages."""
    global _GUARD_INSTALLED
    with _GUARD_LOCK:
        if not _GUARD_INSTALLED:
            sys.meta_path.insert(0, _HardwareImportBlocker())
            _GUARD_INSTALLED = True


def resolve_source_revision(repo_root: Path | None = None) -> str:
    """Return a short source revision string for the preview banner/context."""
    env_rev = os.environ.get("PPMS_PREVIEW_REVISION", "").strip()
    if env_rev:
        return env_rev
    root = repo_root or Path(__file__).resolve().parents[2]
    try:
        sha = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(root),
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=2.0,
        ).strip()
        return sha or "unknown"
    except Exception:
        return "unknown"


@dataclass(frozen=True)
class PreviewConfig:
    """Configuration for opt-in isolated PPMS UI preview."""

    scratch_dir: Path
    source_revision: str = "unknown"
    mock_connected: bool = False
    context_file: Path | None = None
    _is_preview_config: bool = True

    def resolved_context_file(self) -> Path:
        return self.context_file or (self.scratch_dir / "preview_state.json")


class _PreviewFakeVisaInstrument:
    """In-memory SCPI responder for mock-connecting 6221/2400/SR830 in preview."""

    def __init__(self, label: str) -> None:
        self.label = label
        self._registers: dict[str, str] = {
            "OUTP:LTE": "0",
            "OUTP": "0",
        }

    def write(self, command: str) -> None:
        text = str(command).strip()
        if not text or text == "*CLS":
            return
        parts = text.split(None, 1)
        if len(parts) == 2:
            self._registers[parts[0].upper()] = parts[1].strip()

    def query(self, command: str) -> str:
        text = str(command).strip()
        if text.endswith("?"):
            key = text[:-1].upper()
            return self._registers.get(key, "0")
        return "0"

    def close(self) -> None:
        return None


class PreviewEnvironmentController:
    """Fail-closed mock PPMS environment controller (no network, no DLL, no MultiPyVu)."""

    def __init__(self, logger: Callable[[str], None]) -> None:
        self.logger = logger
        self.lock = threading.RLock()
        self._connected = False
        self.backend = ""
        self.active = None
        self._temperature_k = 300.0
        self._field_oe = 0.0
        self._temperature_status = "Preview Mock (Stable)"
        self._field_status = "Preview Mock (Persistent)"

    @property
    def connected(self) -> bool:
        return self._connected

    def connect(
        self,
        backend: str = "Preview Mock",
        host: str = PPMS_DEFAULT_HOST,
        port: int = PPMS_DEFAULT_PORT,
        dll_path: str = "",
    ) -> dict[str, object]:
        with self.lock:
            self._connected = True
            self.backend = f"Preview Mock ({backend})"
            self.active = None
            self.logger(
                f"[PREVIEW] Mock-connected PPMS environment ({backend}, {host}:{port}; no hardware)"
            )
            return self.read_environment()

    def read_environment(self) -> dict[str, object]:
        with self.lock:
            if not self._connected:
                raise RuntimeError("PPMS preview environment is not connected")
            return {
                "temperature_k": self._temperature_k,
                "temperature_status": self._temperature_status,
                "field_oe": self._field_oe,
                "field_status": self._field_status,
            }

    def set_temperature(
        self,
        target_k: float,
        rate_k_min: float,
        approach_code: int = PPMS_TEMPERATURE_APPROACH_DEFAULT,
    ) -> dict[str, object]:
        with self.lock:
            if not self._connected:
                raise RuntimeError("PPMS preview environment is not connected")
            target_k, rate_k_min, approach_code = normalize_ppms_temperature_command(
                target_k, rate_k_min, approach_code, self._temperature_k
            )
            approach_label = ppms_temperature_approach_label(approach_code)
            self._temperature_k = target_k
            self._temperature_status = f"Preview Mock (Target {target_k:g} K)"
            self.logger(
                f"[PREVIEW] Mock set_temperature: {target_k:g} K @ {rate_k_min:g} K/min "
                f"(approach {approach_code}: {approach_label})"
            )
            return self.read_environment()

    def set_field(
        self,
        target_oe: float,
        rate_oe_s: float,
        approach_code: int = PPMS_FIELD_APPROACH_DEFAULT,
        mode_code: int = PPMS_FIELD_END_MODE_DRIVEN,
    ) -> dict[str, object]:
        with self.lock:
            if not self._connected:
                raise RuntimeError("PPMS preview environment is not connected")
            target_oe, rate_oe_s, approach_code, mode_code = (
                normalize_ppms_field_command(
                    target_oe, rate_oe_s, approach_code, mode_code
                )
            )
            approach_label = ppms_field_approach_label(approach_code)
            mode_label = ppms_field_mode_label(mode_code)
            self._field_oe = target_oe
            self._field_status = (
                "Persistent"
                if mode_code == PPMS_FIELD_END_MODE_PERSISTENT
                else "Stable Driven"
            )
            self.logger(
                f"[PREVIEW] Mock set_field: {target_oe:g} Oe @ {rate_oe_s:g} Oe/s "
                f"(approach {approach_code}: {approach_label}, mode {mode_code}: {mode_label})"
            )
            return self.read_environment()

    def disconnect(self) -> None:
        with self.lock:
            was_connected = self._connected
            self._connected = False
            self.backend = ""
            self.active = None
            if was_connected:
                self.logger("[PREVIEW] Disconnected mock PPMS environment")

    def __getattr__(self, name: str):
        raise PreviewUnsupportedError(
            f"Unsupported PPMS environment operation '{name}' in isolated preview mode"
        )


class PreviewVisaController:
    """Fail-closed mock VISA controller for Keithley 6221 / 2400 / SR830."""

    def __init__(
        self,
        logger: Callable[[str], None],
        label: str,
        instrument_key: str,
    ) -> None:
        self.logger = logger
        self.label = label
        self.instrument_key = instrument_key
        self.lock = threading.RLock()
        self.resource_name = ""
        self.instrument: _PreviewFakeVisaInstrument | None = None

    @property
    def connected(self) -> bool:
        return self.instrument is not None

    def connect(self, resource_name: str) -> str:
        with self.lock:
            self.resource_name = str(resource_name).strip()
            self.instrument = _PreviewFakeVisaInstrument(self.label)
            identity = f"PREVIEW-MOCK,{self.label},{self.resource_name},0.0"
            self.logger(f"[PREVIEW] Mock-connected {self.label}: {self.resource_name}")
            return identity

    def safe_output_off(self) -> None:
        with self.lock:
            if self.instrument is not None:
                self.instrument.write("OUTP OFF")

    def disconnect(self) -> None:
        with self.lock:
            was_connected = self.instrument is not None
            self.instrument = None
            self.resource_name = ""
            if was_connected:
                self.logger(f"[PREVIEW] Disconnected mock {self.label}")

    def __getattr__(self, name: str):
        raise PreviewUnsupportedError(
            f"Unsupported VISA operation '{name}' on {self.label} in isolated preview mode"
        )


class PreviewZurichController:
    """Fail-closed mock Zurich MFLI controller (no zhinst, no DLL, no subprocess, no network)."""

    def __init__(self, logger: Callable[[str], None]) -> None:
        self.logger = logger
        self.lock = threading.RLock()
        self._connected = False
        self.device_id = ""
        self._has_md = True

    @property
    def connected(self) -> bool:
        return self._connected

    @property
    def mfli_connected(self) -> bool:
        return self._connected

    def connect_mfli(self, device_id: str) -> str:
        with self.lock:
            self._connected = True
            self.device_id = str(device_id).strip() or "dev-preview"
            self.logger(f"[PREVIEW] Mock-connected Zurich MFLI: {self.device_id}")
            return f"Preview Mock ({self.device_id})"

    def disconnect_mfli(self) -> None:
        with self.lock:
            was_connected = self._connected
            self._connected = False
            self.device_id = ""
            if was_connected:
                self.logger("[PREVIEW] Disconnected mock Zurich MFLI")

    def mfli_has_multi_demod(self) -> bool:
        return self._has_md

    def configure_mfli(self, *_args, **_kwargs) -> None:
        if not self._connected:
            raise RuntimeError("Zurich MFLI preview is not connected")

    def configure_second_harmonic(self, *_args, **_kwargs) -> None:
        if not self._connected:
            raise RuntimeError("Zurich MFLI preview is not connected")

    def configure_third_harmonic(self, *_args, **_kwargs) -> None:
        if not self._connected:
            raise RuntimeError("Zurich MFLI preview is not connected")

    def disable_unused_ppms_demods(self, *_args, **_kwargs) -> None:
        return None

    def forget_mfli_range_guard(self) -> None:
        return None

    def read_mfli(self, expected_frequency_hz: float = 317.3) -> dict[str, object]:
        if not self._connected:
            raise RuntimeError("Zurich MFLI preview is not connected")
        return {
            "X": 0.0,
            "Y": 0.0,
            "R": 0.0,
            "phase_deg": 0.0,
            "reference_frequency_hz": float(expected_frequency_hz),
            "reference_valid": True,
            "status_text": "Preview Mock",
            "input_overload": False,
            "input_range_v": 1.0,
        }

    def read_stfmr_mfli(
        self,
        expected_frequency_hz: float = 317.3,
        *,
        auto_range: bool = False,
        initial: bool = False,
        attempts: int = 0,
    ) -> dict[str, object]:
        return self.read_mfli(expected_frequency_hz)

    def __getattr__(self, name: str):
        raise PreviewUnsupportedError(
            f"Unsupported Zurich MFLI operation '{name}' in isolated preview mode"
        )


def install_preview_controllers(state, config: PreviewConfig) -> None:
    """Replace all hardware controllers on PPMSAppState with fail-closed preview mocks."""
    install_preview_hardware_guard()
    config.scratch_dir.mkdir(parents=True, exist_ok=True)

    logger = state.logger
    state.ppms_environment_controller = PreviewEnvironmentController(logger)
    state.zurich_controller = PreviewZurichController(logger)
    state.ppms_instrument_controllers = {
        "6221": PreviewVisaController(logger, "Keithley 6221", "6221"),
        "830_a": PreviewVisaController(logger, PPMS_SR830_LABELS["830_a"], "830_a"),
        "830_b": PreviewVisaController(logger, PPMS_SR830_LABELS["830_b"], "830_b"),
        "830_c": PreviewVisaController(logger, PPMS_SR830_LABELS["830_c"], "830_c"),
        "2400": PreviewVisaController(logger, "Keithley 2400", "2400"),
    }


def apply_preview_mock_connection(shell, connected: bool) -> None:
    """Toggle safe mock connected/disconnected state across preview controllers and UI."""
    panel = getattr(shell, "ppms_panel", None)
    state = getattr(shell, "state", None)
    if panel is None or state is None:
        return
    if connected:
        env_result = state.ppms_environment_controller.connect(
            panel.ppms_backend_var.get(),
            panel.ppms_host_var.get().strip(),
            int(panel.ppms_port_var.get() or PPMS_DEFAULT_PORT),
        )
        panel.ppms_connection_var.set("Connected (Preview Mock)")
        panel._apply_ppms_environment_readback(env_result)
        panel._set_ppms_environment_ui(True)
        for key, controller in state.ppms_instrument_controllers.items():
            resource = panel.ppms_resource_vars[key].get().strip()
            controller.connect(resource)
            panel.ppms_device_connection_vars[key].set("Connected (Preview Mock)")
            panel._set_ppms_device_ui(key, True)
        dev_id = panel.zurich_resource.get().strip() or "dev-preview"
        state.zurich_controller.connect_mfli(dev_id)
        panel.zurich_status.set("Connected (Preview Mock)")
        panel.zurich_values.set(
            "X: 0 V    Y: 0 V    R: 0 V    θ: 0.0000°    Ref: 317.3000 Hz"
        )
        panel.shell._set_connection_indicator("zurich", True)
        panel.shell._set_connection_indicator("zurich_reference", True)
        if hasattr(panel, "zurich_connect_button"):
            panel.zurich_connect_button.configure(state="disabled")
        if hasattr(panel, "zurich_disconnect_button"):
            panel.zurich_disconnect_button.configure(state="normal")
        panel._update_ppms_control_ui()
    else:
        state.ppms_environment_controller.disconnect()
        panel.ppms_connection_var.set("Not connected (Preview)")
        panel.ppms_temperature_var.set("-- K")
        panel.ppms_temperature_status_var.set("Status: --")
        panel.ppms_field_var.set("-- Oe")
        panel.ppms_field_status_var.set("Status: --")
        state.last_readback = None
        state.persistent_watch = None
        panel.ppms_control_safety_var.set(False)
        panel._set_ppms_environment_ui(False)
        for key, controller in state.ppms_instrument_controllers.items():
            controller.disconnect()
            panel.ppms_device_connection_vars[key].set("Not connected")
            panel._set_ppms_device_ui(key, False)
        state.zurich_controller.disconnect_mfli()
        panel.zurich_status.set("Not connected")
        panel.zurich_values.set("Not connected")
        panel.shell._set_connection_indicator("zurich", False)
        panel.shell._set_connection_indicator("zurich_reference", False)
        if hasattr(panel, "zurich_connect_button"):
            panel.zurich_connect_button.configure(state="normal")
        if hasattr(panel, "zurich_disconnect_button"):
            panel.zurich_disconnect_button.configure(state="disabled")
        panel._update_ppms_control_ui()


def _safe_tk_get(obj, attr: str, default=None):
    try:
        var = getattr(obj, attr)
        return var.get()
    except Exception:
        return default


def collect_preview_ui_context(shell) -> dict[str, object]:
    """Collect a minimal, non-sensitive UI context snapshot for the local coding agent."""
    config: PreviewConfig | None = getattr(shell, "preview_config", None)
    notebook = getattr(shell, "notebook", None)
    current_tab = ""
    if notebook is not None:
        try:
            selected = notebook.select()
            if selected:
                current_tab = str(notebook.tab(selected, "text"))
        except Exception:
            current_tab = ""

    open_dialog = None
    root = getattr(shell, "root", None)
    if root is not None:
        try:
            for child in root.winfo_children():
                if child.winfo_class() == "Toplevel" and child.winfo_ismapped():
                    open_dialog = child.title()
                    break
        except Exception:
            open_dialog = None

    panel = getattr(shell, "ppms_panel", None)
    state = getattr(shell, "state", None)
    visible_selections: dict[str, object] = {}
    if panel is not None:
        lockin_selection: dict[str, bool] = {}
        try:
            for key, var in panel.ppms_lockin_selection.items():
                lockin_selection[key] = bool(var.get())
        except Exception:
            pass
        visible_selections = {
            "backend": _safe_tk_get(panel, "ppms_backend_var", ""),
            "scan_mode": _safe_tk_get(panel, "ppms_simple_mode", ""),
            "lockin_selection": lockin_selection,
            "acquisition_s": _safe_tk_get(panel, "ppms_acquisition_time_var", ""),
            "zurich_harmonic": _safe_tk_get(panel, "zurich_harmonic", ""),
            "zurich_timeconstant_s": _safe_tk_get(panel, "zurich_timeconstant", ""),
        }

    return {
        "preview_mode": True,
        "source_revision": config.source_revision if config else "unknown",
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "mock_connected": bool(
            state is not None and state.ppms_environment_controller.connected
        ),
        "current_tab": current_tab,
        "scan_mode": visible_selections.get("scan_mode", ""),
        "open_dialog": open_dialog,
        "visible_selections": visible_selections,
    }


def write_preview_context_atomic(path: Path, payload: dict[str, object]) -> None:
    """Atomically write the preview UI context JSON file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(payload, indent=2, sort_keys=True) + "\n"
    fd, tmp_name = tempfile.mkstemp(
        prefix=".preview_state_", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(data)
            handle.flush()
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def main(argv: list[str] | None = None) -> int:
    """Launch the isolated PPMS Tkinter UI in preview mode."""
    parser = argparse.ArgumentParser(
        description="Launch Transport_PPMS in isolated mock preview mode."
    )
    parser.add_argument(
        "--scratch-dir",
        default=os.environ.get("PPMS_PREVIEW_SCRATCH_DIR", "/tmp/ppms-preview-scratch"),
        help="Writable scratch directory for disposable preview outputs.",
    )
    parser.add_argument(
        "--mock-connected",
        action="store_true",
        help="Start with mock instruments connected so all controls are inspectable.",
    )
    args = parser.parse_args(argv)

    install_preview_hardware_guard()

    import tkinter as tk
    from transport.ppms.app_shell import AppShell, maximize_main_window

    scratch_dir = Path(args.scratch_dir).resolve()
    scratch_dir.mkdir(parents=True, exist_ok=True)
    config = PreviewConfig(
        scratch_dir=scratch_dir,
        source_revision=resolve_source_revision(),
        mock_connected=bool(args.mock_connected),
    )

    root = tk.Tk()
    app = AppShell(root, preview_config=config, settings_dir=scratch_dir)
    root.after_idle(lambda: maximize_main_window(root))
    try:
        root.mainloop()
    finally:
        app.safe_close_hardware()
        if app.state.closed:
            app.state.wait_window_may_close()
    return 0


if __name__ == "__main__":
    # Ensure `python -m transport.ppms.preview` shares the canonical module
    # identity with `import transport.ppms.preview` so PreviewConfig isinstance
    # checks match across __main__ and UI modules.
    sys.modules.setdefault("transport.ppms.preview", sys.modules[__name__])
    raise SystemExit(main())

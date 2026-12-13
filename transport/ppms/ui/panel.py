"""PPMS Tk panel view, plot rendering, polling timers, and UI event sinks."""

from __future__ import annotations

import csv
import math
import os
import re
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, font as tkfont, messagebox, simpledialog, ttk

from transport.core.scan_sequences import ppms_scan_axis
from transport.ppms.controllers.environment import (
    PPMS_DEFAULT_BACKEND,
    PPMS_DEFAULT_HOST,
    PPMS_DEFAULT_PORT,
    PPMS_HOST_CHOICES,
    PPMS_MULTIPYVU_BACKEND,
    PPMS_MULTIPYVU_DEFAULT_PORT,
    PPMS_QDINSTRUMENT_BACKEND,
    PPMS_QDINSTRUMENT_DEFAULT_PORT,
)
from transport.ppms.controllers.multivu import PPMSMultiVuReadbackController
from transport.ppms.controllers.qdinstrument import (
    PPMSQDInstrumentReadbackController,
    PPMS_FIELD_RELATIVE_TOLERANCE,
    PPMS_FIELD_TOLERANCE_OE,
)
from transport.ppms.controllers.sr830 import (
    SR830_DISPLAY_XY_COMMANDS,
    STFMR_LOCKIN_SR830_TIME_CONSTANTS,
)
from transport.ppms.controllers.zurich import (
    NONLOCAL_MFLI_REFERENCE_INPUTS,
    NONLOCAL_SAMPLE_HZ,
    short_status_error,
    zurich_mfli_choice,
    zurich_mfli_label,
)
from transport.ppms.engine.errors import PPMSScanCancelled
from transport.ppms.output import ppms_run_files_text
from transport.ppms.engine.field_lifecycle import (
    PPMS_PERSIST_CLOSE_TIMEOUT_S,
    finalize_ppms_field_persistent,
    is_ppms_field_driven_stable,
    is_ppms_field_persistent,
)
from transport.ppms.engine.motor import PPMSMotorDebug, PPMSMotorService
from transport.ppms.engine.planning import (
    LOCKIN_SETTLE_TAUS,
    PPMS_HARMONIC_CHOICES,
    PPMS_HARMONIC_LABELS,
    PPMS_HARMONIC_MODE_ORDERS,
    PPMS_HARMONIC_ORDERS,
    PPMS_SCAN_MODES,
    PPMS_SCAN_PLOT_AXES,
    PPMS_SR830_HARMONIC_SETTING_KEYS,
    PPMS_SR830_KEYS,
    PPMS_SR830_LABELS,
    PPMS_ZURICH_MODE_ORDERS,
    plan_ppms_scan_axes,
    ppms_frequency_count_text,
    ppms_frequency_scan_note,
    ppms_lockin_settle_text,
    ppms_settle_status_text,
    validate_ppms_transport_scan_settings,
)
from transport.ppms.engine.runner import (
    NONLOCAL_FSCAN_SETTLE_PERIODS,
    NONLOCAL_FSCAN_START_HZ,
    NONLOCAL_FSCAN_STOP_HZ,
    PPMS_ACQUISITION_S,
    PPMS_PERSISTENT_CONFIRM_S,
    PPMS_PERSISTENT_MARGIN_S,
    PPMS_ROTATOR_MOVE_ALLOWANCE_S,
    PPMS_SET_UP_ALLOWANCE_S,
    PPMS_SR830_DEFAULT_TIME_CONSTANT,
    PPMS_TEMPERATURE_ACQUISITION_S,
    PPMS_TEMPERATURE_DELAY_S,
    PPMS_TEMPERATURE_UNCHANGED_K,
    PPMS_TRANSPORT_COMPLIANCE_V,
    PPMS_TRANSPORT_FREQUENCY_HZ,
    PPMS_ZURICH_TIME_CONSTANT_S,
    PPMSScanRunner,
    ScanRequest,
    format_scan_duration,
    format_sr830_full_scale,
    format_voltage_range,
    ppms_field_is_ready,
    ppms_sr830_address,
    sr830_change_settle_s,
)
from transport.ppms.protocol import (
    PPMS_FIELD_APPROACH_DEFAULT_LABEL,
    PPMS_FIELD_END_MODE_PERSISTENT,
    PPMS_FIELD_MANUAL_END_MODE_DEFAULT_LABEL,
    PPMS_FIELD_PERSIST_ZERO_APPROACH,
    PPMS_FIELD_RATE_DEFAULT_OE_S,
    PPMS_TEMPERATURE_APPROACH_DEFAULT_LABEL,
    PPMS_TEMPERATURE_DEFAULT_RATE_K_MIN,
    PPMS_TEMPERATURE_LOW_BOUNDARY_K,
    PPMS_TEMPERATURE_LOW_MAX_RATE_K_MIN,
    ppms_field_approach_code,
    ppms_field_mode_code,
    ppms_scan_temperature_segments,
    ppms_temperature_approach_code,
    validate_ppms_field_command,
    validate_ppms_temperature_command,
)
from transport.ppms.state import PPMS_DEFAULT_RESOURCES, PPMSAppState
from transport.ppms.settings import (
    CHOOSE_PRESET_FOLDER,
    LAST_RUN_FOLDER_KEY,
    LAST_RUN_NAME_KEY,
    PPMSSettingsStore,
    PRESET_NAME_MAX_CHARS,
    SettingsError,
    validate_preset_name,
)
from transport.ppms.ui.dialogs import (
    ask_scan_start,
    begin_scan_run,
    attach_tooltip,
    create_zurich_chooser,
    show_trimmed,
    widget_idle_state,
)
from transport.ppms.ui.theme import (
    APP_VERSION,
    BUTTON_BASE_STYLES,
    PPMS_METER_COLORS,
    PPMS_PLOT_ROW_MIN_HEIGHT_PX,
    THEME_COLORS,
    _PROGRAM_FILE,
    button_role,
    button_role_style,
    draw_nonlocal_series,
    save_scan_plot_snapshots,
    shade_color,
)
from transport.common.harmonics import parse_harmonic_mode, schedule_harmonic_passes

PPMS_HELIUM_HISTORY_FILENAME = "PPMS_He_history.csv"
PPMS_SR830_RESOURCE_OPTIONS = tuple(
    f"GPIB0::{address}::INSTR" for address in (8, 9, 10)
)
PPMS_SR830_HARMONIC_ATTRS = {
    "830_a": "ppms_transport_harmonic_a_var",
    "830_b": "ppms_transport_harmonic_b_var",
    "830_c": "ppms_transport_harmonic_c_var",
}

# The layout (user, 2026-12-12: "确定，改程序" on the approved mockup).
PPMS_LABEL_COLUMN_PX = 64
PPMS_LEFT_COLUMN_PX = 360
PPMS_METRIC_TONE_COLORS = {
    "Muted": "muted",
    "Good": "success",
    "Busy": "warning",
    "Bad": "danger",
    "Accent": "accent",
}
PPMS_INSTRUMENT_NAMES = (
    ("ppms", "PPMS"),
    ("6221", "6221"),
    ("2400", "2400"),
    ("830_a", "SR830-1"),
    ("830_b", "SR830-2"),
    ("830_c", "SR830-3"),
    ("zurich", "Zurich"),
)
PPMS_DOT_COLORS = {"on": "#15803d", "off": "#9aa0a6", "fault": "#dc2626"}
PPMS_SCAN_ROW_NAMES = {
    "Temperature": ("Temp (K)", "sweep"),
    "Field": ("Field (Oe)", "sweep"),
    "Angle": ("Angle (°)", "sweep"),
    "Current": ("Current (mA)", "sweep"),
    "Frequency": ("Freq (Hz)", "sweep"),
    "Frequency+Current": ("Current (mA)", "sweep"),
    "Field+Temperature": ("Field (Oe)", "sweep"),
    "Angle+Temperature": ("Angle (°)", "sweep"),
    "Current+Temperature": ("Current (mA)", "sweep"),
    "Angle+Field": ("Angle (°)", "sweep"),
}
# Every name the label column of the Scan and Manual cards shows; the
# column is as wide as the widest of them, so the rows line up.
PPMS_ROW_LABELS = (
    "Preset", "Each point", "Folder", "File name", "Temp", "Field", "Current", "Angle",
    "Temp (K)", "Freq (Hz)", "Field (Oe)",
    *(name for name, _caption in PPMS_SCAN_ROW_NAMES.values()),
)
# The PPMS's own status words, as the top row shows them: a dot when it is
# settled, a triangle while it changes.
PPMS_STATUS_WORDS = {
    "stable": "● Stable",
    "chasing": "▲ Changing",
    "slow chasing": "▲ Changing slowly",
    "tracking": "▲ Tracking",
    "near": "▲ Nearly there",
    "pending": "▲ Waiting",
    "standby": "Standby",
    "stablepersistent": "● Stable · persistent",
    "stabledriven": "● Stable · driven",
    "persistent": "● Persistent",
    "holding": "● Holding",
    "warmingswitch": "▲ Switch heating",
    "coolingswitch": "▲ Switch cooling",
    "charging": "▲ Charging",
    "discharging": "▲ Discharging",
    "iterating": "▲ Settling",
    "currenterror": "Current error",
    "quench": "Quench",
}


def _ppms_status_word(text: str) -> str:
    return str(text or "").split(":", 1)[-1].strip() if str(text).startswith(
        "Status:"
    ) else str(text or "").strip()


def ppms_status_shown(status: str) -> str:
    """A PPMS status word in plain words ("StablePersistent" -> "● Stable ·
    persistent"); an unknown one split into words."""
    text = str(status or "").strip()
    key = re.sub(r"[\s_-]+", "", text).lower()
    spaced = text.lower()
    if spaced in PPMS_STATUS_WORDS:
        return PPMS_STATUS_WORDS[spaced]
    if key in PPMS_STATUS_WORDS:
        return PPMS_STATUS_WORDS[key]
    words = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", text).strip()
    return words[:1].upper() + words[1:].lower() if words else ""


def ppms_reading_shown(key: str, value: str) -> str:
    """The big number of the top row: temperature to 2 decimals (3 under
    10 K), the field in whole oersted with thousands separators."""
    match = re.match(r"\s*([-+]?[0-9.]+(?:[eE][-+]?[0-9]+)?)", str(value or ""))
    if not match:
        return str(value or "")
    try:
        number = float(match.group(1))
    except ValueError:
        return str(value)
    if key == "temperature":
        return f"{number:.3f} K" if abs(number) < 10 else f"{number:.2f} K"
    whole = int(round(number))
    shown = f"{abs(whole):,}"
    return ("−" + shown if whole < 0 else shown) + " Oe"


def ppms_metric_texts(key: str, *texts: str) -> tuple[str, str, str]:
    """One reading of the top row: (big value, line under it, its tone).

    The tone is the colour of the line under the value: Good, Busy, Bad or
    Muted."""
    texts = tuple(str(text or "") for text in texts)
    unknown = ("", "--", "-- K", "-- Oe", "-- °")
    if key in ("temperature", "field"):
        value, status = texts[0], _ppms_status_word(texts[1])
        if value in unknown:
            return "--", "Not read", "Muted"
        value = ppms_reading_shown(key, value)
        lowered = status.lower()
        if not status or status == "--":
            return value, "", "Muted"
        tone = (
            "Good"
            if any(word in lowered for word in ("stable", "persistent", "holding"))
            else "Bad"
            if any(word in lowered for word in ("fail", "error", "unknown", "quench"))
            else "Busy"
        )
        return value, ppms_status_shown(status), tone
    if key == "current":
        text = texts[0]
        if text.startswith("ON"):
            match = re.search(r"([-+0-9.eE]+) mA RMS / ([-+0-9.eE]+) Hz", text)
            if match:
                try:
                    amplitude = f"{float(match.group(1)):.2f}"
                    frequency = f"{float(match.group(2)):g}"
                except ValueError:
                    amplitude, frequency = match.group(1), match.group(2)
                return (
                    f"{amplitude} mA",
                    f"ON · {frequency} Hz",
                    "Good",
                )
            return "ON", text, "Good"
        if "Compliance" in text:
            match = re.search(r"([-+0-9.eE]+) mA RMS / ([-+0-9.eE]+) Hz", text)
            shown = f"{match.group(1)} mA" if match else "ON"
            return shown, "Compliance hit", "Bad"
        if text.startswith("OFF"):
            return "0 mA", "OFF" + (" · compliance hit" if "compliance" in text else ""), "Muted"
        if text == "Not connected":
            return "--", "6221 not connected", "Muted"
        return "--", text.replace("Unknown / ", ""), "Muted"
    if key == "angle":
        text = texts[0]
        if "/" in text and "°" in text:
            angle, status = (part.strip() for part in text.split("/", 1))
            lowered = status.lower()
            if any(word in lowered for word in ("stop", "idle", "target", "ok")):
                return angle, "At target", "Good"
            if "mov" in lowered:
                return angle, "Moving", "Busy"
            return angle, status, "Busy"
        if text in unknown:
            return "--", "Not read", "Muted"
        return "--", text, "Bad" if "fail" in text.lower() else "Muted"
    if key == "helium":
        level, pressure = texts
        shown = level.split(" ", 1)[0] if level and level[0].isdigit() else "--"
        sub = pressure if pressure and pressure[0].isdigit() else ""
        if "(stale)" in level:
            sub = ("stale · " + sub) if sub else "stale reading"
        tone = "Muted"
        if shown != "--":
            try:
                tone = "Bad" if float(shown.rstrip("%")) < 20 else "Muted"
            except ValueError:
                tone = "Muted"
        return shown, sub, tone
    if key == "scan":
        count, eta, *rest = texts
        left = eta.replace("Remaining:", "").replace("about", "").strip()
        sub = "" if left in ("", "--") else f"{left} left"
        if sub:
            return count or "--", sub, "Accent"
        # No time left to show: the scan's own status, without "Scan:".
        status = str(rest[0] if rest else "").strip()
        if status.lower().startswith("scan:"):
            status = status[5:].strip()
        return count or "--", status[:1].upper() + status[1:], "Muted"
    return texts[0] if texts else "--", "", "Muted"


def ppms_save_preview_text(folder: str, name: str) -> str:
    """The grey line under the file name: where the run is saved."""
    stem = str(name or "").strip()
    if stem.lower().endswith(".csv"):
        stem = stem[:-4]
    if not str(folder or "").strip():
        return "Start asks for the folder first. A name is never overwritten."
    stem = stem or "<time>"
    sep = "\\" if "\\" in folder or re.match(r"^[A-Za-z]:", folder) else "/"
    return (
        f"Saves {stem}{sep}{stem}.csv (+ details{sep}{stem}_full.csv, .log)."
        " Adds _2 if the name is taken."
    )


class PPMSPanelView:
    """Tkinter view for the PPMS tab, composed with AppShell and PPMSAppState."""

    ppms_page_name = "PPMS"

    def __init__(self, shell, tab: ttk.Frame, state: PPMSAppState) -> None:
        self.shell = shell
        self.root = shell.root
        self.ppms_tab = tab
        self.state = state

        self.runner = PPMSScanRunner(
            state, post_ui=shell.post_ui, read_live_fn=self._read_ppms_live
        )
        self.motor_service = PPMSMotorService(state.ppms_environment_controller)

        self.ppms_poll_inflight = False
        self.ppms_poll_after_id = None
        self.zurich_after_id = None
        self.ppms_helium_poll_inflight = False
        self.ppms_helium_poll_due = 0.0
        self.ppms_helium_warning_active = False
        self.ppms_helium_history: list[tuple[float, float]] = []
        self.ppms_helium_csv_path: Path | None = None
        self.ppms_helium_csv_started = 0.0
        self.ppms_helium_csv_error = False
        self.ppms_plot_redraw_queued = False
        self.ppms_plot_axis = "field"
        self.ppms_plot_addresses: dict[str, int] = {}
        self.ppms_plot_angle_range: tuple[float, float] | None = None
        self.ppms_selection_order: list[str] = []
        self.ppms_acquisition_default_shown: str | None = f"{PPMS_ACQUISITION_S:g}"
        self.ppms_default_field_range = ("-15000", "15000", "1500")

        self._init_tk_vars()
        tab.rowconfigure(0, weight=1)
        tab.columnconfigure(0, weight=1)
        self._build_ui()
        self._build_zurich_ui()
        # The Zurich row is built after the Connections page got its larger
        # type: give it the same (2026-12-13: it showed one size smaller).
        self._ppms_bigger_fonts(getattr(self, "ppms_connections_column", None))
        self._ui_built = True
        self._watch_ppms_preset_fields()
        self.restore_ppms_last_settings()
        self._update_ppms_control_ui()
        self._refresh_ppms2_plot_layout()
        self._redraw_ppms_transport_plot()
        self.ppms_poll_after_id = self.root.after(1000, self._ppms_poll_timer)
        self.zurich_after_id = self.root.after(1000, self._poll_ppms2_zurich)

    def _init_tk_vars(self) -> None:
        self.ppms_sr830_range_vars: dict[str, tk.StringVar] = {}
        self.ppms_sr830_status_vars: dict[str, tk.StringVar] = {}
        self.ppms_backend_var = tk.StringVar(value=PPMS_DEFAULT_BACKEND)
        self.ppms_host_var = tk.StringVar(value=PPMS_DEFAULT_HOST)
        self.ppms_port_var = tk.IntVar(value=PPMS_DEFAULT_PORT)
        default_dll = next(
            (
                str(p)
                for p in PPMSQDInstrumentReadbackController.candidate_dll_paths()
                if p.is_file()
            ),
            "",
        )
        self.ppms_qdinstrument_dll_var = tk.StringVar(value=default_dll)
        self.ppms_connection_var = tk.StringVar(value="Not connected")
        self.ppms_temperature_var = tk.StringVar(value="-- K")
        self.ppms_temperature_status_var = tk.StringVar(value="Status: --")
        self.ppms_field_var = tk.StringVar(value="-- Oe")
        self.ppms_field_status_var = tk.StringVar(value="Status: --")
        self.ppms_control_safety_var = tk.BooleanVar(value=False)
        self.ppms_motor_confirm_var = self.ppms_control_safety_var
        self.ppms_motor_target_var = tk.StringVar(value="0")
        self.ppms_motor_speed_var = tk.StringVar(value="14")
        self.ppms_motor_status_var = tk.StringVar(
            value="Not read yet; QDInstrument debug interface only"
        )
        self.ppms_angle_live_var = tk.StringVar(value="-- °")
        self.ppms_xy_vars = {
            k: tk.StringVar(value=f"SR830-{i}: reference status not read")
            for i, k in enumerate(PPMS_SR830_KEYS, 1)
        }
        self.ppms_nested_vars = {
            "angle": [
                tk.BooleanVar(value=False),
                tk.StringVar(value="26"),
                tk.StringVar(value="26"),
                tk.StringVar(value="1"),
            ],
            "temperature": [
                tk.BooleanVar(value=False),
                tk.StringVar(value="300"),
                tk.StringVar(value="300"),
                tk.StringVar(value="10"),
            ],
        }
        self.ppms_temperature_target_var = tk.StringVar(value="300")
        self.ppms_temperature_rate_var = tk.StringVar(
            value=f"{PPMS_TEMPERATURE_DEFAULT_RATE_K_MIN:g}"
        )
        self.ppms_temperature_target_var.trace_add(
            "write", self._ppms_adjust_low_temperature_rate
        )
        self.ppms_temperature_approach_var = tk.StringVar(
            value=PPMS_TEMPERATURE_APPROACH_DEFAULT_LABEL
        )
        self.ppms_field_target_var = tk.StringVar(value="0")
        self.ppms_field_rate_var = tk.StringVar(
            value=f"{PPMS_FIELD_RATE_DEFAULT_OE_S:g}"
        )
        self.ppms_field_approach_var = tk.StringVar(
            value=PPMS_FIELD_APPROACH_DEFAULT_LABEL
        )
        self.ppms_field_mode_var = tk.StringVar(
            value=PPMS_FIELD_MANUAL_END_MODE_DEFAULT_LABEL
        )
        self.ppms_field_step_var = tk.StringVar(value="1000")
        self.ppms_field_scan_start_var = tk.StringVar(value="0")
        self.ppms_field_scan_end_var = tk.StringVar(value="0")
        self.ppms_field_scan_step_var = tk.StringVar(value="1000")
        self.ppms_field_scan_loop_var = tk.IntVar(value=1)
        self.ppms_field_scan_stable_var = tk.StringVar(value="0.5")
        self.ppms_acquisition_time_var = tk.StringVar(value=f"{PPMS_ACQUISITION_S:g}")
        self.ppms_field_scan_eta_var = tk.StringVar(value="Remaining: --")
        self.ppms_field_scan_status_var = tk.StringVar(value="Scan: not started")
        self.ppms_transport_current_var = tk.StringVar(value="1")
        self.ppms_transport_frequency_var = tk.StringVar(
            value=f"{PPMS_TRANSPORT_FREQUENCY_HZ:g}"
        )
        self.ppms_transport_compliance_var = tk.StringVar(
            value=f"{PPMS_TRANSPORT_COMPLIANCE_V:g}"
        )
        self.ppms_transport_harmonic_a_var = tk.StringVar(value="1")
        self.ppms_transport_harmonic_b_var = tk.StringVar(value="2")
        self.ppms_transport_harmonic_c_var = tk.StringVar(value="3")
        self.ppms_transport_status_var = tk.StringVar(
            value="Transport acquisition: waiting for scan; 6221 output OFF"
        )
        self.ppms_resource_vars = {
            key: tk.StringVar(value=value)
            for key, value in PPMS_DEFAULT_RESOURCES.items()
        }
        self.ppms_device_connection_vars = {
            key: tk.StringVar(value="Not connected") for key in PPMS_DEFAULT_RESOURCES
        }
        self.ppms_device_connect_buttons: dict[str, ttk.Button] = {}
        self.ppms_device_disconnect_buttons: dict[str, ttk.Button] = {}
        self.ppms_device_resource_widgets: dict[str, tk.Widget] = {}
        self.ppms_lockin_selection = {
            key: tk.BooleanVar(value=True) for key in PPMS_SR830_KEYS
        }
        self.ppms_lockin_selection["zurich"] = tk.BooleanVar(value=True)
        self.zurich_resource = tk.StringVar(value=zurich_mfli_label("MF-DEV4414"))
        self.zurich_reference = tk.StringVar(value="Trigger In 1")
        self.zurich_harmonic = tk.StringVar(value="1+2+3")
        self.zurich_timeconstant = tk.StringVar(
            value=f"{PPMS_ZURICH_TIME_CONSTANT_S:g}"
        )
        self.zurich_status = tk.StringVar(value="Not connected")
        self.zurich_values = tk.StringVar(
            value="X: -- V    Y: -- V    R: -- V    θ: -- °    Ref: -- Hz"
        )
        self.zurich_range_var = tk.StringVar(value="Autorange ON")

    # --- Layout (user, 2026-12-12: the approved "PPMS 新界面效果图") ---
    #
    #   one row of live readings across the top (the only place for live
    #   status and scan progress);
    #   a left column of fixed width: the Scan card, the Manual card and the
    #   Instruments bar, every input on one shared grid (a label column and
    #   four equal columns, units in the labels);
    #   the plots on the right, the full height;
    #   Connections: a floating panel beside the Instruments bar.

    def _ppms_px(self, value: int | float) -> int:
        try:
            return self.shell._ui_px(value)
        except AttributeError:
            return int(round(float(value)))

    def _ppms_titled_padding(self):
        """The padding of a plot card: its plot under its title."""
        try:
            return tuple(self.shell.card_title_padding())
        except (AttributeError, TypeError, ValueError):
            return 2

    def _ppms_label_px(self) -> int:
        return int(
            getattr(self, "ppms_label_column_px", 0)
            or self._ppms_px(PPMS_LABEL_COLUMN_PX)
        )

    def _ppms_card_grid(self, frame) -> None:
        """The shared grid: a label column and four equal input columns."""
        frame.columnconfigure(0, minsize=self._ppms_label_px(), weight=0)
        for column in range(1, 5):
            frame.columnconfigure(column, weight=1, uniform="ppms_card_columns")

    def _ppms_style(self, name: str, fallback: str) -> str:
        """name, or fallback where the button roles were not made."""
        made = getattr(self, "ppms_made_styles", None)
        if made is None:
            made = self.ppms_made_styles = {}
        if name not in made:
            try:
                ttk.Style(self.root).layout(name)
                made[name] = True
            except Exception:
                made[name] = False
        return name if made[name] else fallback

    def _configure_ppms_layout_styles(self) -> None:
        """The mockup's type: one family; card titles 15 px bold, row names
        12 px bold, captions 11 px, loop hints 10 px light, readings 26 px."""
        for name in ("Danger.TButton", "Accent.Compact.TButton"):
            self._ppms_style(name, "")
        style = ttk.Style(self.root)
        family = getattr(self.shell, "ui_font_family", None) or "TkDefaultFont"
        size = int(getattr(self.shell, "ui_font_size", 10) or 10)
        small = max(size - 2, 7)
        colors = THEME_COLORS
        surface = colors["surface"]
        style.configure(
            "PPMSMetricTitle.TLabel",
            background=surface,
            foreground=colors["muted"],
            font=(family, max(size - 1, 8)),
        )
        style.configure(
            "PPMSMetricValue.TLabel",
            background=surface,
            foreground=colors["text"],
            font=(family, size + 5, "bold"),
        )
        for tone, color in PPMS_METRIC_TONE_COLORS.items():
            style.configure(
                f"PPMSMetric{tone}.TLabel",
                background=surface,
                foreground=colors[color],
                font=(family, max(size - 1, 8), "bold"),
            )
        style.configure(
            "PPMSMetricCell.TFrame", background=surface
        )
        style.configure(
            "PPMSScanStatus.TLabel",
            background=surface,
            foreground=colors["muted"],
            font=(family, small),
        )
        style.configure("PPMSCardTitle.TLabel", font=(family, size + 1, "bold"))
        style.configure(
            "PPMSRowName.TLabel", foreground=colors["text"], font=(family, max(size - 1, 8), "bold")
        )
        style.configure(
            "PPMSCaption.TLabel", foreground=colors["muted"], font=(family, max(size - 1, 8))
        )
        style.configure(
            "PPMSHint.TLabel", foreground=colors["caption"], font=(family, max(size - 2, 8))
        )
        style.configure(
            "PPMSLock.TLabel", foreground=colors["warning"], font=(family, max(size - 1, 8))
        )
        style.configure("PPMSError.TLabel", foreground=colors["danger"])
        style.configure(
            "PPMSSmallError.TLabel", foreground=colors["danger"], font=(family, small)
        )
        style.configure(
            "PPMSStatus.TLabel", foreground=colors["muted"], font=(family, small, "bold")
        )
        style.configure("PPMSSave.TFrame", background=colors["page"])
        style.configure("PPMSSave.TLabel", background=colors["page"])
        style.configure(
            "PPMSSaveName.TLabel",
            background=colors["page"],
            font=(family, max(size - 1, 8), "bold"),
        )
        style.configure(
            "PPMSSaveCaption.TLabel",
            background=colors["page"],
            foreground=colors["caption"],
            font=(family, max(size - 2, 8)),
        )
        style.configure(
            "PPMSSaveUnit.TLabel",
            background=colors["page"],
            foreground=colors["muted"],
            font=(family, max(size - 1, 8)),
        )
        style.configure(
            "PPMSSafety.TCheckbutton",
            background=surface,
            foreground=colors["text"],
            font=(family, size + 4, "bold"),
        )
        style.configure(
            "PPMSSafetyWait.TLabel",
            foreground=colors["danger"],
            font=(family, size + 2, "bold"),
        )
        style.map("PPMSSafety.TCheckbutton", background=[("active", surface)])
        try:
            measure = tkfont.Font(
                root=self.root, family=family, size=max(size - 1, 8), weight="bold"
            ).measure
            widest = max(int(measure(text)) for text in PPMS_ROW_LABELS)
        except Exception:
            widest = 0
        self.ppms_label_column_px = max(
            self._ppms_px(PPMS_LABEL_COLUMN_PX), widest + self._ppms_px(8)
        )

    def _build_ui(self) -> None:
        self._configure_ppms_layout_styles()
        self.ppms_control_widgets: list[tk.Widget] = []
        self.ppms_scan_target_widgets: dict[str, list[tk.Widget]] = {}
        self.ppms_lockin_choice_widgets = []
        self.ppms_simple_mode = tk.StringVar(value="Field")
        self.ppms_simple_range = [
            tk.StringVar(value=v) for v in self.ppms_default_field_range
        ]
        self.ppms_simple_unit = tk.StringVar(value="Oe")
        self.ppms_temperature_scan_range = [
            tk.StringVar(value=v) for v in ("300", "280", "5")
        ]
        self.ppms_temperature_delay_var = tk.StringVar(
            value=f"{PPMS_TEMPERATURE_DELAY_S:g}"
        )
        self.ppms_frequency_scan_range = [
            tk.StringVar(value=f"{value:g}")
            for value in (NONLOCAL_FSCAN_START_HZ, NONLOCAL_FSCAN_STOP_HZ)
        ]
        self.ppms_frequency_scan_note_var = tk.StringVar()
        self.ppms_outer_field_scan_range = [
            tk.StringVar(value=v) for v in self.ppms_default_field_range
        ]
        self.ppms_save_folder_var = tk.StringVar(value="")
        self.ppms_file_name_var = tk.StringVar(value="")
        self.ppms_save_preview_var = tk.StringVar(value="")
        self.ppms_after_scan_var = tk.BooleanVar(value=False)
        self.ppms_scan_count_var = tk.StringVar(value="--")
        self.ppms_connection_shown_var = self.ppms_connection_var
        self.ppms_pressure_live_var = tk.StringVar(value="Unknown / not read")
        self.ppms_helium_live_var = tk.StringVar(value="Unknown / not read")
        self.ppms_helium_change_var = tk.StringVar(value="Waiting for a valid reading")
        self.ppms_current_live_var = tk.StringVar(value="Unknown / not read")
        self.ppms_missing_shown: tuple[str, ...] = ()
        self.ppms_connections_open = False

        # The readings band runs the window's full width under the tabs; the
        # left column and the plots sit under it with the page's margins.
        outer = ttk.Frame(self.ppms_tab, padding=0)
        outer.grid(row=0, column=0, sticky="nsew")
        outer.columnconfigure(0, minsize=self._ppms_px(PPMS_LEFT_COLUMN_PX), weight=0)
        outer.columnconfigure(1, weight=1)
        outer.rowconfigure(1, weight=1)
        self.ppms_outer_frame = outer

        self._build_ppms_metrics_row(outer)

        margin = self._ppms_px(16)
        # The left column sits in a holder whose width is fixed once the
        # cards are built (see _fix_ppms_left_width), so nothing typed,
        # chosen or shown later can widen it; what does not fit is cut.
        holder = ttk.Frame(outer)
        holder.grid(row=1, column=0, sticky="nsew", padx=(margin, 0), pady=margin)
        holder.columnconfigure(0, weight=1)
        holder.rowconfigure(0, weight=1)
        self.ppms_left_holder = holder
        left = ttk.Frame(holder)
        left.grid(row=0, column=0, sticky="nsew")
        left.columnconfigure(0, weight=1)
        left.rowconfigure(1, weight=1)
        self.ppms_left_column = left
        # A short window (a laptop at 125 % scaling) leaves out the grey
        # line under the file name, so the Manual card keeps its rows.
        if callable(getattr(outer, "bind", None)):
            outer.bind("<Configure>", self._ppms_page_changed, add="+")
            # The column sits one frame deeper (in its holder) and gets its
            # height a moment after the page: fit again when it does.
            left.bind("<Configure>", self._ppms_page_changed, add="+")
        self._build_ppms_scan_card(left)
        self._build_ppms_manual_card(left)
        self._fix_ppms_left_width(holder, left)

        # The plots fill the rest, the full height, with no header: each
        # plot is its own white card with its title inside.
        transport_plot = ttk.Frame(outer)
        transport_plot.grid(
            row=1,
            column=1,
            sticky="nsew",
            padx=(margin, margin),
            pady=margin,
        )
        transport_plot.rowconfigure(0, weight=1)
        transport_plot.columnconfigure(0, weight=1)
        self.ppms_plot_frame = transport_plot
        self._build_ppms_transport_plots(transport_plot)

        self._build_ppms_connections_panel(outer)
        notebook = getattr(self.shell, "notebook", None)
        if isinstance(notebook, ttk.Notebook):
            notebook.bind("<<NotebookTabChanged>>", self._ppms_tab_changed, add="+")
        outer.bind("<Configure>", self._ppms_page_resized, add="+")
        self._build_ppms_helium_panel(outer)
        self._on_ppms_backend_changed()

    # --- the readings row ---

    def _build_ppms_metrics_row(self, outer) -> None:
        # One white band the full width of the window, six equal cells of
        # two lines each: the title with its short coloured status beside
        # it, then the reading large under them (user, 2026-12-13: one page
        # with nothing hidden, so the band gives its third line to the plots).
        strip = ttk.LabelFrame(
            outer,
            text="",
            style="Strip.TLabelframe",
            padding=(self._ppms_px(20), self._ppms_px(4), self._ppms_px(20), self._ppms_px(5)),
        )
        strip.grid(row=0, column=0, columnspan=2, sticky="ew")
        self.ppms_metrics_frame = strip
        for column in range(6):
            strip.columnconfigure(column, weight=1, uniform="ppms_metrics")
        self.ppms_metric_cells: dict[str, tuple] = {}
        for column, (key, title) in enumerate(
            (
                ("temperature", "Temperature"),
                ("field", "Field"),
                ("current", "Current (6221)"),
                ("angle", "Angle"),
                ("helium", "Helium"),
                ("scan", "Scan"),
            )
        ):
            cell = ttk.Frame(strip, style="PPMSMetricCell.TFrame")
            cell.grid(
                row=0,
                column=column,
                sticky="nsew",
                padx=(0 if column == 0 else self._ppms_px(16), 0),
            )
            cell.columnconfigure(1, weight=1)
            ttk.Label(cell, text=title, style="PPMSMetricTitle.TLabel").grid(
                row=0, column=0, sticky="w"
            )
            value = tk.StringVar(value="--")
            value_label = ttk.Label(
                cell, textvariable=value, style="PPMSMetricValue.TLabel", width=1
            )
            # The Scan count shares its line with the progress bar.
            if key == "scan":
                value_label.configure(width=9)
                value_label.grid(row=1, column=0, sticky="w")
            else:
                value_label.grid(row=1, column=0, columnspan=2, sticky="ew")
            sub = tk.StringVar(value="")
            sub_shown = ttk.Label(cell, style="PPMSMetricMuted.TLabel", width=1)
            sub_shown.grid(row=0, column=1, sticky="ew", padx=(self._ppms_px(8), 0))
            show_trimmed(sub_shown, sub)
            self.ppms_metric_cells[key] = (cell, value, sub, sub_shown)
        scan_cell = self.ppms_metric_cells["scan"][0]
        self.ppms_field_scan_progress = ttk.Progressbar(
            scan_cell, mode="determinate", maximum=1, style="Thin.Horizontal.TProgressbar"
        )
        # Beside the count, so the Scan cell keeps the band's two lines.
        self.ppms_field_scan_progress.grid(
            row=1, column=1, sticky="ew", padx=(self._ppms_px(8), 0)
        )
        # The scan's status is the cell's short line when no time is left
        # to show, so every cell keeps the same two lines.
        self.ppms_scan_status_label = self.ppms_metric_cells["scan"][3]
        helium_cell = self.ppms_metric_cells["helium"][0]
        for widget in (helium_cell, *helium_cell.winfo_children()):
            widget.bind("<Button-1>", lambda _event: self._toggle_ppms_helium_panel(), add="+")

        sources = {
            "temperature": (self.ppms_temperature_var, self.ppms_temperature_status_var),
            "field": (self.ppms_field_var, self.ppms_field_status_var),
            "current": (self.ppms_current_live_var,),
            "angle": (self.ppms_angle_live_var,),
            "helium": (self.ppms_helium_live_var, self.ppms_pressure_live_var),
            "scan": (
                self.ppms_scan_count_var,
                self.ppms_field_scan_eta_var,
                self.ppms_field_scan_status_var,
            ),
        }
        for key, variables in sources.items():
            def refresh(*_args, key=key, variables=variables) -> None:
                _cell, value, sub, label = self.ppms_metric_cells[key]
                shown, detail, tone = ppms_metric_texts(
                    key, *(str(variable.get()) for variable in variables)
                )
                value.set(shown)
                # The tone first: the short line is fitted in its font.
                label.configure(style=f"PPMSMetric{tone}.TLabel")
                sub.set(detail)

            for variable in variables:
                variable.trace_add("write", refresh)
            refresh()

    # --- the Scan card ---

    def _ppms_row_name(self, parent, row, name, caption=""):
        """A row's name in the label column, its loop hint small under it.
        The two text variables are kept on the page: a variable nobody
        keeps is collected by Python and its label goes blank (the missing
        "Temp (K)" of the 2026-12-12 lab photo)."""
        box = ttk.Frame(parent)
        box.grid(row=row, column=0, sticky="w")
        name_var = tk.StringVar(value=name)
        ttk.Label(box, textvariable=name_var, style="PPMSRowName.TLabel").grid(
            row=0, column=0, sticky="w"
        )
        caption_var = tk.StringVar(value=caption)
        ttk.Label(box, textvariable=caption_var, style="PPMSHint.TLabel").grid(
            row=1, column=0, sticky="w"
        )
        kept = getattr(self, "ppms_row_name_vars", None)
        if kept is None:
            kept = self.ppms_row_name_vars = []
        kept.append((name_var, caption_var))
        return name_var, caption_var

    def _ppms_scan_entry(self, parent, row, column, variable):
        widget = ttk.Entry(parent, textvariable=variable, width=6)
        widget.grid(row=row, column=column, sticky="ew", padx=2, pady=1)
        self.ppms_control_widgets.append(widget)
        return widget

    def _build_ppms_scan_card(self, left) -> None:
        pad = self._ppms_px(10)
        scan = ttk.LabelFrame(
            left, text="", style="Card.TLabelframe",
            padding=(self._ppms_px(14), self._ppms_px(8)),
        )
        scan.grid(row=0, column=0, sticky="ew")
        self._ppms_card_grid(scan)
        self.ppms_scan_card = scan

        ttk.Label(scan, text="Scan", style="PPMSCardTitle.TLabel").grid(
            row=0, column=0, columnspan=2, sticky="w"
        )
        mode = ttk.Combobox(
            scan,
            values=PPMS_SCAN_MODES,
            textvariable=self.ppms_simple_mode,
            state="readonly",
            width=18,
        )
        mode.grid(row=0, column=2, columnspan=3, sticky="ew", padx=2, pady=(0, self._ppms_px(4)))
        self.ppms_control_widgets.append(mode)
        self.ppms_scan_mode_combo = mode

        self._build_ppms_preset_row(scan, 1)

        for column, text in enumerate(("Start", "End", "Step", "Wait (s)"), 1):
            ttk.Label(scan, text=text, style="PPMSCaption.TLabel").grid(
                row=2, column=column, sticky="w", padx=2
            )
        self.ppms_scan_row_name_var, self.ppms_scan_row_caption_var = (
            self._ppms_row_name(scan, 3, "Field (Oe)", "sweep")
        )
        for column, var in enumerate(self.ppms_simple_range, 1):
            widget = self._ppms_scan_entry(scan, 3, column, var)
        self.ppms_scan_step_entry = widget

        # The outer loops: one row each, shown only in the modes that have
        # it, on the same columns as the sweep row.
        temperature_range_frame = ttk.Frame(scan)
        self._ppms_card_grid(temperature_range_frame)
        self._ppms_row_name(temperature_range_frame, 0, "Temp (K)", "outer loop")
        for column, var in enumerate(self.ppms_temperature_scan_range, 1):
            self._ppms_scan_entry(temperature_range_frame, 0, column, var)
        self._ppms_scan_entry(
            temperature_range_frame, 0, 4, self.ppms_temperature_delay_var
        )
        self.ppms_temperature_range_frame = temperature_range_frame

        frequency_range_frame = ttk.Frame(scan)
        self._ppms_card_grid(frequency_range_frame)
        self._ppms_row_name(frequency_range_frame, 0, "Freq (Hz)", "outer loop")
        for column, var in enumerate(self.ppms_frequency_scan_range, 1):
            self._ppms_scan_entry(frequency_range_frame, 0, column, var)
        frequency_note = ttk.Label(
            frequency_range_frame, style="PPMSCaption.TLabel", width=1
        )
        frequency_note.grid(row=0, column=3, columnspan=2, sticky="ew", padx=2)
        show_trimmed(frequency_note, self.ppms_frequency_scan_note_var)
        self.ppms_frequency_range_frame = frequency_range_frame

        def refresh_frequency_note(*_args):
            self.ppms_frequency_scan_note_var.set(
                ppms_frequency_scan_note(
                    *(var.get() for var in self.ppms_frequency_scan_range)
                )
            )

        for var in self.ppms_frequency_scan_range:
            var.trace_add("write", refresh_frequency_note)
        refresh_frequency_note()

        field_range_frame = ttk.Frame(scan)
        self._ppms_card_grid(field_range_frame)
        self._ppms_row_name(field_range_frame, 0, "Field (Oe)", "outer loop")
        for column, var in enumerate(self.ppms_outer_field_scan_range, 1):
            self._ppms_scan_entry(field_range_frame, 0, column, var)
        self.ppms_outer_field_range_frame = field_range_frame

        # Each point: the two boxes, with what they are beside them (one
        # line, not a caption line over them: 2026-12-13, one page at 125 %).
        ttk.Label(scan, text="Each point", style="PPMSRowName.TLabel").grid(
            row=6, column=0, sticky="w", pady=(self._ppms_px(3), 0)
        )
        settle = self._ppms_scan_entry(scan, 6, 1, self.ppms_field_scan_stable_var)
        acquire = self._ppms_scan_entry(scan, 6, 2, self.ppms_acquisition_time_var)
        for widget in (settle, acquire):
            widget.grid_configure(pady=(self._ppms_px(3), 1))
        attach_tooltip(settle, "Settle (s)")
        attach_tooltip(acquire, "Acquire (s)")
        ttk.Label(
            scan, text="← Settle, Acquire (s)", style="PPMSCaption.TLabel"
        ).grid(row=6, column=3, columnspan=2, sticky="w", padx=2, pady=(self._ppms_px(3), 0))

        self._build_ppms_save_box(scan)

        actions = ttk.Frame(scan)
        actions.grid(row=8, column=0, columnspan=5, sticky="ew", pady=(self._ppms_px(6), 0))
        actions.columnconfigure(0, weight=5, uniform="ppms_scan_actions")
        actions.columnconfigure(1, weight=7, uniform="ppms_scan_actions")
        # One red button: Start when idle, Stop while a scan runs (two
        # buttons in one cell, one shown at a time).
        self.ppms_field_scan_start_button = ttk.Button(
            actions,
            text="Start",
            style=self._ppms_style("Danger.TButton", "TButton"),
            command=self.start_ppms_field_scan,
        )
        self.ppms_field_scan_start_button.grid(
            row=0, column=0, sticky="ew", ipady=self._ppms_px(3)
        )
        self.ppms_field_scan_stop_button = ttk.Button(
            actions,
            text="Stop",
            style=self._ppms_style("Danger.TButton", "TButton"),
            command=self.stop_ppms_field_scan,
            state="disabled",
        )
        self.ppms_field_scan_stop_button.grid(
            row=0, column=0, sticky="ew", ipady=self._ppms_px(3)
        )
        self.ppms_field_scan_stop_button.grid_remove()
        self.ppms_control_widgets.append(self.ppms_field_scan_start_button)
        # A toggle button beside Start/Stop (user, 2026-12-12): blue when
        # on, an outline when off; it stays a check button underneath, so a
        # click turns it on or off.
        self.ppms_zero_persist_button = ttk.Checkbutton(
            actions,
            text="After scan: 0 Oe, 300 K",
            variable=self.ppms_after_scan_var,
            command=self._queue_ppms_zero_persist,
            style="Toggle.TCheckbutton",
        )
        self.ppms_zero_persist_button.grid(
            row=0, column=1, sticky="nsew", padx=(self._ppms_px(8), 0)
        )

        def change_mode(_event=None):
            defaults = self._ppms_scan_mode_defaults()
            selected = self.ppms_simple_mode.get()
            for frame, modes in (
                (
                    temperature_range_frame,
                    ("Field+Temperature", "Angle+Temperature", "Current+Temperature"),
                ),
                (frequency_range_frame, ("Frequency+Current",)),
                (field_range_frame, ("Angle+Field",)),
            ):
                if selected in modes:
                    frame.grid(row=4, column=0, columnspan=5, sticky="ew")
                else:
                    frame.grid_remove()
            values = defaults[selected]
            for var, value in zip(self.ppms_simple_range, values):
                var.set(value)
            self.ppms_simple_unit.set(values[3])
            name, caption = PPMS_SCAN_ROW_NAMES.get(selected, (selected, "sweep"))
            self.ppms_scan_row_name_var.set(name)
            self.ppms_scan_row_caption_var.set(caption)
            self._apply_ppms_mode_acquisition_default(self.ppms_simple_mode.get())
            self._update_ppms_control_ui()
            # A mode with more rows needs more height, though the window
            # keeps its size: fit the left column again.
            self._ppms_page_changed()
            if not self.state.scan_rows:
                self.ppms_plot_axis = PPMS_SCAN_PLOT_AXES[selected]
                self._redraw_ppms_transport_plot()

        mode.bind("<<ComboboxSelected>>", change_mode)
        self.ppms_change_scan_mode = change_mode

    def _build_ppms_save_box(self, scan) -> None:
        box = ttk.Frame(
            scan, style="PPMSSave.TFrame",
            padding=(self._ppms_px(6), self._ppms_px(4)),
        )
        box.grid(row=7, column=0, columnspan=5, sticky="ew", pady=(self._ppms_px(5), 0))
        box.columnconfigure(0, minsize=max(1, self._ppms_label_px() - self._ppms_px(6)))
        box.columnconfigure(1, weight=1)
        ttk.Label(box, text="Folder", style="PPMSSaveName.TLabel").grid(
            row=0, column=0, sticky="w"
        )
        self.ppms_save_folder_shown = tk.StringVar(value="Not chosen")
        folder = ttk.Label(box, style="PPMSSave.TLabel", width=1)
        folder.grid(row=0, column=1, sticky="ew", padx=2)
        show_trimmed(folder, self.ppms_save_folder_shown)
        change = ttk.Button(
            box, text="Change", style="Compact.TButton", command=self._choose_ppms_save_folder
        )
        change.grid(row=0, column=2, sticky="e")
        self.ppms_control_widgets.append(change)
        self.ppms_save_folder_button = change
        ttk.Label(box, text="File name", style="PPMSSaveName.TLabel").grid(
            row=1, column=0, sticky="w", pady=(self._ppms_px(4), 0)
        )
        name = ttk.Entry(box, textvariable=self.ppms_file_name_var, width=8)
        name.grid(row=1, column=1, sticky="ew", padx=2, pady=(self._ppms_px(4), 0))
        self.ppms_control_widgets.append(name)
        ttk.Label(box, text=".csv", style="PPMSSaveUnit.TLabel").grid(
            row=1, column=2, sticky="w", pady=(self._ppms_px(4), 0)
        )
        preview = ttk.Label(box, style="PPMSSaveCaption.TLabel", width=1)
        preview.grid(row=2, column=0, columnspan=3, sticky="ew", pady=(self._ppms_px(3), 0))
        show_trimmed(preview, self.ppms_save_preview_var)
        self.ppms_save_preview_label = preview

        def refresh(*_args) -> None:
            folder_text = str(self.ppms_save_folder_var.get()).strip()
            self.ppms_save_folder_shown.set(folder_text or "Not chosen")
            self.ppms_save_preview_var.set(
                ppms_save_preview_text(folder_text, str(self.ppms_file_name_var.get()))
            )

        self.ppms_save_folder_var.trace_add("write", refresh)
        self.ppms_file_name_var.trace_add("write", refresh)
        refresh()

    # --- Remembered settings and presets (user, 2026-12-12: fewer boxes to
    # type again on each start and for repeated experiments) ---
    #
    # Two kinds of remembered values, both only ever filled into the boxes
    # (nothing is connected, set or started by them):
    #
    # - the last settings: every box the user types or picks on the
    #   Connections and Measure pages, saved when the program closes and
    #   when a scan starts, filled in again on the next start;
    # - presets: the Scan card and Manual card values (what a scan does),
    #   saved under a name only by Save…, filled in by choosing the name.
    #   Changing a box afterwards shows "edited" under "Preset"; the preset
    #   changes only by Save… with that name, which asks first.
    #
    # Not remembered: "Safe to control" (confirmed again each time), the
    # "After scan: 0 Oe, 300 K" toggle (an action at the end of a scan),
    # and every reading and status.

    def _ppms_preset_fields(self) -> list[tuple[str, object, str, tuple]]:
        """(key, variable, kind, choices) of the values a preset holds, in
        the order they are filled in: the mode first (it resets the sweep
        row), a target before its rate (a low target resets the rate)."""
        fields = [("scan.mode", self.ppms_simple_mode, "str", tuple(PPMS_SCAN_MODES))]
        for name, variables in (
            ("scan.sweep", self.ppms_simple_range),
            ("scan.outer_temperature", self.ppms_temperature_scan_range),
            ("scan.outer_frequency", self.ppms_frequency_scan_range),
            ("scan.outer_field", self.ppms_outer_field_scan_range),
        ):
            for part, variable in zip(("start", "end", "step"), variables):
                fields.append((f"{name}.{part}", variable, "str", ()))
        fields += [
            ("scan.outer_temperature.wait_s", self.ppms_temperature_delay_var, "str", ()),
            ("scan.settle_s", self.ppms_field_scan_stable_var, "str", ()),
            ("scan.acquire_s", self.ppms_acquisition_time_var, "str", ()),
            ("manual.temperature.target_k", self.ppms_temperature_target_var, "str", ()),
            ("manual.temperature.rate_k_min", self.ppms_temperature_rate_var, "str", ()),
            ("manual.field.target_oe", self.ppms_field_target_var, "str", ()),
            ("manual.field.rate_oe_s", self.ppms_field_rate_var, "str", ()),
            ("manual.current.amp_ma", self.ppms_transport_current_var, "str", ()),
            ("manual.current.frequency_hz", self.ppms_transport_frequency_var, "str", ()),
            ("manual.angle.target_deg", self.ppms_motor_target_var, "str", ()),
            ("manual.angle.decel", self.ppms_motor_speed_var, "str", ()),
        ]
        return fields

    def _ppms_last_fields(self) -> list[tuple[str, object, str, tuple]]:
        """(key, variable, kind, choices) of the last settings: the PPMS
        link first (the backend resets the port), then the preset's
        values, the save box, the instruments and the lock-ins."""
        fields = [
            (
                "connections.ppms_backend",
                self.ppms_backend_var,
                "str",
                (PPMS_QDINSTRUMENT_BACKEND, PPMS_MULTIPYVU_BACKEND),
            ),
            ("connections.ppms_host", self.ppms_host_var, "str", ()),
            ("connections.ppms_port", self.ppms_port_var, "port", ()),
            *self._ppms_preset_fields(),
            ("save.folder", self.ppms_save_folder_var, "str", ()),
            ("save.file_name", self.ppms_file_name_var, "str", ()),
            ("connections.6221_max_v", self.ppms_transport_compliance_var, "str", ()),
        ]
        for key, variable in self.ppms_resource_vars.items():
            choices = PPMS_SR830_RESOURCE_OPTIONS if key in PPMS_SR830_KEYS else ()
            fields.append((f"connections.resource.{key}", variable, "str", tuple(choices)))
        harmonics = tuple(str(choice) for choice in PPMS_HARMONIC_CHOICES)
        for key in PPMS_SR830_KEYS:
            variable = self._ppms_harmonic_var(key)
            if variable is not None:
                fields.append((f"lockin.{key}.harmonic", variable, "str", harmonics))
        for key, variable in self.ppms_lockin_selection.items():
            fields.append((f"lockin.{key}.measure", variable, "bool", ()))
        time_constant = getattr(self, "ppms_sr830_time_constant_var", None)
        if time_constant is not None:
            fields.append(
                (
                    "lockin.sr830_tc",
                    time_constant,
                    "str",
                    tuple(STFMR_LOCKIN_SR830_TIME_CONSTANTS),
                )
            )
        fields += [
            ("zurich.device", self.zurich_resource, "str", ()),
            (
                "zurich.reference",
                self.zurich_reference,
                "str",
                tuple(NONLOCAL_MFLI_REFERENCE_INPUTS),
            ),
            ("zurich.harmonic", self.zurich_harmonic, "str", ("1", "2", "3", "1+2", "1+2+3")),
            ("zurich.tc_s", self.zurich_timeconstant, "str", ()),
        ]
        return fields

    @staticmethod
    def _ppms_read_field(variable, kind: str):
        """The variable's value as saved; None when it cannot be read (a
        port box holding text)."""
        try:
            value = variable.get()
        except (tk.TclError, ValueError, TypeError):
            return None
        if kind == "bool":
            return bool(value)
        if kind == "port":
            try:
                return int(value)
            except (TypeError, ValueError):
                return None
        return str(value)

    @staticmethod
    def _ppms_accepts(value, kind: str, choices: tuple) -> bool:
        """Whether a remembered value may go into a box of this kind."""
        if kind == "bool":
            return isinstance(value, bool)
        if kind == "port":
            return (
                isinstance(value, int)
                and not isinstance(value, bool)
                and 1 <= value <= 65535
            )
        if not isinstance(value, str):
            return False
        return not choices or value in choices

    def _ppms_values(self, fields) -> dict[str, object]:
        values = {}
        for key, variable, kind, _choices in fields:
            value = self._ppms_read_field(variable, kind)
            if value is not None:
                values[key] = value
        return values

    def _ppms_fill_values(self, fields, values: dict) -> list[str]:
        """Put the remembered values into their boxes; return the keys
        filled.  A value of the wrong kind, or not one of its box's
        choices, is skipped (its box keeps what it shows)."""
        filled = []
        self._ppms_filling_values = True
        try:
            for key, variable, kind, choices in fields:
                if key not in values:
                    continue
                value = values[key]
                if not self._ppms_accepts(value, kind, choices):
                    continue
                variable.set(value)
                filled.append(key)
                if key == "connections.ppms_backend":
                    self._on_ppms_backend_changed()
                elif key == "scan.mode":
                    # The mode's own rows and defaults first; the
                    # remembered row values follow.
                    change_mode = getattr(self, "ppms_change_scan_mode", None)
                    if callable(change_mode):
                        change_mode()
        finally:
            self._ppms_filling_values = False
        if "scan.acquire_s" in filled:
            mode = str(self.ppms_simple_mode.get())
            default = f"{PPMS_TEMPERATURE_ACQUISITION_S if mode == 'Temperature' else PPMS_ACQUISITION_S:g}"
            self.ppms_acquisition_default_shown = (
                default
                if str(self.ppms_acquisition_time_var.get()).strip() == default
                else None
            )
        if "lockin.sr830_tc" in filled:
            # Nothing is connected yet at start; Connect sets this choice.
            if not any(
                getattr(self.state.ppms_instrument_controllers.get(key), "connected", False)
                for key in PPMS_SR830_KEYS
            ):
                self.ppms_sr830_time_constant_applied = str(
                    self.ppms_sr830_time_constant_var.get()
                )
        if any(key.startswith("lockin.") for key in filled):
            self._on_ppms_measure_changed()
        self._refresh_ppms_preset_shown()
        return filled

    # --- the Preset row of the Scan card ---

    def _build_ppms_preset_row(self, scan, row: int) -> None:
        self.ppms_preset_selected: str | None = None
        self.ppms_preset_shown_var = tk.StringVar(value="")
        self.ppms_preset_is_edited = False
        # Under the row's name, small like "sweep" under "Field (Oe)": the
        # preset folder's name, and "edited" first after a box was changed,
        # so the box itself keeps its room for the preset's name.
        box = ttk.Frame(scan)
        box.grid(row=row, column=0, sticky="ew")
        box.columnconfigure(0, weight=1)
        ttk.Label(box, text="Preset", style="PPMSRowName.TLabel").grid(
            row=0, column=0, sticky="w"
        )
        self.ppms_preset_caption_var = tk.StringVar(value="")
        caption = ttk.Label(box, style="PPMSHint.TLabel", width=1)
        caption.grid(row=1, column=0, sticky="ew")
        show_trimmed(caption, self.ppms_preset_caption_var)
        self.ppms_preset_caption_label = caption
        combo = ttk.Combobox(
            scan,
            textvariable=self.ppms_preset_shown_var,
            values=self._ppms_preset_choices(),
            state="readonly",
            # Narrow, like the boxes below it, so this row never widens
            # the card's shared columns.
            width=6,
        )
        combo.grid(
            row=row, column=1, columnspan=2, sticky="ew", padx=2,
            pady=(0, self._ppms_px(6)),
        )
        combo.configure(postcommand=self._ppms_preset_list_opening)
        combo.bind("<<ComboboxSelected>>", self._on_ppms_preset_chosen)
        for sequence in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            combo.bind(sequence, lambda _event: "break")
        attach_tooltip(
            combo,
            "Saved Scan and Manual values: choose one to fill in the boxes "
            "(nothing is set or started). The presets of one folder show; "
            f'"{CHOOSE_PRESET_FOLDER}" at the end changes the folder.',
        )
        self.ppms_control_widgets.append(combo)
        self.ppms_preset_combo = combo
        save = ttk.Button(
            scan, text="Save…", style="Compact.TButton",
            command=self.save_ppms_preset, width=4,
        )
        save.grid(row=row, column=3, sticky="ew", padx=2, pady=(0, self._ppms_px(6)))
        delete = ttk.Button(
            scan, text="Delete", style="Compact.TButton",
            command=self.delete_ppms_preset, width=4,
        )
        delete.grid(row=row, column=4, sticky="ew", padx=2, pady=(0, self._ppms_px(6)))
        self.ppms_preset_save_button = save
        self.ppms_preset_delete_button = delete
        # Locked while a scan runs, like the boxes, but usable before
        # anything is connected.
        self.ppms_control_widgets += [save, delete]
        self.ppms_editable_buttons = getattr(self, "ppms_editable_buttons", [])
        self.ppms_editable_buttons += [save, delete]

    def _ppms_settings_store(self) -> PPMSSettingsStore | None:
        store = getattr(getattr(self, "shell", None), "settings_store", None)
        return store if isinstance(store, PPMSSettingsStore) else None

    def _ppms_preset_names(self) -> list[str]:
        store = self._ppms_settings_store()
        return store.preset_names() if store is not None else []

    def _ppms_preset_list_opening(self) -> None:
        """The drop-down opens: list the folder's presets as they are now."""
        store = self._ppms_settings_store()
        if store is None:
            return
        try:
            store.refresh_presets()
        except SettingsError:
            pass  # said when saving; the list stays as it was
        self._refresh_ppms_preset_shown()

    def _ppms_preset_choices(self) -> tuple[str, ...]:
        """The drop-down: the folder's presets, then "Choose folder…"."""
        if self._ppms_settings_store() is None:
            return ()
        return (*self._ppms_preset_names(), CHOOSE_PRESET_FOLDER)

    def _ppms_preset_folder_shown(self) -> str:
        store = self._ppms_settings_store()
        if store is None:
            return ""
        folder = Path(store.preset_folder)
        return folder.name or str(folder)

    def _ppms_preset_edited(self, name: str) -> bool:
        store = self._ppms_settings_store()
        saved = store.presets.get(name) if store is not None else None
        if saved is None:
            return True
        current = self._ppms_values(self._ppms_preset_fields())
        return any(
            key in current and str(current[key]).strip() != str(value).strip()
            for key, value in saved.items()
        )

    def _refresh_ppms_preset_shown(self, *_args) -> None:
        """The Preset box: the preset's name, empty when none was chosen or
        it was deleted; "edited" under the row's name after a box was
        changed."""
        if getattr(self, "_ppms_filling_values", False):
            return
        shown = getattr(self, "ppms_preset_shown_var", None)
        if shown is None:
            return
        names = self._ppms_preset_names()
        combo = getattr(self, "ppms_preset_combo", None)
        if combo is not None:
            combo.configure(values=self._ppms_preset_choices())
        name = getattr(self, "ppms_preset_selected", None)
        if name not in names:
            self.ppms_preset_selected = name = None
        text = "" if name is None else name
        if shown.get() != text:
            shown.set(text)
        edited = name is not None and self._ppms_preset_edited(name)
        self.ppms_preset_is_edited = edited
        folder = self._ppms_preset_folder_shown()
        caption_text = " · ".join(part for part in ("edited" if edited else "", folder) if part)
        caption = getattr(self, "ppms_preset_caption_var", None)
        if caption is not None and caption.get() != caption_text:
            caption.set(caption_text)

    def _watch_ppms_preset_fields(self) -> None:
        if getattr(self, "ppms_preset_shown_var", None) is None:
            return  # a page built without its Scan card (tests)
        for _key, variable, _kind, _choices in self._ppms_preset_fields():
            variable.trace_add("write", self._refresh_ppms_preset_shown)

    def _on_ppms_preset_chosen(self, _event=None) -> None:
        store = self._ppms_settings_store()
        name = str(self.ppms_preset_shown_var.get())
        if name == CHOOSE_PRESET_FOLDER:
            self._refresh_ppms_preset_shown()
            if store is not None and not self.state.scan_running:
                self.choose_ppms_preset_folder()
            return
        values = store.presets.get(name) if store is not None else None
        if values is None or self.state.scan_running:
            self._refresh_ppms_preset_shown()
            return
        self.ppms_preset_selected = name
        filled = self._ppms_fill_values(self._ppms_preset_fields(), values)
        self.shell.thread_log(
            f"PPMS preset {name!r} filled in ({len(filled)} values; nothing was set or started)"
        )

    def choose_ppms_preset_folder(self) -> None:
        """The folder picker for the presets: from then on the drop-down
        shows that folder's presets and Save… saves there.  Nothing in the
        boxes changes."""
        store = self._ppms_settings_store()
        if store is None:
            return
        current = Path(store.preset_folder)
        folder = filedialog.askdirectory(
            parent=self.root,
            title="Select the folder of your PPMS presets",
            initialdir=str(current),
        )
        if not folder:
            return
        try:
            warning = store.use_preset_folder(folder)
        except SettingsError as error:
            self.shell.thread_log(f"PPMS presets: {error}")
            messagebox.showerror("Preset folder", str(error), parent=self.root)
            return
        self.ppms_preset_folder_missing = None
        self.ppms_preset_selected = None
        self._refresh_ppms_preset_shown()
        count = len(store.presets)
        self.shell.thread_log(
            f"PPMS presets: folder {store.preset_folder} ({count} preset"
            f"{'' if count == 1 else 's'}; nothing in the boxes changed)"
        )
        if warning:
            self.shell.thread_log(f"PPMS settings warning: {warning}")
            messagebox.showwarning("PPMS settings", warning, parent=self.root)

    def save_ppms_preset(self) -> None:
        title = "Save preset"
        store = self._ppms_settings_store()
        if store is None:
            messagebox.showerror(
                title, "Presets cannot be saved in this window.", parent=self.root
            )
            return
        typed = simpledialog.askstring(
            title,
            "Name for the current Scan and Manual values\n"
            f"(at most {PRESET_NAME_MAX_CHARS} characters), saved in the folder\n"
            f"{store.preset_folder}:",
            initialvalue=getattr(self, "ppms_preset_selected", None) or "",
            parent=self.root,
        )
        if typed is None:
            return
        try:
            name = validate_preset_name(typed)
        except ValueError as error:
            messagebox.showerror(title, str(error), parent=self.root)
            return
        values = self._ppms_values(self._ppms_preset_fields())
        try:
            store.refresh_presets()  # someone else may have saved this name
        except SettingsError as error:
            self.shell.thread_log(f"PPMS preset {name!r} not saved: {error}")
            messagebox.showerror("Preset not saved", str(error), parent=self.root)
            return
        if name in store.presets:
            if store.presets[name] == values:
                self.ppms_preset_selected = name
                self._refresh_ppms_preset_shown()
                return
            if not messagebox.askyesno(
                "Replace preset",
                f"A preset named “{name}” already exists.\n\n"
                "Replace its values with the ones shown now?",
                icon="warning",
                default="no",
                parent=self.root,
            ):
                return
        try:
            name = store.save_preset(name, values)
        except SettingsError as error:
            self.shell.thread_log(f"PPMS preset {name!r} not saved: {error}")
            messagebox.showerror("Preset not saved", str(error), parent=self.root)
            return
        self.ppms_preset_selected = name
        self._refresh_ppms_preset_shown()
        self.shell.thread_log(
            f"PPMS preset {name!r} saved to {store.presets_file.path}"
        )

    def delete_ppms_preset(self) -> None:
        title = "Delete preset"
        store = self._ppms_settings_store()
        name = getattr(self, "ppms_preset_selected", None)
        if store is None or name is None or name not in store.presets:
            messagebox.showinfo(
                title, "Choose the preset to delete first.", parent=self.root
            )
            return
        if not messagebox.askyesno(
            title,
            f"Delete the preset “{name}”?\n\nThe boxes keep what they show.",
            icon="warning",
            default="no",
            parent=self.root,
        ):
            return
        try:
            store.delete_preset(name)
        except SettingsError as error:
            self.shell.thread_log(f"PPMS preset {name!r} not deleted: {error}")
            messagebox.showerror("Preset not deleted", str(error), parent=self.root)
            return
        self.ppms_preset_selected = None
        self._refresh_ppms_preset_shown()
        self.shell.thread_log(f"PPMS preset {name!r} deleted")

    # --- the last settings ---

    def restore_ppms_last_settings(self) -> None:
        """Fill in the boxes from the last settings (at start).  Problems
        reading the files are shown once the window is up."""
        store = self._ppms_settings_store()
        if store is None or getattr(self, "ppms_preset_shown_var", None) is None:
            return
        values = store.load()
        filled = self._ppms_fill_values(self._ppms_last_fields(), values)
        folder = values.get("preset.folder")
        if isinstance(folder, str) and folder:
            try:
                warning = store.use_preset_folder(folder)
            except SettingsError as error:
                # Kept for next time (a network drive may be back then).
                self.ppms_preset_folder_missing = folder
                warning = (
                    f"{error} The presets beside the program show until you "
                    f'choose a folder ("{CHOOSE_PRESET_FOLDER}").'
                )
            if warning:
                store.warnings.append(warning)
        run_folder = values.get(LAST_RUN_FOLDER_KEY)
        run_name = values.get(LAST_RUN_NAME_KEY)
        if isinstance(run_folder, str) and isinstance(run_name, str):
            self.ppms_last_run_place = (run_folder, run_name)
        name = values.get("preset.selected")
        if isinstance(name, str) and name in store.presets:
            self.ppms_preset_selected = name
        self._refresh_ppms_preset_shown()
        if filled:
            self.shell.thread_log(
                f"PPMS: {len(filled)} settings from the last session filled in from "
                f"{store.last_file.path} (nothing connected or started)"
            )
        for warning in store.warnings:
            self.shell.thread_log(f"PPMS settings warning: {warning}")
        if store.warnings:
            text = "\n\n".join(store.warnings)
            try:
                # Once the window is up.
                self.root.after(
                    800,
                    lambda: messagebox.showwarning("PPMS settings", text, parent=self.root),
                )
            except (tk.TclError, AttributeError):
                pass

    def save_ppms_last_settings(self) -> str | None:
        """Save the boxes as the last settings; the error text if that
        failed (also in the log), None when saved or there is nowhere to
        save."""
        store = self._ppms_settings_store()
        if store is None:
            return None
        values = self._ppms_values(self._ppms_last_fields())
        name = getattr(self, "ppms_preset_selected", None)
        if name:
            values["preset.selected"] = name
        last_run = getattr(self, "ppms_last_run_place", None)
        if last_run:
            values[LAST_RUN_FOLDER_KEY], values[LAST_RUN_NAME_KEY] = last_run
        if Path(store.preset_folder) != Path(store.directory):
            values["preset.folder"] = str(store.preset_folder)
        elif getattr(self, "ppms_preset_folder_missing", None):
            values["preset.folder"] = self.ppms_preset_folder_missing
        try:
            store.save_last(values, app_version=APP_VERSION)
        except SettingsError as error:
            self.shell.thread_log(f"PPMS settings not saved: {error}")
            return str(error)
        return None

    def _ppms_same_save_place(self) -> bool:
        """The folder and the file name on the Scan card are the ones of the
        last scan that started (this session or, from the last settings, an
        earlier one).  Presets play no part (user, 2026-12-13)."""
        last = getattr(self, "ppms_last_run_place", None)
        folder = getattr(self, "ppms_save_folder_var", None)
        name = getattr(self, "ppms_file_name_var", None)
        if not last or folder is None or name is None:
            return False
        folder_text = str(folder.get()).strip()
        if not folder_text:
            return False

        def same_folder(a: str, b: str) -> bool:
            return os.path.normcase(os.path.normpath(a)) == os.path.normcase(
                os.path.normpath(b)
            )

        return same_folder(folder_text, last[0]) and str(name.get()).strip() == last[1]

    def _ppms_confirm_new_save_place(self) -> bool:
        """At Start: when the folder and the file name are unchanged since
        the last run, ask before starting (No is the default)."""
        if not self._ppms_same_save_place():
            return True
        folder, name = self.ppms_last_run_place
        return bool(
            messagebox.askyesno(
                "Folder and file name not changed",
                "The folder and file name are the same as the last run:\n\n"
                f"Folder: {folder}\nFile name: {name}\n\n"
                "Start anyway?",
                icon="warning",
                default="no",
                parent=self.root,
            )
        )

    def _ppms_chosen_folder(self) -> str:
        folder = getattr(self, "ppms_save_folder_var", None)
        text = str(folder.get()).strip() if folder is not None else ""
        return text if text and Path(text).is_dir() else ""

    def _choose_ppms_save_folder(self) -> str:
        """The folder picker; the folder chosen, or "" when cancelled."""
        current = str(self.ppms_save_folder_var.get()).strip()
        where = {"initialdir": current} if current and Path(current).is_dir() else {}
        folder = filedialog.askdirectory(
            parent=self.root, title="Select the folder for the PPMS run", **where
        )
        if folder:
            self.ppms_save_folder_var.set(str(folder))
        return str(folder or "")

    # --- the Manual card ---

    def _build_ppms_manual_card(self, left) -> None:
        pad = self._ppms_px(10)
        manual = ttk.LabelFrame(
            left, text="", style="Card.TLabelframe",
            padding=(self._ppms_px(14), self._ppms_px(7)),
        )
        manual.grid(row=1, column=0, sticky="nsew", pady=(self._ppms_px(8), 0))
        manual.columnconfigure(0, weight=1)
        self.ppms_manual_card = manual

        def row_frame(row: int, name: str):
            if row > 1:
                ttk.Separator(manual, orient="horizontal").grid(
                    row=2 * row - 1, column=0, sticky="ew", pady=(self._ppms_px(3), 0)
                )
            frame = ttk.Frame(manual)
            frame.grid(row=2 * row, column=0, sticky="nsew")
            manual.rowconfigure(2 * row, weight=1)
            self._ppms_card_grid(frame)
            frame.rowconfigure(0, weight=1)
            frame.rowconfigure(3, weight=1)
            ttk.Label(frame, text=name, style="PPMSRowName.TLabel").grid(
                row=2, column=0, sticky="w"
            )
            return frame

        self.ppms_manual_captions = []

        def entry(frame, column, caption, variable, target=None):
            shown = ttk.Label(frame, text=caption, style="PPMSCaption.TLabel")
            shown.grid(row=1, column=column, sticky="w", padx=2)
            self.ppms_manual_captions.append(shown)
            widget = ttk.Entry(frame, textvariable=variable, width=6)
            # The caption also shows on the field itself, for a short
            # window that leaves the captions out.
            attach_tooltip(widget, caption)
            widget.grid(row=2, column=column, sticky="ew", padx=2, pady=(0, 2))
            self.ppms_control_widgets.append(widget)
            if target:
                self.ppms_scan_target_widgets.setdefault(target, []).append(widget)
            return widget

        def button(frame, column, text, command, target=None, *, control=True, accent=True):
            # Set / On / Move in blue, as in the mockup; Off is red (its
            # role), Persist plain.
            options = (
                {"style": self._ppms_style("Accent.TButton", "TButton")} if accent else {}
            )
            widget = ttk.Button(frame, text=text, command=command, width=4, **options)
            widget.grid(row=2, column=column, sticky="ew", padx=2, pady=(0, 2))
            if control:
                self.ppms_control_widgets.append(widget)
            if target:
                self.ppms_scan_target_widgets.setdefault(target, []).append(widget)
            return widget

        temperature = row_frame(1, "Temp")
        # The card's title and its lock note share the first row's caption
        # line (the label column and the two button columns are free there),
        # so the card has no title line of its own (2026-12-13: one page at
        # 125 % with every caption shown).
        header = temperature
        ttk.Label(header, text="Manual", style="PPMSCardTitle.TLabel").grid(
            row=1, column=0, sticky="w"
        )
        self.ppms_manual_note_var = tk.StringVar(value="")
        note = ttk.Label(header, style="PPMSLock.TLabel", width=1, anchor="e")
        note.grid(row=1, column=3, columnspan=2, sticky="ew", padx=(self._ppms_px(4), 2))
        show_trimmed(note, self.ppms_manual_note_var)
        self.ppms_manual_header = header
        entry(temperature, 1, "Target (K)", self.ppms_temperature_target_var, "Temperature")
        entry(temperature, 2, "Rate (K/min)", self.ppms_temperature_rate_var)
        button(temperature, 4, "Set", self.set_ppms_temperature, "Temperature")

        field = row_frame(2, "Field")
        entry(field, 1, "Target (Oe)", self.ppms_field_target_var, "Field")
        entry(field, 2, "Rate (Oe/s)", self.ppms_field_rate_var)
        self.ppms_persistent_button = button(
            field, 3, "Persist", self.switch_ppms_persistent, accent=False
        )
        button(field, 4, "Set", self.set_ppms_field, "Field")

        current = row_frame(3, "Current")
        entry(current, 1, "Amp (mA)", self.ppms_transport_current_var, "Current")
        entry(current, 2, "Freq (Hz)", self.ppms_transport_frequency_var, "Frequency")
        self.ppms_current_off_button = button(
            current, 3, "Off", self.ppms_sources_off, control=False, accent=False
        )
        button(current, 4, "On", self._ppms_set_current_direct, "Current")

        angle = row_frame(4, "Angle")
        entry(angle, 1, "Target (°)", self.ppms_motor_target_var, "Angle")
        entry(angle, 2, "Decel (0–14)", self.ppms_motor_speed_var)
        self.ppms_motor_move_button = button(
            angle, 4, "Move", lambda: self._ppms_motor_action("move"), "Angle",
            control=False,
        )

    # --- the Instruments bar ---

    def _build_ppms_instruments_bar(self, master) -> None:
        """The Instruments status, on the Connections page under the
        table (Jack, 2026-12-12)."""
        bar = ttk.LabelFrame(
            master, text="", style="Card.TLabelframe",
            padding=(self._ppms_px(16), self._ppms_px(10)),
        )
        bar.grid(row=1, column=0, sticky="ew", pady=(self._ppms_px(14), 0))
        bar.columnconfigure(0, weight=1)
        self.ppms_instruments_bar = bar
        top = ttk.Frame(bar)
        top.grid(row=0, column=0, sticky="w")
        self.ppms_instruments_count_var = tk.StringVar(value="Instruments 0/7")
        ttk.Label(
            top, textvariable=self.ppms_instruments_count_var, style="PPMSRowName.TLabel"
        ).grid(row=0, column=0, sticky="w")
        dot = self._ppms_px(9)
        gap = self._ppms_px(5)
        dots = tk.Canvas(
            top,
            width=len(PPMS_INSTRUMENT_NAMES) * (dot + gap),
            height=dot + 2,
            highlightthickness=0,
            background=THEME_COLORS["surface"],
        )
        dots.grid(row=0, column=1, sticky="w", padx=(self._ppms_px(8), 0))
        self.ppms_instrument_dots = dots
        self.ppms_instrument_dot_items = {}
        for index, (key, _name) in enumerate(PPMS_INSTRUMENT_NAMES):
            x = index * (dot + gap) + 1
            self.ppms_instrument_dot_items[key] = dots.create_oval(
                x, 1, x + dot, 1 + dot, fill=PPMS_DOT_COLORS["off"], outline=""
            )
        dots.bind("<Motion>", self._ppms_dot_hover, add="+")
        dots.bind("<Leave>", lambda _event: self._refresh_ppms_instruments_bar(), add="+")
        self.ppms_instruments_note_var = tk.StringVar(value="")
        note = ttk.Label(bar, style="PPMSCaption.TLabel", width=1)
        note.grid(row=1, column=0, sticky="ew")
        show_trimmed(note, self.ppms_instruments_note_var)
        self.ppms_instruments_note = note

    def _ppms_instrument_states(self) -> dict[str, bool]:
        controllers = self.state.ppms_instrument_controllers
        states = {"ppms": bool(self.state.ppms_environment_controller.connected)}
        for key, _name in PPMS_INSTRUMENT_NAMES[1:-1]:
            controller = controllers.get(key)
            states[key] = bool(controller is not None and controller.connected)
        states["zurich"] = bool(self.state.zurich_controller.mfli_connected)
        return states

    def _ppms_scan_missing(self) -> list[str]:
        """The instruments the chosen scan needs that are not connected: the
        PPMS, the 6221 and every lock-in ticked Measure."""
        states = self._ppms_instrument_states()
        names = dict(PPMS_INSTRUMENT_NAMES)
        needed = ["ppms", "6221"] + [
            key
            for key in (*self._ppms_sr830_keys(), "zurich")
            if key in self.ppms_lockin_selection and self.ppms_lockin_selection[key].get()
        ]
        return [names[key] for key in needed if not states.get(key)]

    def _refresh_ppms_instruments_bar(self, *_args) -> None:
        if not hasattr(self, "ppms_instrument_dots"):
            return
        states = self._ppms_instrument_states()
        missing = self._ppms_scan_missing()
        names = dict(PPMS_INSTRUMENT_NAMES)
        connected = sum(states.values())
        self.ppms_instruments_count_var.set(
            f"Instruments {connected}/{len(PPMS_INSTRUMENT_NAMES)}"
        )
        for key, item in self.ppms_instrument_dot_items.items():
            color = (
                PPMS_DOT_COLORS["on"]
                if states.get(key)
                else PPMS_DOT_COLORS["fault"]
                if names[key] in missing
                else PPMS_DOT_COLORS["off"]
            )
            self.ppms_instrument_dots.itemconfigure(item, fill=color)
        offline = [names[key] for key, _name in PPMS_INSTRUMENT_NAMES if not states.get(key)]
        safety = bool(self.ppms_control_safety_var.get())
        if missing:
            text = "Needed for this scan: " + ", ".join(missing) + " not connected"
        elif not safety:
            text = "Tick Safe to control below"
        elif offline:
            text = ", ".join(offline) + " not connected"
        else:
            text = "All connected"
        self.ppms_instruments_note_var.set(text)
        self.ppms_instruments_note.configure(
            style="PPMSError.TLabel" if missing or not safety else "PPMSCaption.TLabel"
        )
        blockers = tuple(missing) + (() if safety else ("safety",))
        self.ppms_missing_shown = blockers

    def _ppms_dot_hover(self, event) -> None:
        dot = self._ppms_px(9) + self._ppms_px(5)
        index = int(getattr(event, "x", 0)) // max(1, dot)
        if not 0 <= index < len(PPMS_INSTRUMENT_NAMES):
            return
        key, name = PPMS_INSTRUMENT_NAMES[index]
        state = "connected" if self._ppms_instrument_states().get(key) else "not connected"
        self.ppms_instruments_note_var.set(f"{name}: {state}")

    # --- the Connections panel ---

    def _ppms_connection_row(self, panel, row, lamp_key, text, status_var):
        """One instrument on one line, as in the mockup: its lamp and name,
        its address (and, for a lock-in, its harmonic and Measure), its
        status, and one Connect / Disconnect button."""
        pady = (self._ppms_px(6), self._ppms_px(6))
        lamp = self.shell._create_connection_indicator(panel, lamp_key)
        lamp.grid(row=row, column=0, sticky="w", pady=pady)
        name = ttk.Label(panel, text=text, style="PPMSRowName.TLabel")
        name.grid(row=row, column=0, sticky="w", padx=(self._ppms_px(16), self._ppms_px(6)),
                  pady=pady)
        details = ttk.Frame(panel)
        details.grid(row=row, column=1, sticky="w", padx=2, pady=pady)
        status = ttk.Label(panel, style="PPMSStatus.TLabel", width=1)
        status.grid(row=row, column=2, sticky="ew", padx=(self._ppms_px(8), 2), pady=pady)
        show_trimmed(status, status_var)
        return lamp, name, status, details

    def _ppms_toggle_pair(self, panel, row, connect, disconnect):
        """Connect and Disconnect share one cell; one shows at a time."""
        for button in (connect, disconnect):
            button.grid(row=row, column=3, sticky="ew", padx=(2, 0),
                        pady=(self._ppms_px(6), self._ppms_px(6)))
        disconnect.grid_remove()
        pairs = getattr(self, "ppms_connection_toggles", None)
        if pairs is None:
            pairs = self.ppms_connection_toggles = []
        pairs.append((connect, disconnect))

    def _sync_ppms_connection_toggles(self) -> None:
        """Show Disconnect for each connected instrument, Connect for the
        others."""
        if not getattr(self, "ppms_connection_toggles", None):
            return
        try:
            states = self._ppms_instrument_states()
        except Exception:
            return
        keys = {}
        if hasattr(self, "ppms_connect_button"):
            keys["ppms"] = (self.ppms_connect_button, self.ppms_disconnect_button)
        for key, button in getattr(self, "ppms_device_connect_buttons", {}).items():
            keys[key] = (button, self.ppms_device_disconnect_buttons[key])
        if hasattr(self, "zurich_connect_button"):
            keys["zurich"] = (self.zurich_connect_button, self.zurich_disconnect_button)
        for key, (connect, disconnect) in keys.items():
            try:
                if states.get(key):
                    connect.grid_remove()
                    disconnect.grid()
                else:
                    disconnect.grid_remove()
                    connect.grid()
            except (tk.TclError, AttributeError, TypeError):
                continue

    def _ppms_lockin_status(self, status_var, range_var):
        """A lock-in's status with its input range: "Locked · 100 mV"."""
        shown = tk.StringVar(value=str(status_var.get()))

        def refresh(*_args) -> None:
            status = str(status_var.get())
            scale = str(range_var.get()).replace("Autorange", "").strip()
            connected = status not in ("Not connected", "")
            shown.set(f"{status} · {scale}" if connected and scale and scale != "ON" else status)

        status_var.trace_add("write", refresh)
        range_var.trace_add("write", refresh)
        refresh()
        return shown

    def _make_ppms_connections_window(self, outer):
        """Connections is a page of its own, the first tab before Measure
        and Log (Jack, 2026-12-12: connect first, then measure), so the
        Measure page never changes when it is shown."""
        tab = getattr(self.shell, "connections_tab", None)
        if isinstance(tab, tk.Misc):
            return tab
        # Stand-in widgets in the tests have no real notebook.
        return ttk.Frame(outer)

    def _build_ppms_connections_panel(self, outer) -> None:
        """The Connections window (2026-12-12 mockup's card): a header with
        Connect all, a caption, one line per instrument, the shared lock-in
        settings in a footer, and the one error line."""
        window = self._make_ppms_connections_window(outer)
        column = ttk.Frame(window)
        column.grid(row=0, column=0, sticky="nw",
                    padx=self._ppms_px(20), pady=self._ppms_px(18))
        self.ppms_connections_column = column
        panel = ttk.LabelFrame(
            column,
            text="",
            style="Card.TLabelframe",
            padding=(self._ppms_px(18), self._ppms_px(14)),
        )
        panel.grid(row=0, column=0, rowspan=3, sticky="new")
        self.ppms_connections_window = window
        self.ppms_connections_frame = panel
        panel.columnconfigure(0, minsize=self._ppms_px(120))
        panel.columnconfigure(1, weight=1)
        panel.columnconfigure(2, minsize=self._ppms_px(150))
        panel.columnconfigure(3, minsize=self._ppms_px(96))
        self.ppms_instruments_frame = panel
        labels = {
            "6221": "Keithley 6221",
            "2400": "Keithley 2400",
            **PPMS_SR830_LABELS,
        }

        header = ttk.Frame(panel)
        header.grid(row=0, column=0, columnspan=4, sticky="ew")
        header.columnconfigure(1, weight=1)
        self.ppms_connections_header = header
        ttk.Label(header, text="Connections", style="PPMSCardTitle.TLabel").grid(
            row=0, column=0, sticky="w"
        )
        self.ppms_connect_all_button = ttk.Button(
            header,
            text="Connect all",
            style=self._ppms_style("Accent.Compact.TButton", "Compact.TButton"),
            command=self.connect_all_ppms_instruments,
        )
        self.ppms_connect_all_button.grid(row=0, column=2, sticky="e")
        ttk.Button(
            header, text="Go to Measure", style="Compact.TButton",
            command=lambda: self.show_ppms_connections(False),
        ).grid(row=0, column=3, sticky="e", padx=(self._ppms_px(6), 0))
        ttk.Label(
            panel,
            text=(
                "A wrong address shows an error within 3 s."
            ),
            style="PPMSCaption.TLabel",
        ).grid(row=1, column=0, columnspan=4, sticky="w",
               pady=(self._ppms_px(2), self._ppms_px(6)))
        ttk.Separator(panel, orient="horizontal").grid(
            row=2, column=0, columnspan=4, sticky="ew"
        )

        # PPMS: its IP and port.
        first = 3
        ppms_lamp, _name, _status, address = self._ppms_connection_row(
            panel, first, "ppms_environment", "PPMS", self.ppms_connection_var
        )
        self.ppms_environment_lamp = ppms_lamp
        self.ppms_host_entry = ttk.Combobox(
            address, textvariable=self.ppms_host_var, values=PPMS_HOST_CHOICES, width=13
        )
        self.ppms_host_entry.grid(row=0, column=0)
        self.ppms_host_label = ttk.Label(address, text=":")
        self.ppms_host_label.grid(row=0, column=1, padx=2)
        self.ppms_port_entry = ttk.Spinbox(
            address, from_=1, to=65535, textvariable=self.ppms_port_var, width=6
        )
        self.ppms_port_entry.grid(row=0, column=2)
        self.ppms_connect_button = ttk.Button(
            panel, text="Connect", style="Compact.TButton",
            command=self.connect_ppms_environment,
        )
        self.ppms_disconnect_button = ttk.Button(
            panel, text="Disconnect", style="Compact.TButton",
            command=self.disconnect_ppms_environment, state="disabled",
        )
        self._ppms_toggle_pair(panel, first, self.ppms_connect_button, self.ppms_disconnect_button)

        self.ppms_instrument_cells = {}
        for index, key in enumerate(("6221", "2400", *PPMS_SR830_KEYS), 1):
            row = first + index
            if key in PPMS_SR830_KEYS:
                range_var = tk.StringVar(value="Autorange ON")
                self.ppms_sr830_range_vars[key] = range_var
                shown_var = self._ppms_lockin_status(
                    self._ppms_compact_status(self.ppms_xy_vars[key]), range_var
                )
            else:
                shown_var = self.ppms_device_connection_vars[key]
            lamp, name, status_lbl, cell = self._ppms_connection_row(
                panel, row, f"ppms_{key}", labels[key], shown_var
            )
            if key in PPMS_SR830_KEYS:
                entry = ttk.Combobox(
                    cell,
                    textvariable=self.ppms_resource_vars[key],
                    values=PPMS_SR830_RESOURCE_OPTIONS,
                    state="readonly",
                    width=15,
                )
            else:
                entry = ttk.Entry(
                    cell, textvariable=self.ppms_resource_vars[key], width=16
                )
            entry.grid(row=0, column=0, sticky="w")
            self.ppms_device_resource_widgets[key] = entry
            connect_button = ttk.Button(
                panel,
                text="Connect",
                style="Compact.TButton",
                command=lambda selected=key: self.connect_ppms_device(selected),
            )
            disconnect_button = ttk.Button(
                panel,
                text="Disconnect",
                style="Compact.TButton",
                state="disabled",
                command=lambda selected=key: self.disconnect_ppms_device(selected),
            )
            self._ppms_toggle_pair(panel, row, connect_button, disconnect_button)
            self.ppms_device_connect_buttons[key] = connect_button
            self.ppms_device_disconnect_buttons[key] = disconnect_button
            extras = ttk.Frame(cell)
            extras.grid(row=0, column=1, sticky="w", padx=(self._ppms_px(6), 0))
            if key == "6221":
                ttk.Label(extras, text="Max V", style="PPMSCaption.TLabel").grid(
                    row=0, column=0, padx=(0, 3)
                )
                compliance = ttk.Entry(
                    extras, textvariable=self.ppms_transport_compliance_var, width=5
                )
                compliance.grid(row=0, column=1)
                self.ppms_control_widgets.append(compliance)
            elif key in PPMS_SR830_KEYS:
                self._build_ppms_lockin_choice(extras, key)
            self.ppms_instrument_cells[key] = (name, labels[key], entry, lamp, status_lbl, shown_var)
        self.ppms_zurich_row = first + 1 + len(("6221", "2400", *PPMS_SR830_KEYS))

        # Under the rows: the settings every lock-in shares, the PPMS link
        # and Read now, then the error line.
        ttk.Separator(panel, orient="horizontal").grid(
            row=self.ppms_zurich_row + 1, column=0, columnspan=4, sticky="ew",
            pady=(self._ppms_px(6), 0),
        )
        footer = ttk.Frame(panel)
        footer.grid(row=self.ppms_zurich_row + 2, column=0, columnspan=4, sticky="ew",
                    pady=(self._ppms_px(8), 0))
        footer.columnconfigure(0, weight=1)
        self.ppms_connections_footer = footer
        settings = ttk.Frame(footer)
        settings.grid(row=0, column=0, sticky="w")
        tc_row = ttk.Frame(settings)
        tc_row.grid(row=0, column=0, sticky="w")
        self.ppms_sr830_tc_row = tc_row
        self._build_ppms_sr830_tc_choice(tc_row)
        self.ppms_zurich_footer = ttk.Frame(settings)
        self.ppms_zurich_footer.grid(row=0, column=1, sticky="w", padx=(self._ppms_px(14), 0))
        link = ttk.Frame(footer)
        link.grid(row=1, column=0, sticky="w", pady=(self._ppms_px(6), 0))
        ttk.Label(link, text="PPMS via").grid(row=0, column=0, padx=(0, 3))
        self.ppms_backend_combo = ttk.Combobox(
            link,
            textvariable=self.ppms_backend_var,
            values=(PPMS_QDINSTRUMENT_BACKEND, PPMS_MULTIPYVU_BACKEND),
            state="readonly",
            width=19,
        )
        self.ppms_backend_combo.grid(row=0, column=1)
        self.ppms_backend_combo.bind(
            "<<ComboboxSelected>>", self._on_ppms_backend_changed, add="+"
        )
        self.ppms_read_button = ttk.Button(
            link, text="Read now", style="Compact.TButton",
            command=self.read_ppms_environment_once, state="disabled",
        )
        self.ppms_read_button.grid(row=0, column=2, padx=(self._ppms_px(8), 0))

        self.ppms_connections_error_var = tk.StringVar(value="")
        error = ttk.Label(panel, style="PPMSSmallError.TLabel", width=1)
        error.grid(row=self.ppms_zurich_row + 3, column=0, columnspan=4, sticky="ew",
                   pady=(self._ppms_px(4), 0))
        show_trimmed(error, self.ppms_connections_error_var)
        watched = [self.ppms_connection_var, *self.ppms_device_connection_vars.values(),
                   self.zurich_status]
        for variable in watched:
            variable.trace_add("write", self._refresh_ppms_connections_error)
        self._build_ppms_instruments_bar(column)
        self._build_ppms_safety_card(column)
        self._ppms_bigger_fonts(column)
        self.ppms_connections_stacked = None
        if isinstance(window, tk.Misc) and isinstance(column, tk.Misc):
            window.bind("<Configure>", self._arrange_ppms_connections, add="+")

    def _build_ppms_safety_card(self, master) -> None:
        """Safe to control, large, at the bottom of the Connections page
        (Jack, 2026-12-12).  Until the PPMS is connected a red line says
        "Connect the PPMS first" in its place; ticking it un-greys the
        buttons on the Measure page, and a disconnect clears it."""
        card = ttk.LabelFrame(
            master, text="", style="Card.TLabelframe",
            padding=(self._ppms_px(18), self._ppms_px(14)),
        )
        card.grid(row=2, column=0, sticky="ew", pady=(self._ppms_px(14), 0))
        card.columnconfigure(0, weight=1)
        self.ppms_safety_card = card
        wait = ttk.Label(card, text="Connect the PPMS first", style="PPMSSafetyWait.TLabel")
        wait.grid(row=0, column=0, sticky="w")
        self.ppms_safety_wait_label = wait
        check = ttk.Checkbutton(
            card,
            text="Safe to control",
            variable=self.ppms_control_safety_var,
            command=self._update_ppms_control_ui,
            style="PPMSSafety.TCheckbutton",
        )
        check.grid(row=0, column=0, sticky="w")
        check.grid_remove()
        self.ppms_safety_check = check
        for widget in (wait, check):
            try:
                widget._look_keep = True
            except (AttributeError, TypeError):
                pass
        caption = ttk.Label(
            card,
            text=(
                "Tick when the sample, ranges, wiring and motor clearance are "
                "checked and no other program is in control (MultiVu stays "
                "usable). This un-greys Set, Move, On and Start on Measure."
            ),
            style="PPMSCaption.TLabel",
            wraplength=self._ppms_px(420),
            justify="left",
        )
        caption.grid(row=1, column=0, sticky="ew", pady=(self._ppms_px(6), 0))
        self.ppms_safety_caption = caption

        def rewrap(event, label=caption):
            # Lines as wide as the card, so the text takes fewer lines
            # (2026-12-13: it wrapped at half the card's width).
            width = int(getattr(event, "width", 0) or 0)
            try:
                current = int(float(str(label.cget("wraplength") or 0)))
            except (tk.TclError, ValueError):
                current = 0
            if width > 50 and current != width:
                label.configure(wraplength=width)

        if callable(getattr(caption, "bind", None)):
            caption.bind("<Configure>", rewrap, add="+")

    def _arrange_ppms_connections(self, _event=None) -> None:
        """Instruments and Safe to control go under the table when the page
        is tall enough, and beside it when it is not (a laptop at 125 %)."""
        column = self.ppms_connections_column
        window = self.ppms_connections_window
        try:
            room = int(window.winfo_height())
            if room <= 1:
                return
            gap = self._ppms_px(14)
            need = (
                self.ppms_connections_frame.winfo_reqheight()
                + self.ppms_instruments_bar.winfo_reqheight()
                + self.ppms_safety_card.winfo_reqheight()
                + 2 * gap + 2 * self._ppms_px(18)
            )
            stacked = room >= need
            if stacked == self.ppms_connections_stacked:
                return
            self.ppms_connections_stacked = stacked
            if stacked:
                self.ppms_connections_frame.grid_configure(rowspan=1)
                self.ppms_instruments_bar.grid_configure(
                    row=1, column=0, padx=0, pady=(gap, 0), sticky="ew")
                self.ppms_safety_card.grid_configure(
                    row=2, column=0, padx=0, pady=(gap, 0), sticky="ew")
            else:
                self.ppms_connections_frame.grid_configure(rowspan=3)
                self.ppms_instruments_bar.grid_configure(
                    row=0, column=1, padx=(gap, 0), pady=0, sticky="new")
                self.ppms_safety_card.grid_configure(
                    row=1, column=1, padx=(gap, 0), pady=(gap, 0), sticky="new")
        except (tk.TclError, AttributeError, TypeError):
            return

    def _ppms_bigger_fonts(self, master) -> None:
        """One size larger on the Connections page, which has the room
        (Jack, 2026-12-12).  Each label, button and box gets a style one
        point larger than its own (it inherits everything else)."""
        if not isinstance(master, tk.Misc):
            return
        style = ttk.Style(self.root)
        fonts = {}

        def bigger(spec):
            key = str(spec or "TkDefaultFont")
            if key not in fonts:
                try:
                    actual = tkfont.Font(root=self.root, font=key).actual()
                    size = int(actual.get("size", 10)) or 10
                    size = size - 1 if size < 0 else size + 1
                    fonts[key] = (actual.get("family", "TkDefaultFont"), size,
                                  actual.get("weight", "normal"))
                except (tk.TclError, ValueError, TypeError):
                    fonts[key] = None
            return fonts[key]

        made = set()

        def walk(parent):
            for child in parent.winfo_children():
                try:
                    kind = child.winfo_class()
                    if getattr(child, "_look_keep", False):
                        continue
                    # Once only: the Zurich row is built later and the
                    # page is walked again for it (2026-12-13).
                    if getattr(child, "_ppms_bigger_done", False):
                        walk(child)
                        continue
                    try:
                        child._ppms_bigger_done = True
                    except (AttributeError, TypeError):
                        pass
                    if kind in ("TLabel", "TButton", "TCheckbutton", "TRadiobutton"):
                        current = str(child.cget("style")) or kind
                        if kind == "TButton" and current in BUTTON_BASE_STYLES:
                            role = button_role(child.cget("text"))
                            if role:
                                current = button_role_style(role, current)
                        own = str(child.cget("font")) if kind == "TLabel" else ""
                        if own:
                            font = bigger(own)
                            if font:
                                child.configure(font=font)
                        else:
                            name = "Conn." + current
                            if name not in made:
                                font = bigger(style.lookup(current, "font"))
                                if font:
                                    style.configure(name, font=font)
                                made.add(name)
                            child.configure(style=name)
                    elif kind in ("TEntry", "TCombobox", "TSpinbox"):
                        font = bigger(str(child.cget("font")))
                        if font:
                            child.configure(font=font)
                except (tk.TclError, AttributeError):
                    pass
                walk(child)

        try:
            walk(master)
        except (tk.TclError, AttributeError, TypeError):
            pass

    def _build_ppms_lockin_choice(self, master, key) -> None:
        ttk.Label(master, text="H", style="PPMSCaption.TLabel").grid(row=0, column=0, padx=(0, 2))
        widget = ttk.Combobox(
            master,
            values=PPMS_HARMONIC_CHOICES,
            textvariable=self._ppms_harmonic_var(key),
            state="readonly",
            width=5,
        )
        widget.bind(
            "<<ComboboxSelected>>",
            lambda event, k=key: self._ppms_apply_selected_harmonic(k),
        )
        widget.grid(row=0, column=1)
        self.ppms_lockin_choice_widgets.append((widget, "readonly"))
        self.ppms_control_widgets.append(widget)
        select = ttk.Checkbutton(
            master,
            text="Measure",
            variable=self.ppms_lockin_selection[key],
            command=self._on_ppms_measure_changed,
        )
        select.grid(row=0, column=2, padx=3)
        self.ppms_control_widgets.append(select)
        self.ppms_lockin_choice_widgets.append((select, "normal"))
        self.shell._create_connection_indicator(master, f"ppms_ref_{key}").grid(
            row=0, column=3, padx=(3, 1)
        )

    def _on_ppms_measure_changed(self) -> None:
        self._refresh_ppms2_plot_layout()
        self._refresh_ppms_instruments_bar()
        if getattr(self, "_ui_built", False):
            self._update_ppms_control_ui()

    def _refresh_ppms_connections_error(self, *_args) -> None:
        labels = {"6221": "Keithley 6221", "2400": "Keithley 2400", **PPMS_SR830_LABELS}
        sources = [("PPMS", self.ppms_connection_var)] + [
            (labels.get(key, key), variable)
            for key, variable in self.ppms_device_connection_vars.items()
        ] + [("Zurich", self.zurich_status)]
        for name, variable in sources:
            text = str(variable.get())
            if text.lower().startswith(("failed", "connection failed", "error")):
                self.ppms_connections_error_var.set(f"{name}: {text}")
                return
        self.ppms_connections_error_var.set("")

    def show_ppms_connections(self, show: bool) -> None:
        """Show the Connections page, or go back to Measure."""
        tab = getattr(self, "ppms_connections_window", None)
        notebook = getattr(self.shell, "notebook", None)
        if tab is None:
            return
        if isinstance(tab, tk.Misc) and isinstance(notebook, ttk.Notebook):
            try:
                target = tab if show else self.ppms_tab
                if str(notebook.select()) != str(target):
                    notebook.select(target)
            except tk.TclError:
                pass
        self._ppms_connections_shown(bool(show))

    def _ppms_connections_shown(self, shown: bool) -> None:
        self.ppms_connections_open = shown
        button = getattr(self, "ppms_connections_button", None)
        if button is None:
            return
        button.configure(
            text="Connections ▴" if shown else "Connections ▸",
            style=self._ppms_style("Accent.Compact.TButton", "Compact.TButton")
            if shown
            else "Compact.TButton",
        )

    def _ppms_tab_changed(self, _event=None) -> None:
        notebook = getattr(self.shell, "notebook", None)
        tab = getattr(self, "ppms_connections_window", None)
        try:
            self._ppms_connections_shown(str(notebook.select()) == str(tab))
        except (tk.TclError, AttributeError):
            pass

    def _ppms_page_changed(self, _event=None) -> None:
        """A size changed: fit the left column once, after Tk has finished
        the change (doing it inside the event would start more of them)."""
        if getattr(self, "_ppms_relayout_due", False):
            return
        try:
            self._ppms_relayout_due = True
            self.root.after_idle(self._ppms_relayout)
        except Exception:
            self._ppms_relayout_due = False

    def _ppms_relayout(self) -> None:
        self._ppms_relayout_due = False
        # Let Tk finish sizing first (a new scan mode adds a row), so the
        # fit sees the column's new height (2026-12-13).
        left = getattr(self, "ppms_left_column", None)
        try:
            if isinstance(left, tk.Misc):
                left.update_idletasks()
        except tk.TclError:
            pass
        self._fit_ppms_left_column()

    def _fix_ppms_left_width(self, holder, left) -> None:
        """Fix the left column at the width its cards ask for when they are
        first built, before any value is filled in.  From then on a long
        preset name, folder, file name or message cannot change the
        layout: the column keeps its width and what is too long is cut.
        The height still follows the window (the holder fills its row)."""
        if not isinstance(holder, tk.Widget):
            return  # a page built from stand-ins (tests)
        try:
            left.update_idletasks()
            width = int(left.winfo_reqwidth())
        except tk.TclError:
            return
        if width <= 1:
            return
        holder.configure(width=width, height=1)
        holder.grid_propagate(False)
        self.ppms_left_width_px = width

    def _fit_ppms_left_column(self, _event=None) -> None:
        """A window too short for the left column (a laptop at 125 %
        scaling) first leaves out the grey line under the file name, then
        the small captions over the Manual fields (each field still shows
        its caption when the pointer rests on it); both come back when
        there is room."""
        line = getattr(self, "ppms_save_preview_label", None)
        left = getattr(self, "ppms_left_column", None)
        captions = list(getattr(self, "ppms_manual_captions", []) or [])
        if line is None or left is None:
            return
        try:
            room = int(left.winfo_height())
            need = int(left.winfo_reqheight())
            if room <= 1:
                return
            line_shown = bool(line.winfo_manager())
            captions_shown = bool(captions) and bool(captions[0].winfo_manager())
            line_h = int(line.winfo_reqheight()) + self._ppms_px(3)
            # One caption line per Manual row (two fields share a line).
            captions_h = sum(
                int(caption.winfo_reqheight()) for caption in captions[::2]
            )
            # What the column would need with everything shown; the choice
            # depends only on that and on the room, so showing or hiding
            # never starts another round for the same window.
            full = need + (0 if line_shown else line_h)
            full += 0 if (captions_shown or not captions) else captions_h
            key = (room, full)
            if key == getattr(self, "_ppms_fit_key", None):
                return
            self._ppms_fit_key = key
            show_line = full <= room
            show_captions = full - line_h <= room
            if show_line != line_shown:
                line.grid() if show_line else line.grid_remove()
            if captions and show_captions != captions_shown:
                for caption in captions:
                    caption.grid() if show_captions else caption.grid_remove()
        except Exception:
            return

    def _ppms_page_resized(self, _event=None) -> None:
        self._ppms_page_changed()

    def toggle_ppms_connections(self) -> None:
        self.show_ppms_connections(not self.ppms_connections_open)

    def connect_all_ppms_instruments(self) -> None:
        """Connect every instrument that is not connected yet."""
        if self.state.scan_running:
            return
        if (
            not self.state.ppms_environment_controller.connected
            and not self.state.environment_busy
        ):
            self.connect_ppms_environment()
        for key in ("6221", "2400", *self._ppms_sr830_keys()):
            controller = self.state.ppms_instrument_controllers.get(key)
            if controller is not None and not controller.connected:
                self.connect_ppms_device(key)
        if not self.state.zurich_controller.mfli_connected and not self.state.zurich_busy:
            self.connect_ppms2_zurich()

    # --- the helium history (a click on the Helium reading) ---

    def _build_ppms_helium_panel(self, outer) -> None:
        panel = ttk.LabelFrame(outer, text="Helium level", padding=self._ppms_titled_padding())
        self.ppms_helium_panel = panel
        self.ppms_helium_panel_open = False
        panel.columnconfigure(0, weight=1)
        ttk.Label(panel, textvariable=self.ppms_helium_change_var).grid(
            row=0, column=0, sticky="w"
        )
        self.ppms_helium_canvas = tk.Canvas(
            panel, height=140, width=360, background="white", highlightthickness=0
        )
        self.ppms_helium_canvas.grid(row=1, column=0, sticky="nsew", pady=(4, 0))
        self.ppms_helium_canvas.bind(
            "<Configure>", lambda event: self._draw_ppms_helium_history()
        )
        ttk.Button(
            panel, text="Close", style="Compact.TButton",
            command=self._toggle_ppms_helium_panel,
        ).grid(row=2, column=0, sticky="e", pady=(4, 0))

    def _toggle_ppms_helium_panel(self) -> None:
        panel = self.ppms_helium_panel
        self.ppms_helium_panel_open = not self.ppms_helium_panel_open
        if self.ppms_helium_panel_open:
            cell = self.ppms_metric_cells["helium"][0]
            panel.place(in_=cell, relx=0, rely=1.0, y=self._ppms_px(8), anchor="nw")
            panel.lift()
            self._draw_ppms_helium_history()
        else:
            panel.place_forget()

    # --- the plots ---

    def _build_ppms_transport_plots(self, transport_plot) -> None:
        self.ppms_transport_canvases = {}
        self.ppms_transport_plot_frames = {}
        for row, key in enumerate(PPMS_SR830_KEYS):
            transport_plot.rowconfigure(row, weight=1, uniform="ppms_plot_rows")
            for col, channel in enumerate(("x", "y", "theta")):
                transport_plot.columnconfigure(col, weight=1, uniform="ppms_plots")
                label = "θ" if channel == "theta" else channel.upper()
                harmonic = self._ppms_harmonic_var(key).get()
                order_label = {
                    1: "1st harmonic",
                    2: "2nd harmonic",
                    3: "3rd harmonic",
                }.get(int(harmonic), f"harmonic {harmonic}")
                frame = ttk.LabelFrame(
                    transport_plot,
                    text=f"{order_label} {label} · {PPMS_SR830_LABELS[key]}",
                    padding=self._ppms_titled_padding(),
                )
                frame.grid(row=row, column=col, sticky="nsew", padx=self._ppms_px(5), pady=self._ppms_px(5))
                self.ppms_transport_plot_frames[(key, channel)] = frame
                frame.rowconfigure(0, weight=1)
                frame.columnconfigure(0, weight=1)
                canvas = tk.Canvas(
                    frame,
                    height=PPMS_PLOT_ROW_MIN_HEIGHT_PX,
                    width=300,
                    background="white",
                    highlightthickness=0,
                )
                canvas.ppms_compact_plot = True
                canvas.grid(row=0, column=0, sticky="nsew")
                canvas.bind("<Configure>", lambda event: self._request_plot_redraw())
                self.ppms_transport_canvases[(key, channel)] = canvas
        self.ppms_transport_canvas = self.ppms_transport_canvases[("830_a", "x")]

    def _build_zurich_ui(self) -> None:
        panel = getattr(self, "ppms_connections_frame", None) or self.ppms_instruments_frame
        row = getattr(self, "ppms_zurich_row", 0)
        self.zurich_entries = []
        in_card = getattr(self, "ppms_connections_frame", None) is not None
        if in_card:
            _lamp, _name, _status, cell = self._ppms_connection_row(
                panel,
                row,
                "zurich_connection",
                "Zurich MFLI",
                self._ppms_lockin_status(
                    self._ppms_compact_status(self.zurich_status), self.zurich_range_var
                ),
            )
        else:
            self.shell._create_connection_indicator(panel, "zurich_connection").grid(
                row=row, column=0, sticky="w"
            )
            ttk.Label(panel, text="Zurich MFLI", style="PPMSRowName.TLabel").grid(
                row=row, column=0, sticky="w", padx=(self._ppms_px(20), 6)
            )
            cell = ttk.Frame(panel)
            cell.grid(row=row, column=1, sticky="w", padx=2, pady=2)
            status_label = ttk.Label(panel, width=18)
            status_label.grid(row=row, column=2, sticky="ew", padx=2)
            show_trimmed(status_label, self.zurich_status)
        chooser = create_zurich_chooser(cell, self.zurich_resource, match_chars=None)
        chooser.grid(row=0, column=0, sticky="w")
        self.zurich_entries.append(chooser)
        self.zurich_connect_button = ttk.Button(
            panel,
            text="Connect",
            style="Compact.TButton",
            command=self.connect_ppms2_zurich,
        )
        self.zurich_disconnect_button = ttk.Button(
            panel,
            text="Disconnect",
            style="Compact.TButton",
            command=self.disconnect_ppms2_zurich,
            state="disabled",
        )
        if in_card:
            self._ppms_toggle_pair(
                panel, row, self.zurich_connect_button, self.zurich_disconnect_button
            )
        else:
            self.zurich_connect_button.grid(row=row, column=3, padx=2)
            self.zurich_disconnect_button.grid(row=row, column=4, padx=2)
        extras = ttk.Frame(cell)
        extras.grid(row=0, column=1, sticky="w", padx=(self._ppms_px(6), 0))
        self.ppms_settings_panel = extras
        ttk.Label(extras, text="H", style="PPMSCaption.TLabel").grid(row=0, column=0, padx=(0, 2))
        self.zurich_harmonic_combo = ttk.Combobox(
            extras,
            textvariable=self.zurich_harmonic,
            values=(1, 2, 3, "1+2", "1+2+3"),
            state="readonly",
            # Wide enough for "1+2+3" (2026-12-13: it showed as "1+2+").
            width=6,
        )
        self.zurich_harmonic_combo.grid(row=0, column=1)
        self.zurich_harmonic_combo.bind(
            "<<ComboboxSelected>>",
            lambda event: self._apply_ppms2_zurich_harmonic(),
        )
        self.zurich_select = ttk.Checkbutton(
            extras,
            text="Measure",
            variable=self.ppms_lockin_selection["zurich"],
            command=self._on_ppms_measure_changed,
        )
        self.zurich_select.grid(row=0, column=2, padx=3)
        self.shell._create_connection_indicator(extras, "zurich_reference").grid(
            row=0, column=3, padx=(3, 1)
        )
        if not in_card:
            ttk.Label(extras, textvariable=self.zurich_range_var).grid(
                row=0, column=4, sticky="w", padx=(3, 0)
            )
        footer = getattr(self, "ppms_zurich_footer", None) or panel
        self.ppms_zurich_reference_label = ttk.Label(footer, text="Zurich ref")
        self.ppms_zurich_reference_label.grid(row=0, column=0, padx=(0, 3))
        self.zurich_reference_combo = ttk.Combobox(
            footer,
            textvariable=self.zurich_reference,
            values=tuple(NONLOCAL_MFLI_REFERENCE_INPUTS),
            state="readonly",
            width=12,
        )
        self.zurich_reference_combo.grid(row=0, column=1)
        ttk.Label(footer, text="TC (s)").grid(row=0, column=2, padx=(8, 3))
        tc_entry = ttk.Entry(footer, textvariable=self.zurich_timeconstant, width=6)
        tc_entry.grid(row=0, column=3)
        self.zurich_entries.append(tc_entry)

        self.zurich_canvases = {}
        self.zurich_plot_frames = {}
        for index, channel in enumerate(
            ("x", "y", "theta", "x_2", "y_2", "theta_2", "x_3", "y_3", "theta_3")
        ):
            column = index % 3
            label = "θ" if channel == "theta" else channel.upper()
            frame = ttk.LabelFrame(
                self.ppms_plot_frame, text=f"Zurich {label} (Demod 1)", padding=self._ppms_titled_padding()
            )
            frame.grid(row=3 + index // 3, column=column, sticky="nsew", padx=self._ppms_px(5), pady=self._ppms_px(5))
            frame.rowconfigure(0, weight=1)
            frame.columnconfigure(0, weight=1)
            canvas = tk.Canvas(
                frame,
                height=PPMS_PLOT_ROW_MIN_HEIGHT_PX,
                width=300,
                background="white",
                highlightthickness=0,
            )
            canvas.ppms_compact_plot = True
            canvas.grid(row=0, column=0, sticky="nsew")
            canvas.bind("<Configure>", lambda event: self._request_plot_redraw())
            self.zurich_canvases[channel] = canvas
            self.zurich_plot_frames[channel] = frame

        self.ppms_harmonic_canvases = {}
        self.ppms_harmonic_plot_frames = {}
        for order in PPMS_HARMONIC_ORDERS:
            for column, channel in enumerate(("x", "y", "theta")):
                frame = ttk.LabelFrame(
                    self.ppms_plot_frame,
                    text=PPMS_HARMONIC_LABELS[order],
                    padding=self._ppms_titled_padding(),
                )
                frame.rowconfigure(0, weight=1)
                frame.columnconfigure(0, weight=1)
                canvas = tk.Canvas(
                    frame,
                    height=PPMS_PLOT_ROW_MIN_HEIGHT_PX,
                    width=300,
                    background="white",
                    highlightthickness=0,
                )
                canvas.ppms_compact_plot = True
                canvas.grid(row=0, column=0, sticky="nsew")
                canvas.bind("<Configure>", lambda event: self._request_plot_redraw())
                self.ppms_harmonic_canvases[(order, channel)] = canvas
                self.ppms_harmonic_plot_frames[(order, channel)] = frame

    def _ppms_compact_status(self, source: tk.StringVar) -> tk.StringVar:
        display = tk.StringVar(value="Not connected")

        def refresh(*_):
            text = str(source.get()).lower()
            if any(
                word in text
                for word in (
                    "warning",
                    "failed",
                    "error",
                    "overload",
                    "unlocked",
                    "mismatch",
                )
            ):
                value = "Warning"
            elif "pass complete" in text:
                value = "Pass complete"
            elif "not connected" in text:
                value = "Not connected"
            elif "not read" in text:
                value = "Not read"
            elif "lock" in text:
                value = "Locked"
            elif any(word in text for word in ("connecting", "updating", "waiting")):
                value = "Updating"
            else:
                value = "Connected"
            display.set(value)

        source.trace_add("write", refresh)
        refresh()
        return display

    def _ppms_scan_mode_defaults(self) -> dict:
        defaults = {
            "Temperature": ("300", "280", "5", "K"),
            "Field": (*self.ppms_default_field_range, "Oe"),
            "Field+Temperature": (*self.ppms_default_field_range, "Oe"),
            "Angle": ("0", "360", "5", "°"),
            "Current": ("0.01", "1", "0.01", "mA RMS"),
            "Angle+Temperature": ("0", "360", "5", "°"),
            "Current+Temperature": ("0.01", "1", "0.01", "mA RMS"),
            "Frequency": (
                f"{NONLOCAL_FSCAN_START_HZ:g}",
                f"{NONLOCAL_FSCAN_STOP_HZ:g}",
                "",
                "Hz (primes)",
            ),
            "Frequency+Current": ("0.01", "1", "0.01", "mA RMS"),
            "Angle+Field": ("0", "360", "5", "°"),
        }
        return defaults

    def _ppms_sr830_keys(self) -> tuple[str, ...]:
        return tuple(
            key
            for key in PPMS_SR830_KEYS
            if key in self.state.ppms_instrument_controllers
        )

    def _ppms_harmonic_var(self, key: str):
        return getattr(self, PPMS_SR830_HARMONIC_ATTRS[key], None)

    def _ppms_harmonic_orders(self, key: str) -> tuple[int, ...]:
        variable = self._ppms_harmonic_var(key)
        value = str(variable.get()).strip() if variable is not None else "1"
        return parse_harmonic_mode(value, mode_orders=PPMS_HARMONIC_MODE_ORDERS)

    def _ppms_harmonic_value(self, key: str, default: int = 1) -> int:
        try:
            return self._ppms_harmonic_orders(key)[0]
        except (ValueError, AttributeError, tk.TclError):
            return int(default)

    def _ppms_harmonic_passes(self, settings: dict[str, object]):
        schedules = {
            key: self._ppms_harmonic_orders(key) for key in settings["active_lockins"]
        }

        def validate_pass(config):
            validate_ppms_transport_scan_settings(
                config["current_rms_ma"],
                config["frequency_hz"],
                config["compliance_v"],
                config["harmonic_a"],
                config["harmonic_b"],
                config["active_lockins"],
                allow_no_lockins=bool(config.get("allow_no_lockins", False)),
                harmonic_c=config["harmonic_c"],
            )

        return schedule_harmonic_passes(
            settings,
            schedules,
            validator=validate_pass,
            harmonic_setting_keys=PPMS_SR830_HARMONIC_SETTING_KEYS,
        )

    def _ppms_selected_lockins(self) -> tuple[tuple[str, ...], bool]:
        active = tuple(
            k
            for k in self._ppms_sr830_keys()
            if (
                self.ppms_lockin_selection[k].get()
                if k in self.ppms_lockin_selection
                else self.state.ppms_instrument_controllers[k].connected
            )
        )
        zurich = bool(
            self.ppms_lockin_selection.get("zurich")
            and self.ppms_lockin_selection["zurich"].get()
        )
        missing = [
            k
            for k in active
            if not self.state.ppms_instrument_controllers[k].connected
        ]
        if zurich and not self.state.zurich_controller.mfli_connected:
            missing.append("Zurich")
        if missing:
            raise ValueError(
                "Connect the selected lock-ins or untick them: " + ", ".join(missing)
            )
        if not active and not zurich:
            raise ValueError("Select at least one lock-in for measurement")
        return active, zurich

    def _on_ppms_backend_changed(self, _event=None) -> None:
        backend = self.ppms_backend_var.get()
        default_port = (
            PPMS_MULTIPYVU_DEFAULT_PORT
            if backend == PPMS_MULTIPYVU_BACKEND
            else PPMS_QDINSTRUMENT_DEFAULT_PORT
        )
        if (
            not self.state.ppms_environment_controller.connected
            and not self.state.environment_busy
        ):
            self.ppms_port_var.set(default_port)
        if getattr(self, "_ui_built", False):
            self._update_ppms_control_ui()

    def _set_ppms_environment_ui(self, connected: bool) -> None:
        self.shell._set_connection_indicator("ppms_environment", connected)
        busy = self.state.environment_busy or self.state.scan_running
        self.ppms_backend_combo.configure(
            state="disabled" if connected or busy else "readonly"
        )
        entry_state = "disabled" if connected or busy else "normal"
        self.ppms_host_entry.configure(state=entry_state)
        self.ppms_port_entry.configure(state=entry_state)
        self.ppms_connect_button.configure(
            state="disabled" if connected or busy else "normal"
        )
        self.ppms_disconnect_button.configure(
            state="normal" if connected and not busy else "disabled"
        )
        self.ppms_read_button.configure(
            state="normal" if connected and not busy else "disabled"
        )
        self._update_ppms_control_ui()

    def _update_ppms_control_ui(self) -> None:
        connected = self.state.ppms_environment_controller.connected
        confirmed = bool(self.ppms_control_safety_var.get())
        scanning = self.state.scan_running
        busy = self.state.environment_busy
        enabled = connected and confirmed and not scanning and not busy
        # The scan's settings, the folder and the file name can be filled
        # in before anything is connected (user, 2026-12-12); only the
        # buttons that act (Start, Set, On, Move) wait for the PPMS and the
        # safety check.  Everything is locked while a scan runs.
        editable = not scanning
        for widget in self.ppms_control_widgets:
            acts = (
                type(widget).__name__ == "Button"
                and widget is not getattr(self, "ppms_save_folder_button", None)
                and widget not in getattr(self, "ppms_editable_buttons", ())
            )
            on = enabled if acts else editable
            if isinstance(widget, ttk.Combobox) or type(widget).__name__ == "Combobox":
                widget.configure(state="readonly" if on else "disabled")
            else:
                widget.configure(state="normal" if on else "disabled")
        self.ppms_field_scan_stop_button.configure(
            state="normal" if scanning else "disabled"
        )
        save_button = getattr(self, "ppms_field_scan_save_button", None)
        if save_button is not None:
            save_button.configure(
                state="normal"
                if self.state.scan_rows and not scanning
                else "disabled"
            )
        checkbox = hasattr(self, "ppms_after_scan_var")
        if hasattr(self, "ppms_zero_persist_button"):
            # The after-scan checkbox can be set before a scan and changed
            # while it runs (user, 2026-12-12 layout).
            self.ppms_zero_persist_button.configure(
                state="normal" if scanning or checkbox else "disabled"
            )
        if checkbox:
            self._apply_ppms_scan_button_layout(enabled, scanning, connected, confirmed)
        if hasattr(self, "ppms_scan_target_widgets"):
            self._update_ppms_scan_target_widgets(enabled)
        elif hasattr(self, "ppms_scan_step_entry"):
            if enabled and self.ppms_simple_mode.get() == "Frequency":
                self.ppms_scan_step_entry.configure(state="disabled")
        if hasattr(self, "ppms_motor_move_button"):
            qd = (
                self.state.ppms_environment_controller.backend
                == PPMS_QDINSTRUMENT_BACKEND
            )
            self.ppms_motor_move_button.configure(
                state="normal"
                if enabled and qd and self.ppms_motor_confirm_var.get()
                else "disabled"
            )
        for widget, idle_state in getattr(self, "ppms_lockin_choice_widgets", ()):
            widget.configure(
                state="disabled" if scanning or busy else idle_state
            )
        self._update_ppms_sr830_tc_state()
        for key, controller in self.state.ppms_instrument_controllers.items():
            if key in getattr(self, "ppms_device_connect_buttons", {}):
                self._set_ppms_device_ui(key, controller.connected)
        if hasattr(self, "zurich_connect_button"):
            self._set_zurich_busy(self.state.zurich_busy)
        self._sync_ppms_connection_toggles()

    def _apply_ppms_scan_button_layout(
        self, enabled: bool, scanning: bool, connected: bool, confirmed: bool
    ) -> None:
        """One red button: Start when idle, Stop while scanning.  Start
        stays greyed while an instrument the chosen scan needs is not
        connected; the Instruments bar then says which."""
        missing = self._ppms_scan_missing()
        start = self.ppms_field_scan_start_button
        stop = self.ppms_field_scan_stop_button
        if scanning:
            start.grid_remove()
            stop.grid()
        else:
            stop.grid_remove()
            start.grid()
            if missing:
                start.configure(state="disabled")
        if scanning:
            note = "Locked while scan runs"
        elif self.state.environment_busy:
            note = "Waiting for the PPMS"
        elif not connected:
            note = "Connect the PPMS first"
        elif not confirmed:
            note = "Tick Safe to control on the Connections tab"
        elif missing:
            note = "Needed for this scan: " + ", ".join(missing) + " not connected"
        else:
            note = ""
        self.ppms_manual_note_var.set(note)
        check = getattr(self, "ppms_safety_check", None)
        wait = getattr(self, "ppms_safety_wait_label", None)
        if check is not None and wait is not None:
            if connected:
                wait.grid_remove()
                check.grid()
            else:
                check.grid_remove()
                wait.grid()
        self._refresh_ppms_instruments_bar()

    def _update_ppms_scan_target_widgets(self, enabled: bool) -> None:
        mode = self.ppms_simple_mode.get()
        scanned = {
            "Field+Temperature": {"Field", "Temperature"},
            "Angle+Temperature": {"Angle", "Temperature"},
            "Current+Temperature": {"Current", "Temperature"},
            "Angle+Field": {"Angle", "Field"},
            "Frequency+Current": {"Frequency", "Current"},
        }.get(mode, {mode})
        scanning = bool(getattr(getattr(self, "state", None), "scan_running", False))
        for parameter, widgets in self.ppms_scan_target_widgets.items():
            for widget in widgets:
                # A target box can be typed in before connecting; its
                # Set / On / Move button waits for the PPMS.  The scanned
                # parameter's row is locked: the scan sets it.
                ready = enabled if type(widget).__name__ == "Button" else not scanning
                widget.configure(
                    state="disabled" if not ready or parameter in scanned else "normal"
                )
        if not scanning and mode == "Frequency" and hasattr(self, "ppms_scan_step_entry"):
            self.ppms_scan_step_entry.configure(state="disabled")

    def _require_ppms_control_ready(self) -> None:
        if not self.state.ppms_environment_controller.connected:
            raise RuntimeError("Please connect the PPMS first")
        if not self.ppms_control_safety_var.get():
            raise RuntimeError("Please tick the PPMS safety confirmation first")
        if self.state.scan_running:
            raise RuntimeError("The PPMS is scanning field; stop the scan first")
        if self.motor_service.pending:
            raise RuntimeError(
                "Motor status after the last command is unconfirmed; check in MultiVu that it stopped, then click Read angle"
            )

    def _ppms_temperature_approach_code(self, label: str) -> int:
        return ppms_temperature_approach_code(label)

    def _ppms_field_approach_code(self, label: str) -> int:
        return ppms_field_approach_code(label)

    def _ppms_field_mode_code(self, label: str) -> int:
        return ppms_field_mode_code(label)

    def _ppms_adjust_low_temperature_rate(self, *_args) -> None:
        try:
            target = float(self.ppms_temperature_target_var.get())
            if math.isfinite(target) and target > 0:
                rate = (
                    f"{PPMS_TEMPERATURE_LOW_MAX_RATE_K_MIN:g}"
                    if target < 10
                    else f"{PPMS_TEMPERATURE_DEFAULT_RATE_K_MIN:g}"
                )
                if self.ppms_temperature_rate_var.get() != rate:
                    self.ppms_temperature_rate_var.set(rate)
        except (ValueError, TypeError, tk.TclError):
            pass

    def _run_ppms_command(
        self,
        label: str,
        operation,
        *,
        success_text: str = "Command completed; live readback in progress",
    ) -> None:
        if self.state.environment_busy:
            return
        try:
            self._require_ppms_control_ready()
        except BaseException as error:
            messagebox.showwarning("PPMS control", str(error), parent=self.root)
            return
        self.state.environment_busy = True
        self.ppms_connection_var.set(label)
        self._set_ppms_environment_ui(True)
        try:
            future = self.state.ppms_executor.submit(operation)
        except Exception as error:
            self.state.environment_busy = False
            self.ppms_connection_var.set(
                f"Command not started: {short_status_error(error, 120)}"
            )
            self._set_ppms_environment_ui(True)
            if not self.shell.closing:
                messagebox.showerror(
                    "PPMS control failed", str(error), parent=self.root
                )
            return

        def finished() -> None:
            self.state.environment_busy = False
            try:
                result = future.result()
                if result is not None:
                    self._apply_ppms_environment_readback(result)
                if result is not None or not self.state.scan_stop_event.is_set():
                    self.ppms_connection_var.set(
                        result.get("command_verification", success_text)
                        if result is not None
                        else success_text
                    )
            except PPMSScanCancelled:
                pass
            except BaseException as error:
                self.ppms_connection_var.set(
                    f"Command failed: {short_status_error(error, 120)}"
                )
                if not self.shell.closing:
                    messagebox.showerror(
                        "PPMS control failed", str(error), parent=self.root
                    )
            finally:
                self._set_ppms_environment_ui(True)

        future.add_done_callback(lambda _future: self.shell.post_ui(finished))

    def set_ppms_temperature(self) -> None:
        try:
            if (
                float(self.ppms_temperature_target_var.get()) < 10
                and float(self.ppms_temperature_rate_var.get())
                > PPMS_TEMPERATURE_LOW_MAX_RATE_K_MIN
            ):
                self.ppms_temperature_rate_var.set(
                    f"{PPMS_TEMPERATURE_LOW_MAX_RATE_K_MIN:g}"
                )
        except (ValueError, TypeError, tk.TclError):
            pass
        try:
            target = float(self.ppms_temperature_target_var.get())
            rate = float(self.ppms_temperature_rate_var.get())
            current = None
            if self.state.last_readback is not None:
                current = float(self.state.last_readback["temperature_k"])
                if (
                    current <= PPMS_TEMPERATURE_LOW_BOUNDARY_K
                    and rate > PPMS_TEMPERATURE_LOW_MAX_RATE_K_MIN
                ):
                    rate = PPMS_TEMPERATURE_LOW_MAX_RATE_K_MIN
                    self.ppms_temperature_rate_var.set(
                        f"{PPMS_TEMPERATURE_LOW_MAX_RATE_K_MIN:g}"
                    )
            validate_ppms_temperature_command(target, rate, current)
            approach = self._ppms_temperature_approach_code(
                self.ppms_temperature_approach_var.get()
            )
        except (ValueError, TypeError, tk.TclError) as error:
            messagebox.showerror(
                "PPMS temperature parameters", str(error), parent=self.root
            )
            return
        self._run_ppms_command(
            f"Setting temperature {target:g} K…",
            lambda: self.state.ppms_environment_controller.set_temperature(
                target, rate, approach
            ),
        )

    def _parse_ppms_field_parameters(
        self, target: float | None = None
    ) -> tuple[float, float, int, int]:
        if target is None:
            target = float(self.ppms_field_target_var.get())
        rate = float(self.ppms_field_rate_var.get())
        target, rate = validate_ppms_field_command(target, rate)
        approach = self._ppms_field_approach_code(self.ppms_field_approach_var.get())
        mode = self._ppms_field_mode_code(self.ppms_field_mode_var.get())
        return target, rate, approach, mode

    def set_ppms_field(self) -> None:
        try:
            target, rate, approach, mode = self._parse_ppms_field_parameters()
        except (ValueError, TypeError, tk.TclError) as error:
            messagebox.showerror(
                "PPMS field parameters", str(error), parent=self.root
            )
            return
        self._send_ppms_field_setpoint(
            f"Setting field {target:+g} Oe…", target, rate, approach, mode
        )

    def _send_ppms_field_setpoint(
        self, label: str, target: float, rate: float, approach: int, mode: int
    ) -> None:
        remote = self.state.ppms_environment_controller
        follow = (
            mode == 0 and getattr(remote, "backend", "") == PPMS_QDINSTRUMENT_BACKEND
        )

        def operation():
            self.state.persistent_watch = None
            result = remote.set_field(target, rate, approach, mode)
            if not follow:
                return result
            sent = time.monotonic()
            try:
                distance = abs(target - float(result["field_oe"]))
            except (KeyError, TypeError, ValueError):
                distance = abs(target)
            return dict(
                result,
                persistent_watch={
                    "target": target,
                    "sent": sent,
                    "left_persistent": False,
                    "deadline": sent + distance / rate + PPMS_PERSISTENT_MARGIN_S,
                },
            )

        if follow:
            success_text = f"Going to {target:+g} Oe, then Persistent…"
        elif mode == 0:
            success_text = (
                f"Sent {target:+g} Oe, ending Persistent; see the field status"
            )
        else:
            success_text = "Command completed; live readback in progress"
        self._run_ppms_command(label, operation, success_text=success_text)

    def _end_ppms_persistent_follow_up(self, owner: str) -> None:
        if self.state.persistent_watch:
            self.state.persistent_watch = None
            self.ppms_connection_var.set(
                f"{owner} now sets the field; Persistent no longer followed"
            )

    def _follow_ppms_persistent_setpoint(self, result: dict[str, object]) -> None:
        watch = self.state.persistent_watch
        if not watch:
            return
        read_at = result.get("read_at")
        if not isinstance(read_at, (int, float)) or read_at <= watch["sent"]:
            return
        try:
            measured = float(result["field_oe"])
        except (KeyError, TypeError, ValueError):
            return
        target = watch["target"]
        status = str(result.get("field_status", ""))
        tolerance = max(
            PPMS_FIELD_TOLERANCE_OE, abs(target) * PPMS_FIELD_RELATIVE_TOLERANCE
        )
        at_target = abs(measured - target) <= tolerance
        if status.strip().lower().replace(" ", "") not in (
            "persistent",
            "stablepersistent",
        ):
            watch["left_persistent"] = True
        elif at_target and (
            watch["left_persistent"]
            or read_at - watch["sent"] >= PPMS_PERSISTENT_CONFIRM_S
        ):
            self.state.persistent_watch = None
            self.ppms_connection_var.set(
                f"Field {target:+g} Oe reached; Persistent confirmed"
            )
            return
        elif watch["left_persistent"] and not at_target:
            self.state.persistent_watch = None
            self.ppms_connection_var.set(
                f"Persistent at {measured:+.7g} Oe, not {target:+g} Oe; check MultiVu, not resent"
            )
            return
        if read_at >= watch["deadline"]:
            self.state.persistent_watch = None
            self.ppms_connection_var.set(
                f"{status} at {measured:+.7g} Oe, not Persistent at {target:+g} Oe in time; check MultiVu, not resent"
                if watch["left_persistent"]
                else f"Still Persistent at {measured:+.7g} Oe, {target:+g} Oe not reached; check MultiVu, not resent"
            )

    def switch_ppms_persistent(self) -> None:
        if self.state.scan_running:
            messagebox.showwarning(
                "PPMS Persistent",
                "Stop the scan before switching the field mode.",
                parent=self.root,
            )
            return
        try:
            rate = float(self.ppms_field_rate_var.get())
            validate_ppms_field_command(0.0, rate)
        except (ValueError, TypeError, tk.TclError) as error:
            messagebox.showerror("PPMS Persistent", str(error), parent=self.root)
            return

        def operation():
            remote = self.state.ppms_environment_controller
            data = remote.read_environment()
            status = str(data.get("field_status", "")).strip()
            if is_ppms_field_persistent(status):
                return dict(
                    data,
                    command_verification="Field confirmed Persistent; no set command sent",
                )
            if not is_ppms_field_driven_stable(status):
                raise RuntimeError(
                    f"Field not yet stable, not switching to Persistent: {data.get('field_status')}"
                )
            target, _ = validate_ppms_field_command(float(data["field_oe"]), rate)
            result = remote.set_field(
                target,
                rate,
                PPMS_FIELD_PERSIST_ZERO_APPROACH,
                PPMS_FIELD_END_MODE_PERSISTENT,
            )
            return dict(
                result,
                command_verification=(
                    "Field confirmed Persistent"
                    if is_ppms_field_persistent(result.get("field_status", ""))
                    else "Persistent requested; the switch may take time, watch the live field status"
                ),
            )

        self._run_ppms_command(
            "Switching to Persistent at the current measured field…", operation
        )

    def zero_ppms_field(self) -> None:
        try:
            _target, rate, approach, mode = self._parse_ppms_field_parameters(0.0)
        except (ValueError, TypeError, tk.TclError) as error:
            messagebox.showerror(
                "PPMS field parameters", str(error), parent=self.root
            )
            return
        self.ppms_field_target_var.set("0")
        self._send_ppms_field_setpoint("Zeroing field…", 0.0, rate, approach, mode)

    def _ppms_publish_motor_readback(self, data: dict[str, object]) -> None:
        text = f"{data['angle_deg']:.4f}° / {data['status']}"

        def update():
            if not self.shell.closing:
                self.ppms_angle_live_var.set(text)

        self.shell.post_ui(update)

    def _confirm_large_motor_move(self, current_deg: float, target_deg: float) -> bool:
        answered = threading.Event()
        accepted: list[bool] = []

        def ask():
            try:
                accepted.append(
                    not self.shell.closing
                    and messagebox.askyesno(
                        "PPMS large rotation warning",
                        f"Current {current_deg:.4f}° → target {target_deg:g}°, rotation exceeds 30°.\n"
                        "Confirm the mechanical travel and wiring clearance are safe; there is no software motor emergency stop. Continue?",
                        parent=self.root,
                        default="no",
                    )
                )
            finally:
                answered.set()

        self.shell.post_ui(ask)
        while not answered.wait(0.1):
            if self.shell.closing:
                return False
        return bool(accepted and accepted[0])

    def _preview_config(self):
        from transport.ppms.preview import PreviewConfig

        cfg = getattr(self.shell, "preview_config", None)
        if isinstance(cfg, PreviewConfig) or getattr(cfg, "_is_preview_config", False) is True:
            return cfg
        return None

    def _ppms_motor_action(self, action: str) -> None:
        if (
            self.state.environment_busy
            or self.state.scan_running
            or self.shell.closing
        ):
            return
        if self._preview_config() is not None:
            self.log(f"[PREVIEW] Motor action '{action}' is disabled in preview mode")
            messagebox.showinfo(
                "Preview mode",
                f"Motor action '{action}' is disabled in isolated preview mode.",
                parent=self.root,
            )
            return
        try:
            probe = self.motor_service.create_probe()
            if action == "move":
                self._require_ppms_control_ready()
                if not self.ppms_motor_confirm_var.get():
                    raise RuntimeError(
                        "Please tick the motor-specific confirmation first and verify the decel code and mechanical safety"
                    )
                target = float(self.ppms_motor_target_var.get())
                speed = float(self.ppms_motor_speed_var.get())
                self.motor_service.pending = True
                self.motor_service.expected_angle_deg = target
                operation = lambda: self.motor_service.confirmed_manual_move(
                    probe,
                    target,
                    speed,
                    on_read=self._ppms_publish_motor_readback,
                    confirm_large_move=self._confirm_large_motor_move,
                    is_closed=lambda: self.shell.closing or self.state.closed,
                )
            elif action == "read":
                operation = probe.read
            elif action == "info":
                operation = probe.describe
            else:
                raise ValueError("Unknown motor debug action")
        except Exception as error:
            messagebox.showwarning("PPMS motor", str(error), parent=self.root)
            return

        self.state.environment_busy = True
        if action == "move":
            self.ppms_motor_status_var.set(
                "Verifying rotation and arrival; do not repeat the command"
            )
        self._set_ppms_environment_ui(True)
        future = self.state.ppms_executor.submit(operation)

        def finished() -> None:
            self.state.environment_busy = False
            try:
                result = future.result()
                if self.shell.closing:
                    return
                if action == "info":
                    self.shell.append_log("PPMS motor interface:\n" + result)
                    window = tk.Toplevel(self.root)
                    window.title("PPMS motor interface info (copyable)")
                    box = tk.Text(window, width=100, height=22, wrap="word")
                    box.pack(fill="both", expand=True)
                    box.insert("1.0", result)
                elif action == "read":
                    self.ppms_motor_status_var.set(
                        f"Angle {result['angle_deg']:.4f}°; DLL status: {result['status']}"
                    )
                    expected = (
                        self.motor_service.expected_angle_deg
                        if self.motor_service.expected_angle_deg is not None
                        else result["angle_deg"]
                    )
                    if result["status"] in ("AtTarget", "AtIndexSwitch") and (
                        not self.motor_service.pending
                        or abs(result["angle_deg"] - expected) <= 0.06
                    ):
                        self.motor_service.pending = False
                    if not self.ppms_motor_target_var.get():
                        self.ppms_motor_target_var.set(f"{result['angle_deg']:.4f}")
                else:
                    self.motor_service.pending = False
                    note = (
                        "; command reply uncertain, confirmed by angle and status readback"
                        if result["ambiguous"]
                        else ""
                    )
                    self.ppms_motor_status_var.set(
                        f"Angle confirmed: {result['angle_deg']:.4f}°; {result['status']} (two readbacks){note}"
                    )
                    self.ppms_angle_live_var.set(
                        f"{result['angle_deg']:.4f}° / {result['status']}"
                    )
            except PPMSScanCancelled as error:
                self.motor_service.pending = False
                self.ppms_motor_status_var.set(str(error))
            except Exception as error:
                if action == "move" and not getattr(
                    probe, "movement_attempted", False
                ):
                    self.motor_service.pending = False
                self.ppms_motor_status_var.set(
                    f"Debug failed: {short_status_error(error, 180)}"
                )
                if not self.shell.closing:
                    messagebox.showerror(
                        "PPMS motor debug", str(error), parent=self.root
                    )
            finally:
                if not self.shell.closing:
                    self._set_ppms_environment_ui(
                        self.state.ppms_environment_controller.connected
                    )

        future.add_done_callback(lambda _future: self.shell.post_ui(finished))

    def log(self, message: str) -> None:
        self.shell.thread_log(message)

    # --- Live Environment & Helium ---

    def _apply_ppms_environment_readback(self, result: dict[str, object]) -> None:
        result = dict(result)
        watch = result.pop("persistent_watch", None)
        if watch is not None:
            self.state.persistent_watch = dict(watch)
        self.state.last_readback = dict(result)
        if result.get("command_verification"):
            self.ppms_connection_var.set(result["command_verification"])
        self.ppms_temperature_var.set(f"{float(result['temperature_k']):.6g} K")
        self.ppms_temperature_status_var.set(f"Status: {result['temperature_status']}")
        self.ppms_field_var.set(f"{float(result['field_oe']):+.7g} Oe")
        self.ppms_field_status_var.set(f"Status: {result['field_status']}")
        self._follow_ppms_persistent_setpoint(result)
        self.ppms_angle_live_var.set(result.get("motor_display", "-- °"))
        self.ppms_current_live_var.set(
            result.get("current_display", "Unknown / not read")
        )
        self.ppms_pressure_live_var.set(
            result.get("pressure_display", "Unknown / not read")
        )
        self.ppms_helium_live_var.set(
            result.get("helium_display", "Unknown / not read")
        )
        self._draw_ppms_helium_history()
        self._check_ppms_helium_warning(result)
        for key, values in result.get("lockin_reference", {}).items():
            self.ppms_xy_vars[key].set(
                f"{PPMS_SR830_LABELS.get(key, key)}: {values}"
            )
            self.shell._set_connection_indicator(
                f"ppms_ref_{key}",
                str(values).endswith("LOCK reference locked"),
                fault="OVERLOAD" in str(values),
            )
            if key in self.ppms_sr830_status_vars:
                text = str(values)
                self.ppms_sr830_status_vars[key].set(
                    text if "OVERLOAD" in text else text.split(" / ")[-1]
                )

    def _read_ppms_current_display(self) -> str:
        source = self.state.ppms_instrument_controllers["6221"]
        self.state.k6221_zero_output = False
        try:
            with source.lock:
                if source.instrument is None:
                    return "Not connected"
                state = self.runner.query_numbers("6221", "OUTP?", 1)[0]
                if state == 0:
                    self.state.k6221_zero_output = True
                    self.state.idle_autorange_enabled = False
                    return (
                        "OFF / 0 mA; compliance hit in the last scan"
                        if self.state.last_current_trip
                        else "OFF / 0 mA"
                    )
                if state != 1:
                    raise ValueError(f"OUTP?={state:g}")
                peak = self.runner.query_numbers("6221", "SOUR:WAVE:AMPL?", 1)[0]
                self.state.k6221_zero_output = peak == 0.0
                if self.state.k6221_zero_output:
                    self.state.idle_autorange_enabled = False
                frequency = self.runner.query_numbers("6221", "SOUR:WAVE:FREQ?", 1)[0]
                condition = int(
                    self.runner.query_numbers("6221", "STAT:MEAS:COND?", 1)[0]
                )
                return (
                    "⚠ Compliance hit! Actual current may be below the setpoint; "
                    if condition & 8
                    else ""
                ) + f"ON / sine setpoint {peak * 1000 / math.sqrt(2):.6g} mA RMS / {frequency:g} Hz"
        except Exception as error:
            return f"Unknown / {short_status_error(error, 45)}"

    def _read_ppms_cryogen_display(self) -> dict[str, object]:
        result: dict[str, object] = {
            "pressure_display": "Unknown / not supported by interface",
            "helium_display": "Unknown / not supported by interface",
        }
        if self.state.ppms_environment_controller.backend != PPMS_QDINSTRUMENT_BACKEND:
            return result
        reader = PPMSMotorDebug(self.state.ppms_environment_controller.active)
        try:
            pressure = reader._read_item(19)
            if pressure < 0:
                raise ValueError("Negative pressure")
            result["pressure_display"] = f"{pressure:.5g} Torr"
        except Exception as error:
            result["pressure_display"] = f"Unknown / {short_status_error(error, 35)}"
        try:
            import System

            with reader.controller.lock:
                method = reader._method("SendPPMSCommand", 5)
                args = System.Array[System.Object](5)
                args[0], args[1], args[2] = "LEVEL?", "", ""
                args[3], args[4] = System.Int32(64), System.Double(2.0)
                code = method.Invoke(reader.controller.instrument, args)
                reader._check_return(method, code)
                if str(args[2] or "").strip():
                    raise RuntimeError(str(args[2]))
                values = [
                    float(v.strip()) for v in str(args[1]).strip().split(",")
                ]
                if (
                    len(values) != 2
                    or not all(math.isfinite(v) for v in values)
                    or not 0 <= values[0] <= 100
                    or values[1] not in (0, 1)
                ):
                    raise ValueError("LEVEL? reply format or range invalid")
                result["helium_display"] = f"{values[0]:.2f}%" + (
                    " (stale)" if values[1] == 0 else ""
                )
                result["helium_percent"] = values[0]
                result["helium_fresh"] = values[1] == 1
        except Exception as error:
            result["helium_display"] = f"Unknown / {short_status_error(error, 35)}"
        return result

    def _read_ppms_live(self) -> dict[str, object]:
        started = time.monotonic()
        data = self.state.ppms_environment_controller.read_environment()
        data["read_at"] = started
        data["current_display"] = self._read_ppms_current_display()
        data.update(self._read_ppms_cryogen_display())
        try:
            if (
                self.state.ppms_environment_controller.backend
                == PPMS_QDINSTRUMENT_BACKEND
            ):
                motor = PPMSMotorDebug(
                    self.state.ppms_environment_controller.active
                ).read()
                data["motor_display"] = (
                    f"{motor['angle_deg']:.4f}° / {motor['status']}"
                )
                data["angle_deg"] = motor["angle_deg"]
        except Exception as error:
            data["motor_display"] = f"Read failed: {short_status_error(error, 50)}"
        data["lockin_reference"] = {}
        for key in self._ppms_sr830_keys():
            try:
                if self.state.ppms_instrument_controllers[key].connected:
                    frequency = self.runner.query_numbers(key, "FREQ?", 1)[0]
                    status = self.runner._read_sr830_status(key, sink=self)
                    data["lockin_reference"][key] = f"{frequency:.5g} Hz / " + (
                        "WARNING unlocked"
                        if status & 8 or frequency <= 0
                        else "LOCK reference locked"
                    )
                    if status & 7:
                        data["lockin_reference"][key] = f"OVERLOAD / LIAS={status}"
                    if (
                        (
                            status & 7
                            or (
                                self.state.idle_autorange_enabled
                                and not self.state.k6221_zero_output
                            )
                        )
                        and not self.state.scan_running
                        and not self.shell.closing
                    ):
                        with self.state.ppms_instrument_controllers[key].lock:
                            if time.monotonic() >= self.state.idle_range_ready_at.get(
                                key, 0.0
                            ):
                                magnitude = (
                                    0.0
                                    if status & 7
                                    else self.runner.query_numbers(
                                        key, "OUTP? 3", 1
                                    )[0]
                                )
                                settling = self.runner._autorange_sr830(
                                    key, magnitude, status, sink=self
                                )
                                self.state.idle_range_ready_at[key] = max(
                                    self.state.idle_range_ready_at.get(key, 0.0),
                                    time.monotonic() + settling,
                                )
                                if settling:
                                    data["lockin_reference"][
                                        key
                                    ] += "; autorange, waiting to settle"
                else:
                    data["lockin_reference"][key] = "Not connected"
            except Exception as error:
                data["lockin_reference"][
                    key
                ] = f"Status unknown: {short_status_error(error, 50)}"
        return data

    def _update_ppms_helium_change(self, result: dict[str, object]) -> None:
        value = result.get("helium_percent")
        if (
            not isinstance(value, (int, float))
            or not math.isfinite(value)
            or not 0 <= value <= 100
            or result.get("helium_fresh") is not True
        ):
            self.ppms_helium_change_var.set(
                "Waiting for update (no valid new reading)"
            )
            return
        now = time.monotonic()
        if self.ppms_helium_history and now - self.ppms_helium_history[-1][0] < 10.0:
            return
        self.ppms_helium_history.append((now, float(value)))
        self._append_ppms_helium_csv(now, float(value))
        start, baseline = self.ppms_helium_history[0]
        duration = now - start
        self.ppms_helium_change_var.set(
            f"{float(value) - baseline:+.2f} points ({duration / 60:.1f} min recorded)"
        )

    def _append_ppms_helium_csv(self, recorded_at: float, value: float) -> None:
        try:
            path = self.ppms_helium_csv_path
            if path is None:
                preview_config = self._preview_config()
                if preview_config is not None:
                    directory = preview_config.scratch_dir
                else:
                    frozen = getattr(sys, "frozen", False) or "__compiled__" in globals()
                    directory = Path(
                        sys.argv[0] if frozen else _PROGRAM_FILE
                    ).resolve().parent
                path = directory / PPMS_HELIUM_HISTORY_FILENAME
                if not path.exists() or path.stat().st_size == 0:
                    with path.open("w", newline="", encoding="utf-8-sig") as handle:
                        csv.writer(handle).writerow(
                            (
                                "timestamp_local",
                                "elapsed_s",
                                "panel",
                                "helium_percent",
                                "fresh",
                            )
                        )
                self.ppms_helium_csv_path = path
                self.ppms_helium_csv_started = recorded_at
                self.shell.thread_log(f"PPMS He history appended to: {path}")
            elapsed = recorded_at - self.ppms_helium_csv_started
            with path.open("a", newline="", encoding="utf-8-sig") as handle:
                csv.writer(handle).writerow(
                    (
                        time.strftime("%Y-%m-%d %H:%M:%S"),
                        f"{elapsed:.3f}",
                        "PPMS",
                        f"{value:.6g}",
                        1,
                    )
                )
                handle.flush()
                os.fsync(handle.fileno())
            self.ppms_helium_csv_error = False
        except OSError as error:
            if not self.ppms_helium_csv_error:
                self.ppms_helium_csv_error = True
                self.shell.thread_log(f"He history CSV save failed: {error}")
                messagebox.showwarning(
                    "He history save failed",
                    f"Cannot write to the program folder: {error}\nMeasurement continues; the in-memory He history is kept.",
                    parent=self.root,
                )

    def _draw_ppms_helium_history(self) -> None:
        from transport.ppms.ui.theme import nice_linear_ticks

        canvas = getattr(self, "ppms_helium_canvas", None)
        if canvas is None:
            return
        canvas.delete("all")
        width, height = canvas.winfo_width(), canvas.winfo_height()
        if width < 100 or height < 40:
            return
        now = time.monotonic()
        rows = list(self.ppms_helium_history)
        start = rows[0][0] if rows else now
        elapsed_minutes = max(1.0, (rows[-1][0] - start) / 60) if rows else 1.0
        _, x_max, x_ticks, _ = nice_linear_ticks(
            0.0, elapsed_minutes, target_intervals=4
        )
        left, right, top, bottom = 48, width - 12, 5, height - 27
        low, high, ticks, _ = (
            nice_linear_ticks(
                min(v for _t, v in rows),
                max(v for _t, v in rows),
                target_intervals=2,
            )
            if rows
            else (0.0, 100.0, [0, 50, 100], 50.0)
        )
        low, high = max(0.0, low), min(100.0, high)
        if high <= low:
            low, high = max(0.0, low - 1), min(100.0, high + 1)
        canvas.create_rectangle(left, top, right, bottom, outline="#555555")
        canvas.create_text(12, (top + bottom) / 2, text="He (%)", angle=90)
        canvas.create_text(
            (left + right) / 2,
            height - 8,
            text="Recording time (min)",
            font=("Arial", 8),
        )
        for minutes in x_ticks:
            if not 0 <= minutes <= x_max:
                continue
            x = left + minutes / x_max * (right - left)
            canvas.create_line(x, top, x, bottom, fill=THEME_COLORS["plot_grid"])
            canvas.create_text(
                x, bottom + 11, text=f"{minutes:g}", font=("Arial", 8)
            )
        for tick in ticks:
            if low <= tick <= high:
                y = bottom - (tick - low) / (high - low) * (bottom - top)
                canvas.create_line(left, y, right, y, fill=THEME_COLORS["plot_grid"])
                canvas.create_text(
                    left - 5, y, text=f"{tick:g}", anchor="e", font=("Arial", 8)
                )
        previous = None
        for t, v in rows:
            x = left + (t - start) / 60 / x_max * (right - left)
            y = bottom - (v - low) / (high - low) * (bottom - top)
            if previous is not None and t - previous[0] <= 300:
                canvas.create_line(
                    previous[1], previous[2], x, y, fill="#0072B2", width=1.5
                )
            else:
                canvas.create_oval(
                    x - 1.5, y - 1.5, x + 1.5, y + 1.5, fill="#0072B2", outline=""
                )
            previous = (t, x, y)
        if not rows:
            canvas.create_text(
                (left + right) / 2,
                (top + bottom) / 2,
                text="Waiting for He level data",
                font=("Arial", 9),
            )

    def _check_ppms_helium_warning(self, result: dict[str, object]) -> None:
        value = result.get("helium_percent")
        if value is None:
            return
        try:
            value = float(value)
        except (TypeError, ValueError):
            return
        if not math.isfinite(value) or not 0 <= value <= 100:
            return
        fresh = result.get("helium_fresh") is True
        if value >= 70.0:
            if fresh:
                self.ppms_helium_warning_active = False
            return
        self.ppms_helium_live_var.set(
            f"{value:.2f}%" + (" (stale)" if not fresh else "") + " ⚠ below 70%"
        )
        if self.ppms_helium_warning_active or self.shell.closing:
            return
        self.ppms_helium_warning_active = True
        stale_note = (
            "\nNote: this is a stale reading; verify the actual helium level."
            if not fresh
            else ""
        )
        messagebox.showwarning(
            "PPMS helium level warning",
            f"PPMS He level is {value:.2f}%, below 70%. Please check the liquid helium level."
            f"{stale_note}\nThis warning does not stop the scan or change the field or current settings.",
            parent=self.root,
        )

    def connect_ppms_environment(self) -> None:
        if self.state.environment_busy:
            return
        try:
            backend = self.ppms_backend_var.get()
            host = self.ppms_host_var.get().strip()
            port = int(self.ppms_port_var.get())
            PPMSMultiVuReadbackController.validate_endpoint(host, port)
        except (ValueError, tk.TclError) as error:
            messagebox.showerror("PPMS connection", str(error), parent=self.root)
            return
        self.state.environment_busy = True
        dll_path = self.ppms_qdinstrument_dll_var.get().strip()
        self.ppms_connection_var.set(f"Connecting to {host}:{port} via {backend}…")
        self._set_ppms_environment_ui(False)
        future = self.state.ppms_executor.submit(
            self.state.ppms_environment_controller.connect,
            backend,
            host,
            port,
            dll_path,
        )

        def finished() -> None:
            self.state.environment_busy = False
            try:
                result = future.result()
            except BaseException as error:
                self.ppms_connection_var.set(
                    f"Connection failed: {short_status_error(error, 120)}"
                )
                self._set_ppms_environment_ui(False)
                if not self.shell.closing:
                    messagebox.showerror(
                        "PPMS connection failed", str(error), parent=self.root
                    )
                return
            self.ppms_connection_var.set("Connected")
            self._apply_ppms_environment_readback(result)
            self._set_ppms_environment_ui(True)

        future.add_done_callback(lambda _future: self.shell.post_ui(finished))

    def disconnect_ppms_environment(self) -> None:
        if self.state.environment_busy or self.state.scan_running:
            if self.state.scan_running and not self.shell.closing:
                messagebox.showwarning(
                    "PPMS disconnect",
                    "Click Stop/Zero first and wait for the field-scan thread to finish before disconnecting",
                    parent=self.root,
                )
            return
        self.state.environment_busy = True
        self.ppms_connection_var.set("Confirming Persistent before disconnecting PPMS…")
        self._set_ppms_environment_ui(True)

        def publish_readback(data: dict[str, object]) -> None:
            if not self.shell.closing:
                snap = dict(data)
                self.shell.post_ui(lambda d=snap: self._apply_ppms_environment_readback(d))

        def release_and_disconnect():
            remote = self.state.ppms_environment_controller
            release = finalize_ppms_field_persistent(
                remote,
                intended_target_oe=None,
                timeout_s=PPMS_PERSIST_CLOSE_TIMEOUT_S,
                on_readback=publish_readback,
                logger=self.shell.thread_log,
            )
            if release.confirmed or release.outcome == "skipped_disconnected":
                remote.disconnect()
                return release, True
            return release, False

        future = self.state.ppms_executor.submit(release_and_disconnect)

        def reset_disconnected_ui(status_text: str = "Not connected") -> None:
            self.ppms_temperature_var.set("-- K")
            self.ppms_temperature_status_var.set("Status: --")
            self.ppms_field_var.set("-- Oe")
            self.ppms_field_status_var.set("Status: --")
            self.state.last_readback = None
            self.state.persistent_watch = None
            self.ppms_control_safety_var.set(False)
            self.ppms_connection_var.set(status_text)
            self._set_ppms_environment_ui(False)

        def force_disconnect() -> None:
            self.state.environment_busy = True
            self.ppms_connection_var.set("Disconnecting PPMS client (override)…")
            self._set_ppms_environment_ui(True)
            override_future = self.state.ppms_executor.submit(
                self.state.ppms_environment_controller.disconnect
            )

            def override_done() -> None:
                self.state.environment_busy = False
                try:
                    override_future.result()
                except BaseException as error:
                    if not self.shell.closing:
                        messagebox.showerror(
                            "PPMS disconnect failed", str(error), parent=self.root
                        )
                reset_disconnected_ui("Disconnected (Persistent NOT confirmed; check MultiVu)")

            override_future.add_done_callback(lambda _f: self.shell.post_ui(override_done))

        def finished() -> None:
            self.state.environment_busy = False
            try:
                release, disconnected = future.result()
            except BaseException as error:
                if not self.shell.closing:
                    messagebox.showerror(
                        "PPMS disconnect failed", str(error), parent=self.root
                    )
                reset_disconnected_ui()
                return
            if not disconnected:
                self.ppms_connection_var.set(release.message)
                self._set_ppms_environment_ui(True)
                if not self.shell.closing and messagebox.askyesno(
                    "PPMS disconnect — Persistent not confirmed",
                    f"{release.message}\n\nDisconnect PPMS client anyway? "
                    "(The magnet may still be Driven; check MultiVu.)",
                    icon="warning",
                    parent=self.root,
                ):
                    force_disconnect()
                return
            reset_disconnected_ui()

        future.add_done_callback(lambda _future: self.shell.post_ui(finished))

    def read_ppms_environment_once(self) -> None:
        if (
            not self.state.ppms_environment_controller.connected
            or self.ppms_poll_inflight
        ):
            return
        self.ppms_poll_inflight = True
        future = self.state.ppms_executor.submit(self._read_ppms_live)

        def finished() -> None:
            self.ppms_poll_inflight = False
            try:
                result = future.result()
            except BaseException as error:
                self.ppms_connection_var.set(
                    f"Read failed: {short_status_error(error, 120)}"
                )
                return
            self._apply_ppms_environment_readback(result)

        future.add_done_callback(lambda _future: self.shell.post_ui(finished))

    def _poll_ppms_helium_history(self) -> None:
        if (
            not self.state.ppms_environment_controller.connected
            or self.ppms_helium_poll_inflight
            or time.monotonic() < self.ppms_helium_poll_due
        ):
            return
        self.ppms_helium_poll_inflight = True
        try:
            future = self.state.ppms_executor.submit(self._read_ppms_cryogen_display)
        except RuntimeError:
            self.ppms_helium_poll_inflight = False
            return

        def finished():
            self.ppms_helium_poll_inflight = False
            self.ppms_helium_poll_due = time.monotonic() + 10.0
            if self.shell.closing or self.state.closed:
                return
            try:
                self._update_ppms_helium_change(future.result())
                self._draw_ppms_helium_history()
            except Exception as error:
                self.shell.thread_log(f"He trend read failed: {error}")

        future.add_done_callback(lambda _: self.shell.post_ui(finished))

    def _ppms_poll_timer(self) -> None:
        if self.shell.closing or self.state.closed:
            return
        self._poll_ppms_helium_history()
        if (
            self.state.ppms_environment_controller.connected
            and not self.state.environment_busy
            and not self.ppms_poll_inflight
            and not self.state.scan_running
        ):
            self.read_ppms_environment_once()
        try:
            self.ppms_poll_after_id = self.root.after(1000, self._ppms_poll_timer)
        except tk.TclError:
            self.ppms_poll_after_id = None

    # --- External Instruments (6221 / SR830 / 2400) ---

    def _set_ppms_device_ui(self, key: str, connected: bool) -> None:
        self.shell._set_connection_indicator(f"ppms_{key}", connected)
        if not connected and key in PPMS_SR830_KEYS:
            self.shell._set_connection_indicator(f"ppms_ref_{key}", False)
        scan_busy = bool(self.state.scan_running)
        self.ppms_device_connect_buttons[key].configure(
            state="disabled" if connected or scan_busy else "normal"
        )
        self.ppms_device_disconnect_buttons[key].configure(
            state="normal" if connected and not scan_busy else "disabled"
        )
        resource_widget = self.ppms_device_resource_widgets.get(key)
        if resource_widget is not None:
            if connected or scan_busy:
                resource_widget.configure(state="disabled")
            elif key in PPMS_SR830_KEYS and isinstance(resource_widget, ttk.Combobox):
                resource_widget.configure(state="readonly")
            else:
                resource_widget.configure(state="normal")
        self._sync_ppms_connection_toggles()
        self._refresh_ppms_start_button()

    def _refresh_ppms_start_button(self) -> None:
        """After a connection changes: Start follows the instruments the
        chosen scan needs, and the Instruments bar shows them."""
        if not getattr(self, "_ui_built", False) or not hasattr(
            self, "ppms_instrument_dots"
        ):
            return
        ready = (
            self.state.ppms_environment_controller.connected
            and bool(self.ppms_control_safety_var.get())
            and not self.state.scan_running
            and not self.state.environment_busy
        )
        self.ppms_field_scan_start_button.configure(
            state="normal" if ready and not self._ppms_scan_missing() else "disabled"
        )
        self._refresh_ppms_instruments_bar()

    def _initialize_ppms_sr830(
        self, key: str, harmonic: int, time_constant_code: int = 10
    ) -> None:
        if harmonic not in (1, 2, 3):
            raise ValueError("SR830 harmonic must be 1, 2 or 3")
        if time_constant_code not in STFMR_LOCKIN_SR830_TIME_CONSTANTS.values():
            raise ValueError(
                f"SR830 time constant code {time_constant_code!r} is not an 'SR830 TC' choice"
            )
        time_constant_code = int(time_constant_code)
        controller = self.state.ppms_instrument_controllers[key]
        configuration = (
            ("FMOD", 0),
            ("RSLP", 1),
            ("HARM", harmonic),
            ("ISRC", 1),
            ("IGND", 0),
            ("ICPL", 0),
            ("ILIN", 0),
            ("SYNC", 0),
            ("SENS", 9),
            ("OFLT", time_constant_code),
            ("OFSL", 1),
            ("RMOD", 1),
            ("PHAS", 0),
        )
        self.state.sr830_time_constant_codes.pop(key, None)
        with controller.lock:
            controller.instrument.write("*CLS")
            for command, value in configuration:
                self.runner.write_sr830_checked(key, f"{command} {value}")
            for command in SR830_DISPLAY_XY_COMMANDS:
                self.runner.write_sr830_checked(key, command)
            for command, expected in configuration:
                actual = self.runner.query_numbers(key, f"{command}?", 1)[0]
                if actual != expected:
                    raise RuntimeError(
                        f"SR830 initialisation readback mismatch: {command}={actual}, expected {expected}"
                    )
        self.state.sr830_time_constant_codes[key] = time_constant_code
        self.state.sr830_range_states.pop(key, None)
        self.state.idle_range_ready_at.pop(key, None)

    def _connect_and_initialize_ppms_device(
        self, key: str, resource: str, harmonic=None, time_constant_code: int = 10
    ):
        controller = self.state.ppms_instrument_controllers[key]
        identity = controller.connect(resource)
        try:
            if key in PPMS_SR830_KEYS:
                self._initialize_ppms_sr830(key, harmonic, time_constant_code)
            elif key == "6221":
                self.runner.initialize_6221()
        except BaseException:
            controller.disconnect()
            raise
        return identity

    def connect_ppms_device(self, key: str) -> None:
        if self.state.scan_running:
            return
        resource = self.ppms_resource_vars[key].get().strip()
        harmonic = None
        time_constant_code = 10
        if key in PPMS_SR830_KEYS:
            try:
                address = ppms_sr830_address(resource)
                harmonic = self._ppms_harmonic_value(key, 0)
                if harmonic not in (1, 2, 3):
                    raise ValueError("SR830 harmonic must be 1, 2 or 3")
            except ValueError as error:
                messagebox.showerror(
                    "PPMS SR830 address", str(error), parent=self.root
                )
                return
            try:
                time_constant_code = self._ppms_sr830_time_constant_code()
            except ValueError as error:
                messagebox.showerror("PPMS SR830 TC", str(error), parent=self.root)
                return
            for other_key in self._ppms_sr830_keys():
                if other_key == key:
                    continue
                other = self.state.ppms_instrument_controllers[other_key]
                if not other.connected:
                    continue
                try:
                    other_address = ppms_sr830_address(other.resource_name)
                except ValueError:
                    other_address = None
                if other_address == address:
                    messagebox.showerror(
                        "PPMS SR830 address",
                        f"GPIB address {address} is already connected by {PPMS_SR830_LABELS[other_key]}; "
                        "please choose another address among 8, 9 and 10.",
                        parent=self.root,
                    )
                    return

        self.ppms_device_connect_buttons[key].configure(state="disabled")
        resource_widget = self.ppms_device_resource_widgets.get(key)
        if resource_widget is not None:
            resource_widget.configure(state="disabled")
        self.ppms_device_connection_vars[key].set(
            "Connecting and initialising…"
            if harmonic is not None
            else "Connecting…"
        )
        future = self.state.ppms_executor.submit(
            self._connect_and_initialize_ppms_device,
            key,
            resource,
            harmonic,
            time_constant_code,
        )
        if harmonic is not None:
            self.state.sr830_connecting.add(key)
            self._update_ppms_sr830_tc_state()

        def finished() -> None:
            self.state.sr830_connecting.discard(key)
            self._update_ppms_sr830_tc_state()
            try:
                identity = future.result()
            except BaseException as error:
                self.ppms_device_connection_vars[key].set(
                    f"Failed: {short_status_error(error, 80)}"
                )
                self._set_ppms_device_ui(key, False)
                if not self.shell.closing:
                    messagebox.showerror(
                        "PPMS external instruments", str(error), parent=self.root
                    )
                return
            self.shell.thread_log(f"PPMS {key} connected: {identity}")
            self.ppms_device_connection_vars[key].set("Connected")
            self._set_ppms_device_ui(key, True)
            self._redraw_ppms_transport_plot()

        future.add_done_callback(lambda _future: self.shell.post_ui(finished))

    def disconnect_ppms_device(self, key: str) -> None:
        if self.state.scan_running:
            return
        controller = self.state.ppms_instrument_controllers[key]
        self.ppms_device_disconnect_buttons[key].configure(state="disabled")
        self.ppms_device_connection_vars[key].set("Disconnecting…")
        future = self.state.ppms_executor.submit(controller.disconnect)

        def finished() -> None:
            try:
                future.result()
            except BaseException as error:
                if not self.shell.closing:
                    messagebox.showerror(
                        "PPMS external instruments", str(error), parent=self.root
                    )
            self.ppms_device_connection_vars[key].set("Not connected")
            self._set_ppms_device_ui(key, False)
            self._redraw_ppms_transport_plot()

        future.add_done_callback(lambda _future: self.shell.post_ui(finished))

    def ppms_sources_off(self) -> None:
        running_scan = self.state.run_recorder is not None
        if running_scan:
            self.state.scan_stop_button = "I off"
        self.state.idle_autorange_enabled = False
        self.state.scan_preserve_on_stop = False
        self.state.scan_stop_event.set()
        self.ppms_connection_var.set(
            "Turning outputs off and confirming by readback…"
        )

        def work() -> str:
            errors = []
            confirmed = []
            for key in ("6221", "2400"):
                try:
                    controller = self.state.ppms_instrument_controllers[key]
                    with controller.lock:
                        if controller.instrument is None:
                            continue
                        controller.safe_output_off()
                        state = self.runner.query_numbers(key, "OUTP?", 1)[0]
                        if state != 0:
                            raise RuntimeError(
                                f"{key} output is still ON (OUTP?={state:g})"
                            )
                        confirmed.append(key)
                except BaseException as error:
                    errors.append(f"{key}: {error}")
            if errors:
                raise RuntimeError(" | ".join(errors))
            return (
                " / ".join(confirmed) + " output OFF confirmed by readback"
                if confirmed
                else "No source meter connected; output state cannot be confirmed"
            )

        future = self.state.submit_output_off(work)
        if running_scan and self.state.run_recorder is not None:
            self.state.run_recorder.event("stop_requested", button="I off")

        def finished() -> None:
            try:
                status = future.result()
            except BaseException as error:
                self.ppms_connection_var.set(
                    f"Output off not confirmed: {short_status_error(error, 120)}"
                )
                self.ppms_current_live_var.set("Unknown / output off not confirmed")
                if not self.shell.closing:
                    text = str(error)

                    def show() -> None:
                        if not self.shell.closing:
                            messagebox.showerror(
                                "PPMS source off", text, parent=self.root
                            )

                    self._show_later(show)
                return
            self.ppms_connection_var.set(status)
            self.ppms_current_live_var.set(
                "OFF / 0 mA" if status.startswith("6221") else "Not connected"
            )

        future.add_done_callback(lambda _future: self.shell.post_ui(finished))

    def _build_ppms_sr830_tc_choice(self, master) -> None:
        self.ppms_sr830_time_constant_var = tk.StringVar(
            value=PPMS_SR830_DEFAULT_TIME_CONSTANT
        )
        self.ppms_sr830_time_constant_applied = PPMS_SR830_DEFAULT_TIME_CONSTANT
        ttk.Label(master, text="SR830 TC").grid(row=0, column=0, padx=(0, 3))
        combo = ttk.Combobox(
            master,
            textvariable=self.ppms_sr830_time_constant_var,
            values=tuple(STFMR_LOCKIN_SR830_TIME_CONSTANTS),
            state="readonly",
            width=6,
        )
        combo.grid(row=0, column=1)
        combo.bind(
            "<<ComboboxSelected>>",
            lambda _event: self._ppms_apply_sr830_time_constant(),
        )
        for sequence in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            combo.bind(sequence, lambda _event: "break")
        self.ppms_sr830_time_constant_combo = combo

    def _ppms_sr830_time_constant_code(self) -> int:
        label = str(self.ppms_sr830_time_constant_var.get()).strip()
        if label not in STFMR_LOCKIN_SR830_TIME_CONSTANTS:
            choices = ", ".join(STFMR_LOCKIN_SR830_TIME_CONSTANTS)
            raise ValueError(f"SR830 TC must be one of: {choices}")
        return STFMR_LOCKIN_SR830_TIME_CONSTANTS[label]

    def _ppms_sr830_time_constant_idle(self) -> bool:
        return not (
            self.state.environment_busy
            or self.state.scan_running
            or self.state.sr830_connecting
        )

    def _update_ppms_sr830_tc_state(self) -> None:
        combo = getattr(self, "ppms_sr830_time_constant_combo", None)
        if combo is not None:
            combo.configure(
                state="readonly" if self._ppms_sr830_time_constant_idle() else "disabled"
            )

    def _ppms_set_sr830_time_constant(self, key: str, code: int) -> None:
        controller = self.state.ppms_instrument_controllers[key]
        with controller.lock:
            self.state.sr830_time_constant_codes.pop(key, None)
            self.runner.write_sr830_checked(key, f"OFLT {code}")
            actual = int(round(self.runner.query_numbers(key, "OFLT?", 1)[0]))
            if actual != code:
                raise RuntimeError(
                    f"time constant readback mismatch: requested OFLT {code}, read {actual}"
                )
            self.state.sr830_time_constant_codes[key] = actual
            # A time-constant change waits like any other change (user,
            # 2026-12-12); the counts and floor made before it are dropped.
            self.runner.forget_sr830_range_counts(key, time_constant_code=actual)
            self.state.idle_range_ready_at[key] = time.monotonic() + (
                sr830_change_settle_s(actual)
            )

    def _ppms_apply_sr830_time_constant(self) -> None:
        previous = self.ppms_sr830_time_constant_applied
        label = str(self.ppms_sr830_time_constant_var.get()).strip()
        if (
            label not in STFMR_LOCKIN_SR830_TIME_CONSTANTS
            or not self._ppms_sr830_time_constant_idle()
        ):
            self.ppms_sr830_time_constant_var.set(previous)
            self._update_ppms_sr830_tc_state()
            return
        code = STFMR_LOCKIN_SR830_TIME_CONSTANTS[label]
        controllers = self.state.ppms_instrument_controllers
        if not any(controllers[key].connected for key in self._ppms_sr830_keys()):
            self.ppms_sr830_time_constant_applied = label
            return
        self.state.environment_busy = True
        self._update_ppms_control_ui()

        def work():
            done, failures = [], []
            for key in self._ppms_sr830_keys():
                controller = controllers[key]
                try:
                    with controller.lock:
                        if not controller.connected:
                            continue
                        self._ppms_set_sr830_time_constant(key, code)
                    done.append(PPMS_SR830_LABELS[key])
                except Exception as error:
                    failures.append(f"{PPMS_SR830_LABELS[key]}: {error}")
            if failures:
                raise RuntimeError(" | ".join(failures))
            return done

        def finished(future):
            self.state.environment_busy = False
            self.ppms_sr830_time_constant_applied = label
            try:
                done = future.result()
                self.shell.thread_log(
                    f"PPMS SR830 TC {label} (OFLT {code}) set and confirmed by readback: "
                    + (", ".join(done) or "no SR830 connected any more")
                )
            except Exception as error:
                self.shell.thread_log(f"PPMS SR830 TC {label} update failed: {error}")
                if not self.shell.closing:
                    messagebox.showerror(
                        "SR830 TC update failed",
                        f"{error}\n\nChoose SR830 TC again to retry, or reconnect that SR830.",
                        parent=self.root,
                    )
            finally:
                self._update_ppms_control_ui()

        try:
            future = self.state.ppms_executor.submit(work)
        except Exception as error:
            self.state.environment_busy = False
            self.ppms_sr830_time_constant_var.set(previous)
            self._update_ppms_control_ui()
            messagebox.showerror(
                "SR830 TC update failed", str(error), parent=self.root
            )
            return
        future.add_done_callback(lambda f: self.shell.post_ui(lambda: finished(f)))

    def _ppms_apply_selected_harmonic(self, key: str) -> None:
        self._refresh_ppms2_plot_layout()
        if self.state.environment_busy or self.state.scan_running:
            return
        controller = self.state.ppms_instrument_controllers[key]
        if not controller.connected:
            return
        harmonic = self._ppms_harmonic_value(key, 0)
        if harmonic not in (1, 2, 3):
            return
        self.state.environment_busy = True
        self._update_ppms_control_ui()

        def work():
            with controller.lock:
                self.runner.write_sr830_checked(key, f"HARM {harmonic}")
                actual = int(self.runner.query_numbers(key, "HARM?", 1)[0])
                if actual != harmonic:
                    raise RuntimeError(
                        f"Harmonic readback mismatch: requested {harmonic}, actual {actual}"
                    )
                return actual

        def finished(future):
            self.state.environment_busy = False
            try:
                actual = future.result()
                self.shell.thread_log(
                    f"{key} harmonic updated and confirmed by readback: {actual}"
                )
            except Exception as error:
                self.shell.thread_log(f"{key} harmonic update failed: {error}")
                if not self.shell.closing:
                    messagebox.showerror(
                        "SR830 harmonic update failed", str(error), parent=self.root
                    )
            finally:
                self._update_ppms_control_ui()

        try:
            future = self.state.ppms_executor.submit(work)
        except Exception as error:
            self.state.environment_busy = False
            self._update_ppms_control_ui()
            messagebox.showerror(
                "SR830 harmonic update failed", str(error), parent=self.root
            )
            return
        future.add_done_callback(lambda f: self.shell.post_ui(lambda: finished(f)))

    def _ppms_direct_transport_settings(self) -> dict[str, object]:
        if not self.state.ppms_instrument_controllers["6221"].connected:
            raise ValueError("Please connect the 6221")
        active, zurich = self._ppms_selected_lockins()
        addresses = [
            self.state.ppms_instrument_controllers[k].resource_name for k in active
        ]
        if len(set(addresses)) != len(addresses):
            raise ValueError("The SR830 addresses must differ")
        settings = validate_ppms_transport_scan_settings(
            self.ppms_transport_current_var.get(),
            self.ppms_transport_frequency_var.get(),
            self.ppms_transport_compliance_var.get(),
            self._ppms_harmonic_value("830_a"),
            self._ppms_harmonic_value("830_b"),
            active,
            allow_no_lockins=zurich,
            harmonic_c=self._ppms_harmonic_value("830_c"),
        )
        if any(
            settings[k] not in (1, 2, 3)
            for k in ("harmonic_a", "harmonic_b", "harmonic_c")
        ):
            raise ValueError("Harmonic must be 1, 2 or 3")
        return settings

    def _ppms_set_current_direct(self) -> None:
        try:
            self._require_ppms_control_ready()
            settings = self._ppms_direct_transport_settings()
        except Exception as error:
            messagebox.showerror("Set current", str(error), parent=self.root)
            return
        if self.state.environment_busy:
            return
        self.state.scan_stop_event.clear()

        def operation():
            self.state.idle_autorange_enabled = False
            try:
                self.runner.configure_transport_scan(settings, sink=self)
                self.state.k6221_zero_output = settings["current_rms_ma"] == 0
                self.state.zurich_autorange_pending = settings["current_rms_ma"] != 0
                self.state.idle_range_ready_at = {}
                for state in self.state.sr830_range_states.values():
                    state.low_range_count = 0
                    state.low_range_target = None
                self.state.idle_autorange_enabled = (
                    settings["current_rms_ma"] != 0
                    and not self.state.scan_stop_event.is_set()
                )
            except BaseException:
                self.runner._stop_transport_source(sink=self)
                raise

        self._run_ppms_command(
            "Setting 6221 AC current…",
            operation,
            success_text=(
                f"6221 output ON confirmed by readback; {settings['current_rms_ma']:g} mA RMS / "
                f"{settings['frequency_hz']:g} Hz; external reference confirmed"
            ),
        )

    # --- Zurich MFLI UI ---

    def _set_zurich_busy(self, busy: bool) -> None:
        self.state.zurich_busy = busy
        self.shell._set_connection_indicator(
            "zurich_connection", self.state.zurich_controller.mfli_connected
        )
        if not self.state.zurich_controller.mfli_connected:
            self.shell._set_connection_indicator("zurich_reference", False)
        locked = busy or self.state.scan_running
        self.zurich_select.configure(state="disabled" if locked else "normal")
        self.zurich_connect_button.configure(state="disabled" if locked else "normal")
        self.zurich_disconnect_button.configure(
            state="normal"
            if not locked and self.state.zurich_controller.mfli_connected
            else "disabled"
        )
        for entry in self.zurich_entries:
            entry.configure(
                state="disabled" if locked else widget_idle_state(entry)
            )
        self.zurich_entries[0].configure(
            state="disabled"
            if locked or self.state.zurich_controller.mfli_connected
            else widget_idle_state(self.zurich_entries[0])
        )
        for combo in (self.zurich_reference_combo, self.zurich_harmonic_combo):
            combo.configure(state="disabled" if locked else "readonly")
        self._sync_ppms_connection_toggles()
        self._refresh_ppms_start_button()

    def _zurich_needs_md_text(self, harmonic: str) -> str | None:
        return self.state.zurich_needs_md_text(harmonic)

    def _apply_ppms2_zurich_harmonic(self) -> None:
        if (
            self.state.closed
            or self.shell.closing
            or self.state.scan_running
        ):
            return
        self._refresh_ppms2_plot_layout()
        if self.state.zurich_busy:
            self.root.after(100, self._apply_ppms2_zurich_harmonic)
            return
        if self.state.zurich_controller.mfli_connected:
            self.connect_ppms2_zurich(apply_only=True)

    def connect_ppms2_zurich(self, *, apply_only: bool = False) -> None:
        if (
            self.state.zurich_busy
            or self.state.closed
            or self.state.scan_running
        ):
            return
        try:
            device, servers = zurich_mfli_choice(self.zurich_resource.get())
            reference = self.zurich_reference.get()
            harmonic = str(self.zurich_harmonic.get())
            tau = float(self.zurich_timeconstant.get())
            frequency = float(self.ppms_transport_frequency_var.get())
            if (
                not device
                or harmonic not in ("1", "2", "3", "1+2", "1+2+3")
                or not math.isfinite(tau)
                or tau <= 0
                or not math.isfinite(frequency)
                or frequency <= 0
            ):
                raise ValueError(
                    "Please check the device name, harmonic, time constant and the PPMS reference frequency"
                )
        except (ValueError, tk.TclError) as error:
            messagebox.showerror(
                "PPMS Zurich settings", str(error), parent=self.root
            )
            return
        if not apply_only:
            self.state.zurich_controller.mfli_server_candidates = servers
        self._set_zurich_busy(True)
        self.zurich_status.set(
            "Updating harmonic and verifying configuration…"
            if apply_only
            else "Connecting and configuring…"
        )
        self.shell._set_connection_indicator("zurich_reference", False)
        one_order: dict[str, str] = {}

        def work():
            nonlocal harmonic
            controller = self.state.zurich_controller
            try:
                if not apply_only:
                    controller.connect_mfli(device)
                elif not controller.mfli_connected:
                    raise RuntimeError("Zurich is disconnected; harmonic not updated")
                with controller.lock:
                    multi = controller.mfli_has_multi_demod()
                    self.state.zurich_has_md = multi
                    if not multi and harmonic in ("1+2", "1+2+3"):
                        one_order["was"], harmonic = harmonic, "1"
                    controller.configure_mfli(
                        "AC",
                        1 if harmonic in ("1+2", "1+2+3") else int(harmonic),
                        "R",
                        reference_source=reference,
                        sample_rate_hz=NONLOCAL_SAMPLE_HZ,
                        input_impedance="10 MΩ",
                        input_scaling=1.0,
                        timeconstant_s=tau,
                        external_reference_demodulator=3 if multi else None,
                    )
                    if harmonic in ("1+2", "1+2+3"):
                        controller.configure_second_harmonic(tau)
                    if harmonic == "1+2+3":
                        controller.configure_third_harmonic(tau)
                    controller.disable_unused_ppms_demods(harmonic)
            except Exception:
                if not apply_only:
                    controller.disconnect_mfli()
                raise

        try:
            future = self.state.zurich_executor.submit(work)
        except Exception as error:
            self._set_zurich_busy(False)
            self.zurich_status.set(
                f"Configuration not started: {short_status_error(error, 90)}"
            )
            return

        def finished():
            if self.state.closed or self.shell.closing:
                return
            try:
                future.result()
                self.state.zurich_expected_frequency = frequency
                if one_order:
                    self.zurich_harmonic.set(harmonic)
                    self.shell.thread_log(
                        f'PPMS Zurich {device.upper()} has no MF-MD option: it reads one harmonic at a time, so harmonic {one_order["was"]} was changed to {harmonic} (its reference on Demod 2, as on the Non-local pages)'
                    )
                self.zurich_status.set(
                    f"Connected; harmonic {harmonic} applied; AC / 10 MΩ"
                    + ("; no MF-MD: one harmonic" if one_order else "")
                )
                self.shell.thread_log(
                    f"PPMS Zurich harmonic {harmonic} applied and configuration verified"
                )
            except Exception as error:
                self.zurich_status.set(
                    f"Connect/configure failed: {short_status_error(error, 90)}"
                )
                self.zurich_values.set("Reading unavailable")
                self.shell.thread_log(
                    f"PPMS Zurich configuration failed: {error}"
                )
                if not self.shell.closing:
                    try:
                        messagebox.showerror(
                            "Zurich harmonic update failed"
                            if apply_only
                            else "PPMS Zurich connect / configure failed",
                            str(error),
                            parent=self.root,
                        )
                    except Exception:
                        pass
            if one_order:
                try:
                    self._refresh_ppms2_plot_layout()
                except Exception as error:
                    self.shell.thread_log(
                        f"PPMS plot layout not refreshed after the harmonic change: {error}"
                    )
            self._set_zurich_busy(False)

        future.add_done_callback(lambda _: self.shell.post_ui(finished))

    def disconnect_ppms2_zurich(self) -> None:
        if (
            self.state.zurich_busy
            or self.state.closed
            or self.state.scan_running
        ):
            return
        self._set_zurich_busy(True)
        future = self.state.zurich_executor.submit(
            self.state.zurich_controller.disconnect_mfli
        )

        def finished():
            if self.state.closed or self.shell.closing:
                return
            try:
                future.result()
                self.zurich_status.set("Not connected")
            except Exception as error:
                self.zurich_status.set(
                    f"Disconnect failed: {short_status_error(error, 90)}"
                )
            self.zurich_values.set(
                "X: -- V    Y: -- V    R: -- V    θ: -- °    Ref: -- Hz"
            )
            self._set_zurich_busy(False)

        future.add_done_callback(lambda _: self.shell.post_ui(finished))

    def _display_zurich_sample(self, sample: dict[str, object]) -> None:
        self.zurich_values.set(
            f"X: {sample['X']:.7g} V    Y: {sample['Y']:.7g} V    R: {sample['R']:.7g} V    θ: {sample['phase_deg']:.4f}°    Ref: {sample['reference_frequency_hz']:.4f} Hz"
        )
        self.zurich_status.set(
            ("LOCK" if sample["reference_valid"] else "WARNING")
            + "; "
            + str(sample["status_text"])
        )
        self.shell._set_connection_indicator(
            "zurich_reference",
            bool(sample["reference_valid"]),
            fault=bool(sample.get("input_overload")),
        )
        self.zurich_range_var.set(
            "Autorange " + format_voltage_range(sample.get("input_range_v"))
        )

    def _poll_ppms2_zurich(self) -> None:
        if self.state.closed or self.shell.closing:
            return
        if (
            not self.state.zurich_busy
            and not self.state.zurich_reading
            and not self.state.scan_running
            and self.state.zurich_controller.mfli_connected
        ):
            try:
                expected = float(self.ppms_transport_frequency_var.get())
                if math.isfinite(expected) and expected > 0:
                    self.state.zurich_expected_frequency = expected
            except (ValueError, tk.TclError):
                pass
            self.state.zurich_reading = True

            def read():
                with self.state.zurich_controller.lock:
                    return self.runner.read_zurich_ranged(
                        self.state.zurich_expected_frequency, sink=self
                    )

            future = self.state.zurich_executor.submit(read)

            def finished():
                if self.state.closed or self.shell.closing:
                    return
                try:
                    sample = future.result()
                    self._display_zurich_sample(sample)
                except Exception as error:
                    self.zurich_status.set(
                        f"Read failed: {short_status_error(error, 80)}"
                    )
                    self.shell._set_connection_indicator("zurich_reference", False)
                    self.zurich_values.set(
                        "Reading unavailable (stale values hidden)"
                    )
                self.state.zurich_reading = False

            future.add_done_callback(lambda _: self.shell.post_ui(finished))
        self.zurich_after_id = self.root.after(1000, self._poll_ppms2_zurich)

    # --- Scan Start / Stop / Save / Plot ---

    def _apply_ppms_mode_acquisition_default(self, mode: str) -> None:
        shown = getattr(
            self, "ppms_acquisition_default_shown", f"{PPMS_ACQUISITION_S:g}"
        )
        seconds = (
            PPMS_TEMPERATURE_ACQUISITION_S
            if mode == "Temperature"
            else PPMS_ACQUISITION_S
        )
        new = f"{seconds:g}"
        if str(self.ppms_acquisition_time_var.get()).strip() == shown:
            self.ppms_acquisition_time_var.set(new)
            self.ppms_acquisition_default_shown = new
        else:
            self.ppms_acquisition_default_shown = None

    def _ppms_field_read_at_start(self) -> float:
        try:
            field = float((self.state.last_readback or {})["field_oe"])
        except (KeyError, TypeError, ValueError):
            field = math.nan
        if not math.isfinite(field):
            raise ValueError(
                "No PPMS field reading yet: wait for the live reading, then start the scan again (this mode records the field read at Start as its target_field_oe)"
            )
        return field

    def _ppms_run_settings(
        self,
        mode: str,
        sequence,
        rate_oe_s: float,
        stable_s: float,
        approach: int,
        transport_settings: dict[str, object],
        pass_settles,
        settle_s: float,
        estimated_s: float,
        fixed_field: float,
        scan_field: bool,
        zurich_settings: dict[str, object] | None = None,
    ) -> dict[str, object]:
        def box(variable):
            try:
                return variable.get()
            except Exception:
                return None

        resources = {}
        resource_vars = getattr(self, "ppms_resource_vars", {})
        for key, controller in self.state.ppms_instrument_controllers.items():
            typed = (
                box(resource_vars[key])
                if key in resource_vars
                else None
            )
            resources[key] = dict(
                label=str(getattr(controller, "label", key)),
                resource=str(getattr(controller, "resource_name", "") or typed or ""),
                connected=bool(getattr(controller, "connected", False)),
                identity=str(getattr(controller, "identity", "") or ""),
            )
        zurich = self.state.zurich_controller
        resources["zurich"] = dict(
            label="Zurich MFLI",
            resource=str(box(getattr(self, "zurich_resource", None)) or ""),
            connected=bool(getattr(zurich, "mfli_connected", False)),
            identity=str(getattr(zurich, "mfli_identity", "") or ""),
        )
        passes = transport_settings.get("harmonic_passes", ())
        scan = {
            key: value
            for key, value in transport_settings.items()
            if key != "harmonic_passes"
        }
        return dict(
            mode=mode,
            scan=scan,
            field=dict(
                commanded=bool(scan_field),
                sequence_oe=[point[3] for point in sequence],
                rate_oe_s=rate_oe_s,
                approach_code=approach,
                target_field_oe=(None if scan_field else fixed_field),
                note=(
                    "the scan sets each field, Driven"
                    if scan_field
                    else "not commanded; target_field_oe is the field read at Start"
                ),
            ),
            timing=dict(
                settle_s=stable_s,
                acquire_s=transport_settings.get("acquisition_s"),
                effective_settle_s=settle_s,
                settle_time_constants=LOCKIN_SETTLE_TAUS,
                per_pass=[
                    dict(
                        harmonic_pass=index,
                        effective_settle_s=wait,
                        slowest_tc_s=tc,
                        slowest_meter=meter,
                    )
                    for index, (wait, tc, meter) in enumerate(pass_settles, 1)
                ],
                estimated_s=estimated_s,
            ),
            harmonic_passes=[
                dict(
                    harmonic_pass=config.get("harmonic_pass", index),
                    harmonics={
                        PPMS_SR830_LABELS.get(key, key): config.get(
                            PPMS_SR830_HARMONIC_SETTING_KEYS.get(key, "")
                        )
                        for key in config.get("active_lockins", ())
                    },
                )
                for index, config in enumerate(passes, 1)
            ],
            zurich=(
                dict(zurich_settings)
                if zurich_settings is not None
                else dict(used=False)
            ),
            sr830_time_constant_codes=dict(self.state.sr830_time_constant_codes),
            ending=(
                "every end zeroes the 6221 (read back); the temperature and the angle are kept; "
                + (
                    "Stop keeps the field, I off / a field failure / closing set it to 0 Oe"
                    if scan_field
                    else "the field is not commanded"
                )
            ),
            environment=dict(
                backend=str(
                    getattr(self.state.ppms_environment_controller, "backend", "")
                ),
                last_reading=dict(self.state.last_readback or {}),
            ),
            resources=resources,
            safety_confirmed=bool(box(getattr(self, "ppms_control_safety_var", None))),
        )

    def start_ppms_field_scan(self) -> None:
        if self.state.scan_running or self.state.environment_busy:
            return
        if self.ppms_lockin_selection["zurich"].get() and self.state.zurich_busy:
            self.ppms_field_scan_status_var.set(
                "Zurich is connecting; start the scan later"
            )
            return
        zurich_enabled = bool(self.ppms_lockin_selection["zurich"].get())
        zurich_harmonic = "1+2+3"
        zurich_reference = "Trigger In 1"
        zurich_tau = 1.0
        if zurich_enabled:
            try:
                zurich_harmonic = str(self.zurich_harmonic.get())
                zurich_reference = self.zurich_reference.get()
                zurich_tau = float(self.zurich_timeconstant.get())
                if (
                    zurich_harmonic not in ("1", "2", "3", "1+2", "1+2+3")
                    or not math.isfinite(zurich_tau)
                    or zurich_tau <= 0
                ):
                    raise ValueError(
                        "Please check the Zurich harmonic and time constant"
                    )
                problem = self._zurich_needs_md_text(zurich_harmonic)
                if problem:
                    raise ValueError(problem)
            except (ValueError, tk.TclError) as error:
                messagebox.showerror(
                    "PPMS Zurich parameters", str(error), parent=self.root
                )
                return

        self.state.scan_stop_event.clear()
        try:
            self._require_ppms_control_ready()
            mode = self.ppms_simple_mode.get()
            if mode not in PPMS_SCAN_MODES:
                raise ValueError("Please select a valid scan mode")

            def number(variable, label):
                raw = str(variable.get()).strip()
                if not raw:
                    raise ValueError(
                        f"Please fill in {label}; the live reading on the right does not replace the setpoint on the left"
                    )
                try:
                    value = float(raw)
                except ValueError:
                    raise ValueError(
                        f"{label} must be a number, current input: {raw!r}"
                    ) from None
                if not math.isfinite(value):
                    raise ValueError(f"{label} must be a finite value")
                return value

            plan = plan_ppms_scan_axes(
                mode,
                tuple(
                    number(
                        v,
                        f"frequency {label} (Hz)"
                        if mode == "Frequency"
                        else f"scan {label}",
                    )
                    for v, label in zip(
                        self.ppms_simple_range[:2]
                        if mode == "Frequency"
                        else self.ppms_simple_range,
                        ("start", "end")
                        if mode == "Frequency"
                        else ("start", "end", "step"),
                    )
                ),
                outer_field_range=tuple(
                    number(v, f"outer field {label} (Oe)")
                    for v, label in zip(
                        self.ppms_outer_field_scan_range, ("start", "end", "step")
                    )
                )
                if mode == "Angle+Field"
                else None,
                temperature_range=tuple(
                    number(v, f"outer temperature {label}")
                    for v, label in zip(
                        self.ppms_temperature_scan_range, ("start", "end", "step")
                    )
                )
                if mode
                in ("Field+Temperature", "Angle+Temperature", "Current+Temperature")
                else None,
                frequency_range=tuple(
                    number(v, f"outer frequency {label} (Hz)")
                    for v, label in zip(
                        self.ppms_frequency_scan_range, ("start", "end")
                    )
                )
                if mode == "Frequency+Current"
                else None,
            )
            values = plan.values
            frequencies = plan.frequencies
            current_sweep = plan.current_sweep
            scan_field = plan.scan_field
            field_outer = plan.field_outer
            field_commanded = plan.field_commanded
            outer_fields = plan.outer_fields
            temperatures = plan.temperatures
            fixed_field = (
                values[0]
                if scan_field
                else outer_fields[0]
                if field_outer
                else self._ppms_field_read_at_start()
            )
            fixed_temp = (
                temperatures[0]
                if temperatures is not None
                else number(
                    self.ppms_temperature_target_var,
                    "the fixed temperature on the left (K)",
                )
            )
            temperature_delay_s = 0.0
            if mode in (
                "Field+Temperature",
                "Angle+Temperature",
                "Current+Temperature",
            ):
                temperature_delay_s = number(
                    self.ppms_temperature_delay_var,
                    "wait after each temperature change (Wait s)",
                )
                if not 0 <= temperature_delay_s <= 86400:
                    raise ValueError(
                        "The wait after each temperature change (Wait s) must be within 0–86400 s"
                    )
            fixed_angle = (
                values[0]
                if mode in ("Angle", "Angle+Temperature", "Angle+Field")
                else number(
                    self.ppms_motor_target_var, "the fixed angle on the left (°)"
                )
            )
            start_oe, end_oe = (
                (values[0], values[-1])
                if scan_field
                else (outer_fields[0], outer_fields[-1])
                if field_outer
                else (fixed_field, fixed_field)
            )
            stable_s = number(
                self.ppms_field_scan_stable_var, "settle time per point (s)"
            )
            acquisition_s = number(
                self.ppms_acquisition_time_var, "acquisition time per point (s)"
            )
            if not 0 < acquisition_s <= 86400:
                raise ValueError(
                    "Acquisition time must be greater than 0 and at most 86400 s"
                )
            rate_oe_s = number(self.ppms_field_rate_var, "field rate (Oe/s)")
            if scan_field:
                validate_ppms_field_command(start_oe, rate_oe_s)
                validate_ppms_field_command(end_oe, rate_oe_s)
            elif field_outer:
                for field in outer_fields:
                    try:
                        validate_ppms_field_command(field, rate_oe_s)
                    except ValueError as error:
                        raise ValueError(
                            f"Outer field {field:g} Oe: {error}"
                        ) from None
            else:
                validate_ppms_field_command(0.0, rate_oe_s)
            if not math.isfinite(stable_s) or not 0 <= stable_s <= 86400:
                raise ValueError(
                    "PPMS settle time per point must be within 0–86400 s"
                )
            fields = (
                values
                if scan_field
                else outer_fields
                if field_outer
                else (fixed_field,)
            )
            if scan_field:
                fields = fields + fields[-2::-1]
            sequence = tuple(
                (1, i, len(fields), value) for i, value in enumerate(fields, 1)
            )
            approach = self._ppms_field_approach_code(
                self.ppms_field_approach_var.get()
            )
            if not self.state.ppms_instrument_controllers["6221"].connected:
                raise RuntimeError(
                    "A PPMS field scan must measure synchronously; connect the Keithley 6221 first"
                )
            active_lockins, use_zurich = self._ppms_selected_lockins()
            addresses = [
                ppms_sr830_address(
                    self.state.ppms_instrument_controllers[key].resource_name
                )
                for key in active_lockins
            ]
            if len(addresses) != len(set(addresses)):
                raise RuntimeError("SR830 slots cannot share a GPIB address")
            transport_settings = validate_ppms_transport_scan_settings(
                values[0] if current_sweep else self.ppms_transport_current_var.get(),
                frequencies[0]
                if frequencies
                else self.ppms_transport_frequency_var.get(),
                self.ppms_transport_compliance_var.get(),
                self._ppms_harmonic_value("830_a"),
                self._ppms_harmonic_value("830_b"),
                active_lockins,
                allow_no_lockins=use_zurich,
                harmonic_c=self._ppms_harmonic_value("830_c"),
            )
            nested = {
                "angle": values
                if mode in ("Angle", "Angle+Temperature", "Angle+Field")
                else (fixed_angle,),
                "temperature": temperatures
                if temperatures is not None
                else (fixed_temp,),
            }
            currents = (
                values if current_sweep else (transport_settings["current_rms_ma"],)
            )
            for current in currents:
                validate_ppms_transport_scan_settings(
                    current,
                    transport_settings["frequency_hz"],
                    transport_settings["compliance_v"],
                    transport_settings["harmonic_a"],
                    transport_settings["harmonic_b"],
                    active_lockins,
                    allow_no_lockins=use_zurich,
                    harmonic_c=transport_settings["harmonic_c"],
                )
            if (
                self.state.ppms_environment_controller.backend
                != PPMS_QDINSTRUMENT_BACKEND
                or not self.ppms_motor_confirm_var.get()
            ):
                raise ValueError(
                    "Angle scans need QDInstrument and the motor-specific safety confirmation"
                )
            if any(not -370 <= a <= 370 for a in nested["angle"]):
                raise ValueError("Angle range is limited to −370 to 370°")
            temp_rate = float(self.ppms_temperature_rate_var.get())
            for t in nested.get("temperature", ()):
                ppms_scan_temperature_segments(
                    float((self.state.last_readback or {}).get("temperature_k", 300)),
                    t,
                    temp_rate,
                )
            total = (
                len(sequence)
                * len(nested["angle"])
                * len(nested["temperature"])
                * len(currents)
            )
            harmonic_passes = self._ppms_harmonic_passes(transport_settings)
            total *= len(harmonic_passes)
            if frequencies:
                total *= len(frequencies)
            if total > 100000:
                raise ValueError(
                    "Nested scans are limited to 100000 measurement points"
                )
            if frequencies:
                for frequency in frequencies:
                    for config in harmonic_passes:
                        try:
                            validate_ppms_transport_scan_settings(
                                config["current_rms_ma"],
                                frequency,
                                config["compliance_v"],
                                config["harmonic_a"],
                                config["harmonic_b"],
                                config["active_lockins"],
                                allow_no_lockins=bool(
                                    config.get("allow_no_lockins", False)
                                ),
                                harmonic_c=config["harmonic_c"],
                            )
                        except ValueError as error:
                            raise ValueError(
                                f"At {frequency:g} Hz: {error}"
                            ) from None
                transport_settings["frequencies"] = tuple(frequencies)
            if any(
                transport_settings[k] not in (1, 2, 3)
                for k in ("harmonic_a", "harmonic_b")
            ):
                raise ValueError("SR830 harmonic must be 1, 2 or 3")
            transport_settings["nested"] = nested
            if field_outer:
                transport_settings["outer_fields"] = tuple(outer_fields)
            transport_settings["currents"] = currents
            transport_settings["scan_mode"] = mode
            transport_settings["acquisition_s"] = acquisition_s
            transport_settings["temperature_rate"] = temp_rate
            transport_settings["temperature_delay_s"] = temperature_delay_s
            transport_settings[
                "temperature_approach"
            ] = self._ppms_temperature_approach_code(
                self.ppms_temperature_approach_var.get()
            )
            slowdown = float(self.ppms_motor_speed_var.get())
            if not slowdown.is_integer() or not 0 <= slowdown <= 14:
                raise ValueError("Decel code must be an integer within 0–14")
            transport_settings["slowdown"] = int(slowdown)
            transport_settings["harmonic_passes"] = tuple(
                self._ppms_harmonic_passes(transport_settings)
            )
            sr830_tc_code = self._ppms_sr830_time_constant_code()
        except (ValueError, TypeError, RuntimeError, tk.TclError) as error:
            messagebox.showerror(
                "PPMS scan parameters", str(error), parent=self.root
            )
            return

        initial_field = start_oe
        if self.state.last_readback is not None:
            try:
                initial_field = float(self.state.last_readback["field_oe"])
            except (KeyError, TypeError, ValueError):
                pass
        pass_settles = [
            self.runner.lockin_settle(
                stable_s,
                settings["active_lockins"],
                use_zurich,
                fallback_code=sr830_tc_code,
                zurich_tau=zurich_tau,
            )
            for settings in harmonic_passes
        ]
        points_per_pass = total // max(1, len(harmonic_passes))
        blocks = len(nested["angle"]) * len(nested["temperature"]) * len(currents)
        field_ramp_s = 0.0
        if scan_field:
            previous = initial_field
            for _pass in harmonic_passes:
                for _block in range(blocks):
                    for _loop, _point, _count, target in sequence:
                        field_ramp_s += abs(target - previous) / rate_oe_s
                        previous = target
        rotator_moves = 0
        sweep_moves = 0
        return_moves = 0
        if field_outer:
            previous = initial_field
            for _pass in harmonic_passes:
                for _loop, _point, _count, target in sequence:
                    field_ramp_s += abs(target - previous) / rate_oe_s
                    previous = target
            angles = nested["angle"]

            def moves(start, end):
                return len(ppms_scan_axis(start, end, 0.9)) - 1

            try:
                present_angle = float(
                    (self.state.last_readback or {})["angle_deg"]
                )
            except (KeyError, TypeError, ValueError):
                present_angle = float(angles[0])
            sweeps = len(sequence) * len(harmonic_passes)
            sweep_moves = sum(moves(a, b) for a, b in zip(angles, angles[1:]))
            return_moves = moves(angles[-1], angles[0])
            rotator_moves = (
                moves(present_angle, angles[0])
                + sweeps * sweep_moves
                + (sweeps - 1) * return_moves
            )
            blocks *= len(sequence)
        estimated_seconds = field_ramp_s + sum(
            (settle + acquisition_s) * points_per_pass
            for settle, _tc, _meter in pass_settles
        )
        estimated_seconds += rotator_moves * PPMS_ROTATOR_MOVE_ALLOWANCE_S
        set_ups = blocks * len(harmonic_passes)
        if frequencies:
            blocks = (
                len(nested["angle"])
                * len(nested["temperature"])
                * len(frequencies)
            )
            set_ups = blocks
            freq_setup_s = sum(
                float(acquisition_s)
                + max(
                    0.0,
                    NONLOCAL_FSCAN_SETTLE_PERIODS / float(freq)
                    - float(settle_s_i),
                )
                + (PPMS_SET_UP_ALLOWANCE_S if idx else 0.0)
                for idx, (settle_s_i, _tc, _m) in enumerate(pass_settles)
                for freq in frequencies
            )
            estimated_seconds += (
                len(nested["angle"])
                * len(nested["temperature"])
                * freq_setup_s
            )
        estimated_seconds += 6.0 * total + PPMS_SET_UP_ALLOWANCE_S * set_ups
        previous_temperature = float(
            (self.state.last_readback or {}).get(
                "temperature_k", nested["temperature"][0]
            )
        )
        # Wait s counts only where the temperature changes (as the runner).
        held_at = None
        for _pass in harmonic_passes:
            for _angle in (
                (None,) if mode == "Angle+Temperature" else nested["angle"]
            ):
                for temperature in nested["temperature"]:
                    estimated_seconds += (
                        abs(temperature - previous_temperature) / temp_rate * 60.0
                    )
                    if (
                        abs(temperature - previous_temperature)
                        > PPMS_TEMPERATURE_UNCHANGED_K
                        if held_at is None
                        else temperature != held_at
                    ):
                        estimated_seconds += temperature_delay_s
                    previous_temperature = temperature
                    held_at = temperature
        estimate_text = format_scan_duration(estimated_seconds)
        rotation_note = ""
        try:
            present_angle = float((self.state.last_readback or {})["angle_deg"])
            turn = abs(float(nested["angle"][0]) - present_angle)
            if turn > 30.0:
                rotation_note = f"\n\nThe sample rotator turns {turn:.1f}° first ({present_angle:.1f}° → {float(nested['angle'][0]):.1f}°)."
        except (KeyError, TypeError, ValueError):
            pass
        settle_s, slowest_tc_s, slowest_meter = max(
            pass_settles, key=lambda item: item[0]
        )
        settle_text = ppms_lockin_settle_text(
            stable_s, settle_s, slowest_tc_s, slowest_meter
        )
        settle_line = f"Wait before each reading: {settle_text}"
        if temperature_delay_s:
            settle_line = (
                f"Wait after each temperature change is stable: {format_scan_duration(temperature_delay_s)}, then the scan at it\n"
                + settle_line
            )
        later = sorted(
            {settle for settle, _tc, _meter in pass_settles} - {settle_s}
        )
        if later:
            settle_line += (
                "; harmonic passes with fewer lock-ins wait "
                + ", ".join(f"{settle:g}" for settle in later)
                + " s"
            )
        frequency_text = (
            ppms_frequency_count_text(frequencies) if frequencies else ""
        )
        frequency_line = ""
        if frequencies:
            frequency_line = (
                f"Frequencies: {frequency_text}"
                + (
                    " (Step not used)"
                    if mode == "Frequency"
                    else ", the whole current sweep at each"
                )
                + "\nAt each frequency the 6221 is switched off and set up again at it and the lock-ins' "
                "reference lock is awaited; the first point then waits as below, at least "
                f"{NONLOCAL_FSCAN_SETTLE_PERIODS:g} periods of the frequency, and takes agreeing windows"
                + (
                    "; the other currents change only the 6221 amplitude"
                    if mode == "Frequency+Current"
                    else ""
                )
                + f"\nHeld as in a Current scan: {fixed_temp:g} K (T K) and {fixed_angle:g}° (Angle °); "
                "the field is not commanded\n"
            )
        if field_outer:
            def step_text(points, unit):
                return (
                    f" (Step {abs(points[1] - points[0]):g}{unit})"
                    if len(points) > 1
                    else ""
                )

            angles = nested["angle"]
            ramp_step = (
                f"about {format_scan_duration(abs(sequence[1][3] - sequence[0][3]) / rate_oe_s)} per step; "
                if len(sequence) > 1
                else ""
            )
            frequency_line = (
                f"Outer fields: {len(sequence)} steps, {sequence[0][3]:g} to {sequence[-1][3]:g} Oe"
                f"{step_text([point[3] for point in sequence], ' Oe')}, the whole angle sweep at each\n"
                f"At each field: set Driven at {rate_oe_s:g} Oe/s ({ramp_step}about "
                f"{format_scan_duration(abs(sequence[0][3] - initial_field) / rate_oe_s)} to the first field "
                f"from {initial_field:g} Oe; {format_scan_duration(field_ramp_s)} of ramps in all), its "
                "stable reading awaited, then the angles; the first angle after each field change takes "
                "agreeing windows\n"
                f"Angles per field: {len(angles)}, {angles[0]:g} to {angles[-1]:g}°{step_text(angles, '°')}; "
                f"rotator: {sweep_moves} moves of at most 0.9° per sweep and {return_moves} back to "
                f"{angles[0]:g}° before each later field, {rotator_moves} moves in all (planned at "
                f"{PPMS_ROTATOR_MOVE_ALLOWANCE_S:g} s each)\n"
                f"Held as in an Angle scan: {fixed_temp:g} K (T K)\n"
            )
        if field_commanded:
            field_end = "the field stays at its setpoint after Stop, and is set to 0 Oe after I off, a field failure or closing the program"
        else:
            field_end = f"the field is not commanded (the CSV's target_field_oe is the field read now, {fixed_field:g} Oe)"
        end_line = f"\n\nAt every end (completed, stopped or failed) the 6221 is switched off and read back as off. The temperature and the angle stay where the scan left them; {field_end}."
        if not self._ppms_confirm_new_save_place():
            self.ppms_field_scan_status_var.set(
                f"{mode} scan not started: change the folder or file name first"
            )
            return
        if not ask_scan_start(
            self.root,
            "PPMS scan time estimate",
            f"Scan mode: {mode}\n{frequency_line}Measurement points: {total}\n{settle_line}\n"
            f"Estimated duration: about {estimate_text}\n\n"
            "This is an estimate; the actual duration may grow with instrument settling and rotation waits."
            + rotation_note
            + end_line
            + (
                "\n\nStart the scan?"
                if self._ppms_chosen_folder()
                else "\n\nContinue to choose the run folder and start the scan?"
            ),
            f"about {estimate_text}",
            warning=rotation_note.strip(),
            icon="warning" if rotation_note else "question",
        ):
            return

        try:
            run_settings = self._ppms_run_settings(
                mode,
                sequence,
                rate_oe_s,
                stable_s,
                approach,
                transport_settings,
                pass_settles,
                settle_s,
                estimated_seconds,
                fixed_field,
                field_commanded,
                zurich_settings=(
                    dict(
                        harmonics=zurich_harmonic,
                        reference=zurich_reference,
                        time_constant_s=zurich_tau,
                    )
                    if zurich_enabled
                    else None
                ),
            )
        except Exception as error:
            messagebox.showerror(
                "PPMS run log",
                f"Could not gather the settings for the run log; the scan was not started: {error}",
                parent=self.root,
            )
            return

        last_folder = self.state.run_folder
        initial_dir = None
        if last_folder is not None and Path(last_folder).parent.is_dir():
            initial_dir = Path(last_folder).parent
        if self.state.scan_stop_event.is_set():
            self.ppms_field_scan_status_var.set(
                f"{mode} scan not started: I off was pressed"
            )
            return
        page_folder = getattr(self, "ppms_save_folder_var", None)
        page_name = getattr(self, "ppms_file_name_var", None)
        where = {}
        if page_folder is not None:
            # The Scan card holds the folder and the name; no folder yet:
            # the folder picker first, then the scan (user, 2026-12-12).
            where = {
                "folder": str(page_folder.get()).strip() or None,
                "name": str(page_name.get()) if page_name is not None else None,
            }
        recorder = begin_scan_run(
            self.root,
            "PPMS",
            "Select the folder for the PPMS run",
            initial_dir,
            run_settings,
            **where,
        )
        if recorder is None:
            return
        if page_folder is not None:
            page_folder.set(str(Path(recorder.directory).parent))
        if self.state.scan_stop_event.is_set():
            recorder.close(
                "not_started",
                stop_reason="I off was pressed before the scan started",
                points_saved=0,
            )
            self.state.run_folder = recorder.directory
            self.ppms_field_scan_status_var.set(
                f"{mode} scan not started: I off was pressed"
            )
            return
        self.state.run_recorder = recorder
        self.state.run_folder = recorder.directory
        if page_folder is not None and page_name is not None:
            self.ppms_last_run_place = (
                str(page_folder.get()).strip(),
                str(page_name.get()).strip(),
            )
        # The settings of a scan that starts are the last settings, in case
        # the program does not close normally (user, 2026-12-12).
        settings_error = self.save_ppms_last_settings()
        if settings_error and settings_error != getattr(self, "_ppms_settings_error_shown", None):
            self._ppms_settings_error_shown = settings_error
            self._show_later(
                lambda: messagebox.showwarning(
                    "PPMS settings not saved",
                    f"{settings_error}\n\nThe scan goes on; the boxes will not be "
                    "filled in from this scan next time.",
                    parent=self.root,
                )
            )
        self.shell.thread_log(
            f"PPMS {mode} scan; run folder: {recorder.directory} ({ppms_run_files_text(recorder)})"
        )
        self.shell.thread_log(f"PPMS {mode} scan: each reading waits {settle_text}")
        if frequencies:
            self.shell.thread_log(
                f"PPMS {mode} scan: {frequency_text}"
                + (
                    ", the whole current sweep at each"
                    if mode == "Frequency+Current"
                    else ""
                )
            )
        if field_outer:
            self.shell.thread_log(
                f"PPMS {mode} scan: {len(sequence)} outer fields, {sequence[0][3]:g} to {sequence[-1][3]:g} Oe at {rate_oe_s:g} Oe/s, the whole angle sweep at each"
            )

        self.state.scan_settle_logged = settle_s
        self.state.scan_running = True
        self.state.scan_preserve_on_stop = False
        self.state.scan_outputs = None
        self.state.scan_field_note = ""
        self.state.scan_stop_button = ""
        after = getattr(self, "ppms_after_scan_var", None)
        if after is not None:
            self.state.zero_persist_pending = bool(after.get())
        else:
            self.state.zero_persist_pending = False
            self.ppms_zero_persist_button.configure(
                text="0 Oe + 300 K after scan"
            )
        self.state.active_scan_mode = mode
        self.ppms_plot_addresses = dict(zip(active_lockins, addresses))
        self.ppms_plot_axis = PPMS_SCAN_PLOT_AXES[mode]
        self.ppms_plot_angle_range = (
            (min(nested["angle"]), max(nested["angle"]))
            if self.ppms_plot_axis == "angle"
            else None
        )
        self.state.scan_rows = []
        self._redraw_ppms_transport_plot()
        self.state.scan_started_at = time.monotonic()
        self.state.scan_total = total
        self.ppms_field_scan_progress.configure(maximum=max(1, total), value=0)
        if hasattr(self, "ppms_scan_count_var"):
            self.ppms_scan_count_var.set(f"0 / {total}")
        self.ppms_field_scan_eta_var.set(f"Remaining: about {estimate_text}")
        self.ppms_field_scan_status_var.set(
            f"{mode} scan: "
            + (f"{frequency_text}; " if frequencies else "")
            + (
                f"{len(sequence)} fields x {len(nested['angle'])} angles; "
                if field_outer
                else ""
            )
            + f"{total} points, settle {ppms_settle_status_text(settle_s)} s; "
            f"estimated about {estimate_text}"
        )
        self.ppms_transport_status_var.set(
            "Transport acquisition: configuring the 6221 and the connected SR830…"
        )
        self._update_ppms_control_ui()

        request = ScanRequest(
            mode=mode,
            sequence=sequence,
            rate_oe_s=rate_oe_s,
            stable_s=stable_s,
            approach_code=approach,
            transport_settings=transport_settings,
            total_points=total,
            sr830_tc_code=sr830_tc_code,
            zurich_enabled=zurich_enabled,
            zurich_harmonic=zurich_harmonic,
            zurich_reference=zurich_reference,
            zurich_tau=zurich_tau,
        )
        if self._preview_config() is not None:
            self.state.scan_running = False
            self.runner.close_run(
                "preview_disabled", sink=self, error="", points_saved=0
            )
            self.ppms_field_scan_status_var.set(
                "Preview mode: live scan execution is disabled"
            )
            self.ppms_transport_status_var.set(
                "Preview mode: parameters and dialogs verified (no hardware scan)"
            )
            self._update_ppms_control_ui()
            messagebox.showinfo(
                "Preview mode",
                "Live scan execution is disabled in isolated preview mode.\n\n"
                "Parameters and start dialogs were exercised without touching instruments.",
                parent=self.root,
            )
            return
        try:
            self.state.submit_scan(self.runner.run, request, self)
        except Exception as error:
            self.state.scan_running = False
            self.runner.close_run(
                "not_started", sink=self, error=str(error), points_saved=0
            )
            self._update_ppms_control_ui()
            messagebox.showerror(
                "PPMS scan not started", str(error), parent=self.root
            )
            return

    def stop_ppms_field_scan(self) -> None:
        if not self.state.scan_running:
            return
        self.state.scan_preserve_on_stop = True
        if not self.state.scan_stop_button:
            self.state.scan_stop_button = "Stop"
        self.state.scan_stop_event.set()
        if self.state.run_recorder is not None:
            self.state.run_recorder.event("stop_requested", button="Stop")
        mode = self.state.active_scan_mode
        self.ppms_field_scan_status_var.set(
            f"Stopping the {mode} scan: saved points kept, 6221 zeroed next; T, field and angle kept…"
        )
        self.ppms_field_scan_stop_button.configure(state="disabled")

    def _queue_ppms_zero_persist(self) -> None:
        after = getattr(self, "ppms_after_scan_var", None)
        if after is not None:
            # The checkbox: ticked before a scan it is taken at Start;
            # changed during a scan it queues or cancels at once.
            wanted = bool(after.get())
            if not self.state.scan_running:
                return
            self.state.zero_persist_pending = wanted
            self.ppms_field_scan_status_var.set(
                "Queued: after a normal finish, outputs off, 0 Oe Persistent, then 300 K."
                if wanted
                else "Zero field + 300 K after this scan: cancelled"
            )
            return
        if not self.state.scan_running:
            return
        if self.state.zero_persist_pending:
            self.state.zero_persist_pending = False
            self.ppms_zero_persist_button.configure(
                text="0 Oe + 300 K after scan"
            )
            self.ppms_field_scan_status_var.set(
                "Zero field + 300 K after this scan: cancelled"
            )
            return
        self.state.zero_persist_pending = True
        self.ppms_zero_persist_button.configure(text="Queued: 0 Oe + 300 K")
        self.ppms_field_scan_status_var.set(
            "Queued: after a normal finish, outputs off, 0 Oe Persistent, then 300 K. Click again to cancel."
        )

    def save_ppms_field_scan_csv(self) -> None:
        if not self.state.scan_rows:
            return
        folder = self.state.run_folder
        where = (
            {"initialdir": str(folder)}
            if folder is not None and Path(folder).is_dir()
            else {}
        )
        selected = filedialog.asksaveasfilename(
            parent=self.root,
            title="Save PPMS scan CSV as",
            defaultextension=".csv",
            filetypes=(("CSV", "*.csv"),),
            initialfile=(f"{Path(folder).name}_copy.csv" if where
                         else time.strftime("PPMS_field_scan_%Y%m%d_%H%M%S.csv")),
            **where,
        )
        if not selected:
            return
        fieldnames = list(self.state.scan_rows[0].keys())
        try:
            with open(selected, "w", newline="", encoding="utf-8-sig") as handle:
                writer = csv.DictWriter(handle, fieldnames=fieldnames)
                writer.writeheader()
                writer.writerows(self.state.scan_rows)
        except OSError as error:
            messagebox.showerror("Save PPMS CSV", str(error), parent=self.root)
            return
        self.ppms_field_scan_status_var.set(f"Saved: {selected}")

    # --- ScanEventSink implementation ---

    def on_status(self, text: str) -> None:
        if not self.shell.closing:
            self.ppms_field_scan_status_var.set(text)

    def on_transport_status(self, text: str) -> None:
        if not self.shell.closing:
            self.ppms_transport_status_var.set(text)

    def on_eta(self, text: str) -> None:
        if not self.shell.closing:
            self.ppms_field_scan_eta_var.set(text)

    def on_progress(self, value: int) -> None:
        if not self.shell.closing:
            self.ppms_field_scan_progress.configure(value=value)
            if hasattr(self, "ppms_scan_count_var"):
                self.ppms_scan_count_var.set(f"{value} / {self.state.scan_total}")

    def on_environment_readback(self, data: dict[str, object]) -> None:
        if not self.shell.closing:
            self._apply_ppms_environment_readback(data)

    def on_motor_readback(self, data: dict[str, object]) -> None:
        self._ppms_publish_motor_readback(data)

    def on_persistent_follow_up_ended(self, owner: str) -> None:
        if not self.shell.closing:
            self._end_ppms_persistent_follow_up(owner)

    def on_sr830_range(
        self,
        key: str,
        label: str,
        status: int,
        action: str,
        range_index: int | None,
    ) -> None:
        if self.shell.closing:
            return
        range_text = "Autorange " + format_sr830_full_scale(range_index)
        if key in self.ppms_sr830_range_vars:
            self.ppms_sr830_range_vars[key].set(range_text)
        if key in self.ppms_sr830_status_vars:
            self.ppms_sr830_status_vars[key].set(label)
        self.shell._set_connection_indicator(
            f"ppms_ref_{key}",
            not bool(status & 15) and not action,
            fault=bool(status & 7),
        )

    def on_zurich_sample(self, sample: dict[str, object]) -> None:
        if not self.shell.closing and not self.state.closed:
            self._display_zurich_sample(sample)

    def on_zurich_autorange(self, action_text: str) -> None:
        if not self.shell.closing and not self.state.closed:
            self.zurich_status.set(
                f"Autorange; waiting to settle: {action_text}"
            )
            self.shell._set_connection_indicator("zurich_reference", False)

    def on_compliance_trip(self) -> None:
        if not self.shell.closing:
            self.ppms_current_live_var.set(
                "⚠ Compliance hit! Scan stopped, turning output off"
            )

    def on_outputs_zeroed(self, results: dict[str, str]) -> None:
        if self.shell.closing:
            return
        outcome = results.get("6221", "")
        if outcome == "zeroed":
            self.ppms_transport_status_var.set(
                "Transport acquisition: 6221 output OFF (read back)"
            )
            self.ppms_current_live_var.set("OFF / 0 mA")
        elif outcome != "not connected":
            self.ppms_transport_status_var.set(
                f"Transport acquisition: 6221 {outcome[:120]}; switch it off"
            )

    def on_point_recorded(
        self,
        data: dict[str, object],
        progress: int,
        remaining_s: float,
        sample: dict[str, object],
    ) -> None:
        if self.shell.closing:
            return
        self._apply_ppms_environment_readback(data)
        self.ppms_field_scan_progress.configure(value=progress)
        if hasattr(self, "ppms_scan_count_var"):
            self.ppms_scan_count_var.set(f"{progress} / {self.state.scan_total}")
        self.ppms_field_scan_eta_var.set(
            f"Remaining: {format_scan_duration(remaining_s)}"
        )
        self.ppms_field_scan_status_var.set(
            f"CSV saved {progress}/{self.state.scan_total}; remaining {format_scan_duration(remaining_s)}"
        )
        addresses = sorted(
            {
                match.group(1)
                for name in sample
                if (match := re.fullmatch(r"sr830_(8|9|10)_r_v", str(name)))
            },
            key=int,
        )
        warning = ""
        if not all(
            bool(sample[f"sr830_{address}_reference_valid"])
            for address in addresses
        ):
            warning = "; reference WARNING"
        self.ppms_transport_status_var.set(
            "; ".join(
                f"#{address} "
                + (
                    "LOCK"
                    if sample[f"sr830_{address}_reference_valid"]
                    else "WARNING"
                )
                for address in addresses
            )
            + warning
        )
        self._redraw_ppms_transport_plot()

    def on_zero_persist_button_reset(self) -> None:
        if self.shell.closing:
            return
        after = getattr(self, "ppms_after_scan_var", None)
        if after is not None:
            after.set(False)
            return
        self.ppms_zero_persist_button.configure(text="0 Oe + 300 K after scan")

    def capture_plot_snapshots(self, recorder, points: int) -> None:
        if recorder is None or recorder.closed:
            return
        if points <= 0:
            try:
                recorder.event(
                    "plot_snapshots",
                    saved=False,
                    status="skipped",
                    reason="no_points",
                    files=[],
                    error="",
                )
            except Exception:
                pass
            return
        if self.shell.closing or self.state.closed:
            try:
                recorder.event(
                    "plot_snapshots",
                    saved=False,
                    status="skipped",
                    reason="closing",
                    files=[],
                    error="",
                )
            except Exception:
                pass
            return
        done = threading.Event()
        lock = threading.Lock()
        state = {"started": False, "abandoned": False, "recorded": False}
        panel = self

        def is_abandoned() -> bool:
            with lock:
                return (
                    state["abandoned"]
                    or recorder is not panel.state.run_recorder
                    or recorder.closed
                    or panel.shell.closing
                    or panel.state.closed
                )

        class _SnapshotRecorderGate:
            @property
            def closed(self) -> bool:
                return recorder.closed

            @property
            def directory(self):
                return recorder.directory

            @property
            def label(self):
                return recorder.label

            def event(self, name: str, /, **details) -> bool:
                with lock:
                    if (
                        state["abandoned"]
                        or state["recorded"]
                        or recorder is not panel.state.run_recorder
                        or recorder.closed
                    ):
                        return False
                    written = recorder.event(name, **details)
                    if written:
                        state["recorded"] = True
                    return written

        def capture() -> None:
            try:
                with lock:
                    if (
                        state["abandoned"]
                        or state["recorded"]
                        or recorder is not self.state.run_recorder
                        or recorder.closed
                        or self.shell.closing
                        or self.state.closed
                    ):
                        return
                    state["started"] = True
                try:
                    save_scan_plot_snapshots(
                        self.root,
                        _SnapshotRecorderGate(),
                        (("plots", self.ppms_plot_frame),),
                        points=points,
                        redraw=self._redraw_ppms_transport_plot,
                        closing=self.shell.closing,
                        log_fn=self.shell.thread_log,
                        aborted=is_abandoned,
                    )
                except Exception as error:
                    with lock:
                        if (
                            not state["abandoned"]
                            and not state["recorded"]
                            and recorder is self.state.run_recorder
                            and not recorder.closed
                        ):
                            try:
                                if recorder.event(
                                    "plot_snapshots",
                                    saved=False,
                                    status="failed",
                                    files=[],
                                    error=str(error),
                                ):
                                    state["recorded"] = True
                            except Exception:
                                pass
            finally:
                done.set()

        self.shell.post_ui(capture)
        if not done.wait(timeout=2.0):
            with lock:
                state["abandoned"] = True
                should_record = (
                    not state["recorded"]
                    and recorder is self.state.run_recorder
                    and not recorder.closed
                )
                if should_record:
                    state["recorded"] = True
            if should_record:
                try:
                    recorder.event(
                        "plot_snapshots",
                        saved=False,
                        status="timed_out",
                        files=[],
                        error="plot snapshot timed out waiting for UI thread",
                    )
                except Exception:
                    pass
        else:
            with lock:
                should_record = (
                    not state["recorded"]
                    and recorder is self.state.run_recorder
                    and not recorder.closed
                )
                if should_record:
                    state["recorded"] = True
            if should_record:
                reason = (
                    "closing"
                    if (self.shell.closing or self.state.closed)
                    else "ui_unavailable"
                )
                try:
                    recorder.event(
                        "plot_snapshots",
                        saved=False,
                        status="skipped",
                        reason=reason,
                        files=[],
                        error="",
                    )
                except Exception:
                    pass

    def on_scan_finished(
        self,
        *,
        mode: str,
        outcome: str,
        status: str,
        results: dict[str, str] | None,
        outputs_confirmed: bool,
        field_note: str,
        error: BaseException | None,
        problems: list[str],
    ) -> None:
        self._update_ppms_control_ui()
        self.ppms_field_scan_status_var.set(status)
        self.ppms_field_scan_eta_var.set(
            "Remaining: 00:00" if outcome == "completed" else "Remaining: --"
        )
        if self.shell.closing:
            return
        label = f"PPMS {mode} scan"
        zeroing = (
            f"At the end: 6221 {results['6221']}"
            if results and "6221" in results
            else "At the end: the 6221 was not confirmed zeroed"
        )
        if field_note and field_note not in str(error or ""):
            zeroing += f"; {field_note}"
        if outcome == "error":
            text = f"{error}\n\n{zeroing}"
            if not outputs_confirmed:
                text += "\n\nCHECK IT: the 6221 was not confirmed at zero."
            self._show_error_later(label, text)
        elif not outputs_confirmed:
            text = f"The scan {outcome}, but the 6221 was not confirmed at zero: CHECK IT.\n\n{zeroing}"
            self._show_error_later("PPMS outputs", text)
        elif self.state.field_ownership.release_state == "release_failed":
            self._show_error_later(
                label,
                f"Scan data was saved, but PPMS Persistent release was not confirmed.\n\n{zeroing}",
            )
        if problems:
            text = f"The run log was not closed cleanly: {'; '.join(problems)}\n\nThe live CSV keeps every saved point."
            self._show_error_later("PPMS run log", text)

    def _show_later(self, show) -> None:
        """Open a window from the Tk event loop, not inside the UI queue, so
        live readbacks, safety warnings and the log keep running behind it."""
        try:
            self.root.after(0, show)
        except (tk.TclError, AttributeError):
            pass

    def _show_error_later(self, title: str, text: str) -> None:
        self._show_later(lambda: messagebox.showerror(title, text, parent=self.root))

    # --- Plot layout & rendering ---

    def _ppms2_measured_orders(self) -> dict[int, list[str]]:
        orders: dict[int, list[str]] = {}
        for key in self._ppms_sr830_keys():
            variable = self.ppms_lockin_selection.get(key)
            if variable is None or not variable.get():
                continue
            for order in self._ppms_harmonic_orders(key):
                if order in PPMS_HARMONIC_ORDERS and key not in orders.setdefault(
                    order, []
                ):
                    orders[order].append(key)
        zurich = self.ppms_lockin_selection.get("zurich")
        if zurich is not None and zurich.get():
            mode = str(self.zurich_harmonic.get())
            for order in PPMS_ZURICH_MODE_ORDERS.get(mode, (1,)):
                orders.setdefault(order, []).append("zurich")
        return orders

    def _refresh_ppms2_plot_layout(self) -> None:
        frames = getattr(self, "ppms_harmonic_plot_frames", None)
        if not frames:
            return
        for frame in list(self.ppms_transport_plot_frames.values()) + list(
            self.zurich_plot_frames.values()
        ):
            frame.grid_remove()
        orders = self._ppms2_measured_orders()
        last_visible = max(
            (order for order in PPMS_HARMONIC_ORDERS if orders.get(order)),
            default=None,
        )
        for (order, _channel), canvas in self.ppms_harmonic_canvases.items():
            canvas.ppms_hide_x_labels = order != last_visible
        try:
            row_count = int(self.ppms_plot_frame.grid_size()[1])
        except (TypeError, ValueError, AttributeError, tk.TclError):
            row_count = 0
        for row in range(max(row_count, len(PPMS_HARMONIC_ORDERS) + 3)):
            self.ppms_plot_frame.rowconfigure(
                row, weight=0, minsize=0, uniform=""
            )
        row = 0
        for order in PPMS_HARMONIC_ORDERS:
            meters = orders.get(order, [])
            names = ", ".join(
                PPMS_SR830_LABELS.get(key, "Zurich") for key in meters
            )
            for column, channel in enumerate(("x", "y", "theta")):
                frame = frames[(order, channel)]
                if not meters:
                    frame.grid_remove()
                    continue
                frame.configure(
                    text=f"{PPMS_HARMONIC_LABELS[order]} {'θ' if channel == 'theta' else channel.upper()} · {names}"
                )
                frame.grid(row=row, column=column, sticky="nsew", padx=self._ppms_px(5), pady=self._ppms_px(5))
            if meters:
                self.ppms_plot_frame.rowconfigure(
                    row, weight=1, uniform="ppms_plot_rows"
                )
                row += 1
        for column in range(3):
            self.ppms_plot_frame.columnconfigure(
                column, weight=1, uniform="ppms_plots"
            )
        self._redraw_ppms_transport_plot()

    def _request_plot_redraw(self) -> None:
        if self.ppms_plot_redraw_queued:
            return
        self.ppms_plot_redraw_queued = True

        def run() -> None:
            self.ppms_plot_redraw_queued = False
            if self.shell.closing or self.state.closed:
                return
            self._redraw_ppms_transport_plot()

        try:
            self.root.after_idle(run)
        except (tk.TclError, AttributeError, RuntimeError):
            self.ppms_plot_redraw_queued = False
            self._redraw_ppms_transport_plot()

    def _ppms2_meter_address(self, meter: str) -> int | None:
        address = self.ppms_plot_addresses.get(meter)
        if address is None:
            try:
                address = ppms_sr830_address(
                    self.state.ppms_instrument_controllers[meter].resource_name
                )
            except (ValueError, AttributeError, KeyError):
                return None
        return address

    def _ppms2_prefix_resolver(self, meter: str, order: int):
        order_text = str(order)
        if meter != "zurich":
            address = self._ppms2_meter_address(meter)
            if address is None:
                return lambda row: None
            harmonic_key, prefix = f"sr830_{address}_harmonic", f"sr830_{address}_"
            return (
                lambda row: prefix
                if str(row.get(harmonic_key)) == order_text
                else None
            )
        demods = tuple(
            (
                f"zurich_demod{index}_harmonic",
                f"zurich_demod{index}_input",
                f"zurich_demod{index}_",
            )
            for index in range(1, 5)
        )
        default_mode = str(self.zurich_harmonic.get())
        order_prefix = f"zurich_demod{order}_"

        def resolve(row):
            for harmonic_key, input_key, prefix in demods:
                if (
                    str(row.get(harmonic_key)) == order_text
                    and str(row.get(input_key)) == "0"
                ):
                    return prefix
            mode = row.get("zurich_harmonic")
            mode = default_mode if mode is None else str(mode)
            if "+" in mode and order in PPMS_ZURICH_MODE_ORDERS.get(mode, ()):
                return order_prefix
            return "zurich_" if mode == order_text else None

        return resolve

    def _ppms_temperature_plot_colors(self, base: str, temperatures: dict):
        if self.state.active_scan_mode in ("Frequency+Current", "Angle+Field"):
            valid = {
                key: float(value)
                for key, value in temperatures.items()
                if isinstance(value, (int, float)) and math.isfinite(value)
            }
            ordered = sorted(set(valid.values()))
            rank = {value: index for index, value in enumerate(ordered)}
            span = len(ordered) - 1
            return {
                key: shade_color(base, rank[value] / span if span else 0.5)
                for key, value in valid.items()
            }
        if self.state.active_scan_mode not in (
            "Field+Temperature",
            "Angle+Temperature",
            "Current+Temperature",
        ):
            return {}
        valid = {
            k: float(v)
            for k, v in temperatures.items()
            if isinstance(v, (int, float)) and math.isfinite(v)
        }
        if not valid:
            return {}
        limits = list(valid.values())
        try:
            limits.extend(
                float(v.get()) for v in self.ppms_temperature_scan_range[:2]
            )
        except (AttributeError, TypeError, ValueError):
            pass
        limits = [v for v in limits if math.isfinite(v)]
        low, high = min(limits), max(limits)
        rgb = [int(base[i : i + 2], 16) for i in (1, 3, 5)]
        colors = {}
        for key, temperature in valid.items():
            fraction = (temperature - low) / (high - low) if high > low else 0.5
            light = 0.55 * (1 - fraction)
            dark = 0.25 * fraction
            values = [round((c + (255 - c) * light) * (1 - dark)) for c in rgb]
            colors[key] = "#" + "".join(f"{v:02x}" for v in values)
        return colors

    def _redraw_ppms_transport_plot(self) -> None:
        canvases = getattr(self, "ppms_harmonic_canvases", None)
        if not canvases:
            return
        axis = self.ppms_plot_axis
        x_key, x_label = {
            "field": ("measured_field_oe", "Measured magnetic field (Oe)"),
            "angle": ("measured_angle_deg", "Measured angle (°)"),
            "temperature": ("temperature_k", "Measured temperature (K)"),
            "current": ("6221_current_rms_ma", "Applied AC current (mA RMS)"),
            "frequency": ("6221_frequency_hz", "Frequency (Hz)"),
        }[axis]
        rows = self.state.scan_rows
        max_x = max(
            (
                abs(float(r[x_key]))
                for r in rows
                if isinstance(r.get(x_key), (int, float)) and math.isfinite(r[x_key])
            ),
            default=0.0,
        )
        # The field axis is in Oe like the field boxes (user, 2026-12-12: one
        # unit for inputs and plots).
        scale = 1.0
        x_extent = max_x * scale if axis == "field" else None
        orders = self._ppms2_measured_orders()
        by_frequency = self.state.active_scan_mode == "Frequency+Current"
        by_field = self.state.active_scan_mode == "Angle+Field"
        by_order: dict[int, list[tuple[str, tk.Canvas]]] = {}
        for (order, channel), canvas in canvases.items():
            by_order.setdefault(order, []).append((channel, canvas))
        prepared = []
        for row in rows:
            x_value = row.get(x_key)
            if not isinstance(x_value, (int, float)) or not math.isfinite(x_value):
                continue
            group = (
                f"A{row.get('angle_index', 1)}"
                if axis == "temperature"
                else f"T{row.get('temperature_index', 1)} ({row.get('target_temperature_k', '')} K)"
            )
            temperature = row.get("target_temperature_k")
            if by_frequency:
                freq = row.get("6221_frequency_hz")
                group = f"{freq:g} Hz" if isinstance(freq, (int, float)) else "? Hz"
                temperature = freq
            elif by_field:
                fld = row.get("target_field_oe")
                shown = f"{fld:g} Oe" if isinstance(fld, (int, float)) else "? Oe"
                group = f"H{row.get('outer_field_index', 1)} ({shown})"
                temperature = fld
            short = group.split("(", 1)[-1].rstrip(")") if "(" in group else group
            if int(row.get("loop", 1) or 1) > 1:
                short += f" L{row.get('loop', 1)}"
            prepared.append(
                (row, f"{group} L{row.get('loop', 1)}", temperature, float(x_value) * scale, short)
            )
        # A legend of the outer values (temperatures, fields, frequencies) on
        # the X plots once a scan has more than one (user, 2026-12-12).
        outer_groups = {item[1].rsplit(" L", 1)[0] for item in prepared}
        with_legend = len(outer_groups) > 1
        for order, targets in by_order.items():
            columns = tuple(
                (channel, "theta_deg" if channel == "theta" else f"{channel}_v")
                for channel, _ in targets
            )
            series = {channel: {} for channel, _ in targets}
            colors = {channel: {} for channel, _ in targets}
            labels = {channel: {} for channel, _ in targets}
            markers = {channel: {} for channel, _ in targets}
            for meter in orders.get(order, []):
                meter_label = PPMS_SR830_LABELS.get(meter, "Zurich")
                base_color = PPMS_METER_COLORS.get(meter, "#666666")
                temperatures = {channel: {} for channel, _ in targets}
                resolve_prefix = self._ppms2_prefix_resolver(meter, order)
                short_names = {}
                for row, tail, temperature, point_x, short in prepared:
                    prefix = resolve_prefix(row)
                    if prefix is None:
                        continue
                    name = f"{meter_label} {tail}"
                    short_names[name] = (
                        f"{meter_label} {short}" if len(orders.get(order, [])) > 1 else short
                    )
                    for channel, suffix in columns:
                        value = row.get(prefix + suffix)
                        if not isinstance(value, (int, float)) or not math.isfinite(
                            value
                        ):
                            continue
                        temperatures[channel][name] = temperature
                        series[channel].setdefault(name, []).append((point_x, value))
                for channel, _ in targets:
                    shaded = self._ppms_temperature_plot_colors(
                        base_color, temperatures[channel]
                    )
                    for name in temperatures[channel]:
                        colors[channel][name] = shaded.get(name, base_color)
                        labels[channel][name] = (
                            short_names.get(name, name) if with_legend else name
                        )
                        if meter == "zurich":
                            markers[channel][name] = "open_circle"
            for channel, canvas in targets:
                draw_nonlocal_series(
                    canvas,
                    series[channel],
                    x_label,
                    "Phase θ (°)" if channel == "theta" else f"{channel.upper()} voltage",
                    "Waiting for scan data",
                    markers=True,
                    auto_voltage_unit=channel != "theta",
                    symmetric_x_extent=x_extent,
                    show_legend=with_legend and channel == "x",
                    angle_x_range=self.ppms_plot_angle_range
                    if axis == "angle"
                    else None,
                    series_colors=colors[channel],
                    series_labels=labels[channel],
                    series_markers=markers[channel],
                )

    def safe_close_ppms(
        self, *, disconnect_on_unconfirmed_persistent: bool = True
    ) -> None:
        if self.ppms_poll_after_id is not None:
            try:
                self.root.after_cancel(self.ppms_poll_after_id)
            except (AttributeError, tk.TclError):
                pass
            self.ppms_poll_after_id = None
        if self.zurich_after_id is not None:
            try:
                self.root.after_cancel(self.zurich_after_id)
            except (AttributeError, tk.TclError):
                pass
            self.zurich_after_id = None

        def field_rate() -> float:
            rate = float(self.ppms_field_rate_var.get())
            return rate

        def field_approach() -> int:
            return self._ppms_field_approach_code(self.ppms_field_approach_var.get())

        self.state.safe_close(
            log_warning=self.shell.append_log,
            field_rate_fn=field_rate,
            field_approach_fn=field_approach,
            disconnect_on_unconfirmed_persistent=disconnect_on_unconfirmed_persistent,
        )


__all__ = [
    "PPMSPanelView",
    "PPMS_HELIUM_HISTORY_FILENAME",
    "PPMS_SR830_HARMONIC_ATTRS",
    "PPMS_SR830_RESOURCE_OPTIONS",
]

"""How long one window-size change takes in the real PPMS window, and what
runs during it (2026-12-12: the layout test times out on Windows only).

Prints, per size and mode, the seconds spent in each root.update() and how
many times each layout handler ran, so a loop (a handler that keeps firing)
shows as a count that keeps growing.  Diagnostic only: it asserts nothing.
"""

from __future__ import annotations

import collections
import cProfile
import io
import pstats
import faulthandler
import functools
import sys
import tempfile
import time
import tkinter as tk
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from transport.ppms import preview as preview_mod  # noqa: E402
from transport.ppms.app_shell import AppShell  # noqa: E402
from transport.ppms.ui.panel import PPMSPanelView  # noqa: E402

MODES = ("Field", "Temperature", "Field+Temperature", "Current+Temperature",
         "Frequency+Current", "Angle+Field")
SIZES = ((1700, 1000), (1300, 950), (1000, 900), (800, 900))
WATCHED = (
    "_ppms_page_changed", "_ppms_relayout", "_fit_ppms_left_column",
    "_arrange_ppms_connections", "_request_plot_redraw",
    "_redraw_ppms_transport_plot", "_refresh_ppms2_plot_layout",
    "_update_ppms_control_ui", "_refresh_ppms_instruments_bar",
)
calls: collections.Counter = collections.Counter()
spent: collections.Counter = collections.Counter()


def _count(name, method):
    @functools.wraps(method)
    def wrapper(*args, **kwargs):
        calls[name] += 1
        start = time.perf_counter()
        try:
            return method(*args, **kwargs)
        finally:
            spent[name] += time.perf_counter() - start
    return wrapper


for _name in WATCHED:
    if hasattr(PPMSPanelView, _name):
        setattr(PPMSPanelView, _name, _count(_name, getattr(PPMSPanelView, _name)))


QUICK = "--quick" in sys.argv


def main() -> int:
    faulthandler.dump_traceback_later(600, exit=True)
    sizes = ((1700, 1000), (1000, 900)) if QUICK else SIZES
    states = (False,) if QUICK else (False, True)
    print(f"program: {Path(__file__).resolve().parents[2]}", flush=True)
    configure = collections.Counter()
    with tempfile.TemporaryDirectory() as tmpdir:
        config = preview_mod.PreviewConfig(
            scratch_dir=Path(tmpdir) / "scratch",
            source_revision="timing",
            mock_connected=False,
        )
        root = tk.Tk()
        app = AppShell(root, preview_config=config)
        root.bind_all(
            "<Configure>",
            lambda event: configure.__setitem__(
                event.widget.winfo_class() if hasattr(event.widget, "winfo_class") else "?",
                configure[event.widget.winfo_class() if hasattr(event.widget, "winfo_class") else "?"] + 1,
            ),
            add="+",
        )
        panel = app.ppms_panel
        start = time.perf_counter()
        root.update()
        print(f"first update {time.perf_counter() - start:.2f}s", flush=True)
        for connected in states:
            preview_mod.apply_preview_mock_connection(app, connected)
            for width, height in sizes:
                for mode in MODES:
                    calls.clear()
                    spent.clear()
                    configure.clear()
                    if mode == MODES[0]:
                        root.geometry(f"{width}x{height}")
                    panel.ppms_simple_mode.set(mode)
                    panel.ppms_scan_mode_combo.event_generate("<<ComboboxSelected>>")
                    times = []
                    profile = cProfile.Profile()
                    for index in range(3):
                        start = time.perf_counter()
                        if index == 0:
                            profile.enable()
                        root.update()
                        if index == 0:
                            profile.disable()
                        times.append(time.perf_counter() - start)
                    top = ", ".join(f"{k}={v}/{spent[k]:.2f}s" for k, v in calls.most_common())
                    conf = ", ".join(f"{k}={v}" for k, v in configure.most_common(5))
                    print(
                        f"{width}x{height} {mode} connected={connected}: "
                        f"updates {[round(t, 2) for t in times]} | {top} | Configure {conf}",
                        flush=True,
                    )
                    if times[0] > 0.5 and not connected and not QUICK:
                        text = io.StringIO()
                        stats = pstats.Stats(profile, stream=text)
                        stats.sort_stats("tottime").print_stats(8)
                        stats.sort_stats("cumulative").print_stats(12)
                        lines = [line for line in text.getvalue().splitlines()
                                 if line.strip() and ("{" in line or ".py" in line)]
                        print("    " + "\n    ".join(lines), flush=True)
        root.destroy()
    return 0


if __name__ == "__main__":
    sys.exit(main())

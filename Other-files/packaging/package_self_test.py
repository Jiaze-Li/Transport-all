"""The built Transport_PPMS.exe checks its own contents.

PyInstaller runs this file inside the .exe just before Transport_PPMS.py
(Transport_PPMS.spec lists it first).  It does nothing unless the .exe is
started with --package-self-test.  Then it imports, from inside the .exe,
every library the program uses and the transport package, loads the .NET
runtime (pythonnet), writes the result to
Transport_PPMS_package_self_test.txt beside the .exe, and exits with 0 when
everything loaded, else 1, without opening the program.  It opens no
instrument, port or VISA session.

GitHub Actions runs it after every build; on a PC, in a terminal:
    Transport_PPMS.exe --package-self-test

The same file also takes --ui-shots (below), for pictures of the real window.
"""

import sys

if "--package-self-test" in sys.argv:
    import importlib
    import os
    import traceback
    from pathlib import Path

    def _imported(*names):
        modules = [importlib.import_module(name) for name in names]
        return getattr(modules[0], "__version__", "imported")

    def _tcl():
        import tkinter

        return "Tcl " + tkinter.Tcl().eval("info patchlevel")

    def _dotnet():
        import clr  # noqa: F401  (pythonnet: starts the .NET runtime)
        import System

        return f".NET {System.Environment.Version}"

    def _application():
        module = importlib.import_module("transport.ppms.app")
        return f"version {module.APP_VERSION}, shell {module.AppShell.__name__}, panel {module.PPMSPanelView.__name__}"

    checks = (
        ("Tcl/Tk", _tcl),
        ("numpy", lambda: _imported("numpy")),
        ("Pillow", lambda: _imported("PIL", "PIL.Image", "PIL.ImageGrab")),
        ("PyVISA", lambda: _imported("pyvisa", "pyvisa.ctwrapper")),
        ("zhinst.core", lambda: _imported("zhinst.core")),
        ("zhinst.utils", lambda: _imported("zhinst.utils")),
        ("pythonnet", _dotnet),
        ("pywin32", lambda: _imported("win32com.client", "pythoncom", "pywintypes")),
        ("MultiPyVu", lambda: _imported("MultiPyVu")),
        ("transport package", lambda: _imported(
            "transport.core.scan_sequences", "transport.core.scan_recording", "transport.core.scan_lifecycle",
            "transport.common.harmonics", "transport.common.settling", "transport.common.validation",
            "transport.ppms.protocol", "transport.ppms.controllers.multivu")),
        ("PPMS application", _application),
    )
    lines = [f"Transport_PPMS package self-test: {sys.executable}"]
    passed = True
    for name, check in checks:
        try:
            lines.append(f"OK    {name}: {check()}")
        except BaseException as error:
            passed = False
            lines.append(f"FAIL  {name}: {type(error).__name__}: {error}")
            lines.append(traceback.format_exc())
    lines.append("RESULT: PASS" if passed else "RESULT: FAIL")
    try:
        Path(sys.executable).with_name("Transport_PPMS_package_self_test.txt").write_text(
            "\n".join(lines) + "\n", encoding="utf-8")
    finally:
        # Leave at once: the program itself must not start.
        os._exit(0 if passed else 1)


# Pictures of the real window, for checking the layout on GitHub Actions
# (user, 2026-12-12):
#     Transport_PPMS.exe --ui-shots <folder>
# opens the program as usual, with no instrument connected and nothing sent
# to one, shows four states one after another (idle, Connections open,
# Field+Temperature, After scan on, made-up example readings), saves a picture of the screen for each
# into <folder> (beside the .exe when not given) and closes the program.
if "--ui-shots" in sys.argv:
    import os
    import traceback
    from pathlib import Path

    _at = sys.argv.index("--ui-shots")
    _folder = Path(sys.argv[_at + 1]) if len(sys.argv) > _at + 1 else Path(sys.executable).parent / "ui-shots"
    _folder.mkdir(parents=True, exist_ok=True)
    _notes = []

    # --ui-shots-125 aware|virtual: the same pictures as on a 1920x1080
    # screen at 125 % scaling, which the runner's screen cannot be set to.
    # "aware": the program sees 1920x1080 and draws its type 1.25 times as
    # large (a program that tells Windows it handles scaling itself).
    # "virtual": the program sees a 1536x864 screen and Windows enlarges
    # the whole window 1.25 times (a program that does not).
    _scaled = None
    if "--ui-shots-125" in sys.argv:
        _at125 = sys.argv.index("--ui-shots-125")
        _scaled = sys.argv[_at125 + 1] if len(sys.argv) > _at125 + 1 else "virtual"

    def _dpi_awareness():
        try:
            import ctypes

            value = ctypes.c_int(-1)
            ctypes.windll.shcore.GetProcessDpiAwareness(None, ctypes.byref(value))
            names = {0: "not DPI aware (Windows enlarges it)", 1: "system DPI aware", 2: "per-monitor DPI aware"}
            return names.get(value.value, str(value.value))
        except Exception as error:
            return f"unknown ({error})"

    def _shots():
        import tkinter as tk

        from PIL import ImageGrab

        if _scaled == "virtual":
            # What Windows tells a program that is not DPI aware.
            tk.Misc.winfo_screenwidth = lambda self: 1536
            tk.Misc.winfo_screenheight = lambda self: 864

        from transport.ppms.app_shell import AppShell, maximize_main_window

        _notes.append(f"DPI awareness of this program: {_dpi_awareness()}")
        root = tk.Tk()
        if _scaled == "aware":
            root.tk.call("tk", "scaling", float(root.tk.call("tk", "scaling")) * 1.25)
        app = AppShell(root)
        panel = app.ppms_panel
        if _scaled == "virtual":
            # The work area of a 1536x864 screen with a 48 px taskbar,
            # the window's frame included.
            root.after_idle(lambda: root.geometry("1520x770+0+0"))
        else:
            root.after_idle(lambda: maximize_main_window(root))

        def settle(ms=1500):
            end = root.tk.call("clock", "milliseconds") + ms
            while root.tk.call("clock", "milliseconds") < end:
                root.update()

        def grab(name):
            settle()
            picture = ImageGrab.grab(all_screens=False)
            if _scaled == "virtual":
                # The 1536x864 the program drew, enlarged as Windows does.
                picture = picture.crop((0, 0, 1536, 864)).resize((1920, 1080))
            picture.save(_folder / f"{name}.png")
            _notes.append(f"{name}.png: window {root.winfo_width()}x{root.winfo_height()}, "
                          f"screen {root.winfo_screenwidth()}x{root.winfo_screenheight()}, "
                          f"tk scaling {float(root.tk.call('tk', 'scaling')):.3f}")

        def mode(name):
            panel.ppms_simple_mode.set(name)
            panel.ppms_scan_mode_combo.event_generate("<<ComboboxSelected>>")

        def example_readings():
            """Made-up readings and scan points, for this picture only: no
            instrument is attached, and nothing here is saved or sent."""
            import math

            panel.ppms_temperature_var.set("250.9 K")
            panel.ppms_temperature_status_var.set("Status: Stable")
            panel.ppms_field_var.set("-6000 Oe")
            panel.ppms_field_status_var.set("Status: StablePersistent")
            panel.ppms_current_live_var.set("ON 1.000 mA RMS / 317.3 Hz")
            panel.ppms_angle_live_var.set("45.00° / At target")
            panel.ppms_helium_live_var.set("72.30%")
            panel.ppms_pressure_live_var.set("4.2 Torr")
            panel.ppms_scan_count_var.set("12 / 42")
            panel.ppms_field_scan_eta_var.set("Remaining: about 18 min")
            panel.ppms_field_scan_progress.configure(maximum=42, value=12)
            rows = []
            addresses = {"830_a": 8, "830_b": 9, "830_c": 10}
            for index, temperature in enumerate((300.0, 280.0), start=1):
                points = 21 if index == 1 else 6
                for point in range(points):
                    field = -15000.0 + 1500.0 * point
                    row = {
                        "measured_field_oe": field,
                        "target_temperature_k": temperature,
                        "temperature_index": index,
                        "loop": 1,
                    }
                    shift = 0.15 * (index - 1)
                    for order, (meter, address) in enumerate(addresses.items(), start=1):
                        size = (2.0e-6, 4.0e-8, 1.5e-8)[order - 1] * (1.0 - shift)
                        shape = (
                            math.tanh(field / 3000.0)
                            if order != 2
                            else field / 15000.0 * math.exp(-(field / 9000.0) ** 2) * 2.0
                        )
                        x = size * shape + size * 0.05
                        y = 0.2 * size * math.cos(field / 7000.0)
                        prefix = f"sr830_{address}_"
                        row[prefix + "harmonic"] = order
                        row[prefix + "x_v"] = x
                        row[prefix + "y_v"] = y
                        row[prefix + "theta_deg"] = math.degrees(math.atan2(y, x))
                    rows.append(row)
            # As it looks once the PPMS is connected and Safe to control
            # is ticked on the Connections page.
            panel.ppms_manual_note_var.set("")
            panel.ppms_safety_wait_label.grid_remove()
            panel.ppms_safety_check.grid()
            panel.ppms_control_safety_var.set(True)
            panel.ppms_plot_addresses = dict(addresses)
            panel.state.scan_rows = rows
            panel.ppms_plot_axis = "field"
            try:
                panel._redraw_ppms_transport_plot()
            except Exception:
                _notes.append("example plot: " + traceback.format_exc())

        try:
            settle(6000)
            # The Measure page, then the Connections page (the first tab).
            panel.show_ppms_connections(False)
            grab("1_idle")
            panel.show_ppms_connections(True)
            grab("2_connections_open")
            panel.show_ppms_connections(False)
            mode("Field+Temperature")
            grab("3_field_temperature")
            panel.ppms_after_scan_var.set(True)
            grab("4_after_scan_on")
            panel.ppms_after_scan_var.set(False)
            example_readings()
            grab("5_example_readings")
            panel.show_ppms_connections(True)
            grab("6_connections_ticked")
        finally:
            app.safe_close_hardware()
            root.destroy()

    _code = 0
    try:
        _shots()
    except BaseException:
        _notes.append(traceback.format_exc())
        _code = 1
    (_folder / "ui_shots.txt").write_text("\n".join(_notes) + "\n", encoding="utf-8")
    os._exit(_code)

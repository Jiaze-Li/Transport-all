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
# Field+Temperature, After scan on), saves a picture of the screen for each
# into <folder> (beside the .exe when not given) and closes the program.
if "--ui-shots" in sys.argv:
    import os
    import traceback
    from pathlib import Path

    _at = sys.argv.index("--ui-shots")
    _folder = Path(sys.argv[_at + 1]) if len(sys.argv) > _at + 1 else Path(sys.executable).parent / "ui-shots"
    _folder.mkdir(parents=True, exist_ok=True)
    _notes = []

    def _shots():
        import tkinter as tk

        from PIL import ImageGrab

        from transport.ppms.app_shell import AppShell, maximize_main_window

        root = tk.Tk()
        app = AppShell(root)
        panel = app.ppms_panel
        root.after_idle(lambda: maximize_main_window(root))

        def settle(ms=1500):
            end = root.tk.call("clock", "milliseconds") + ms
            while root.tk.call("clock", "milliseconds") < end:
                root.update()

        def grab(name):
            settle()
            ImageGrab.grab(all_screens=False).save(_folder / f"{name}.png")
            _notes.append(f"{name}.png: window {root.winfo_width()}x{root.winfo_height()}, "
                          f"screen {root.winfo_screenwidth()}x{root.winfo_screenheight()}, "
                          f"tk scaling {float(root.tk.call('tk', 'scaling')):.3f}")

        def mode(name):
            panel.ppms_simple_mode.set(name)
            panel.ppms_scan_mode_combo.event_generate("<<ComboboxSelected>>")

        try:
            settle(6000)
            # Connections opens by itself when an instrument is not
            # connected; the first picture is the page without it.
            panel.show_ppms_connections(False)
            grab("1_idle")
            panel.show_ppms_connections(True)
            grab("2_connections_open")
            panel.show_ppms_connections(False)
            mode("Field+Temperature")
            grab("3_field_temperature")
            panel.ppms_after_scan_var.set(True)
            grab("4_after_scan_on")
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

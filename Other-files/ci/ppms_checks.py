"""Layout checks of the standalone PPMS application for the cloud test
machines, with screenshots of its pages.

Run on a GitHub runner, where Tk draws on a virtual display (Xvfb on Linux) or
the runner's own desktop (Windows), so nothing appears on anyone's screen.  It
never talks to instruments.

    python Other-files/ci/ppms_checks.py --shots DIR

For each emulated lab screen it builds the whole application at 96 DPI,
checks that the window is the PPMS program (its title, its two pages, the
PPMS panel and its controllers), and reports any widget that sticks out past
the page and any label, button or Zurich list entry whose text does not fit.
It saves a screenshot of each page at the lab PC's windows, the PPMS page
also with Field+Temperature chosen.

Exit status is 1 if the application does not build, a page is missing, or the
log shows an error from building the page.  Clipped widgets and cut text are
reported only, as for this page in the main program's checks.
"""
import argparse
import time
import sys
import tkinter as tk
import tkinter.font
import tkinter.ttk
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
SCREENS = (  # (screen width, height, window width or 0 for the program's own)
    (2560, 1440, 2000),  # the lab PC, window widened by hand
    (2560, 1440, 0),     # the lab PC, the program's default window
    (1920, 1080, 0),
    (1536, 864, 0),      # a 1920x1080 laptop at 125 % scaling, as a program
                         # that leaves the scaling to Windows sees it
    (1600, 1586, 0),
)
PAGES = ("Connections", "Measure", "Log")


def build(module, screen_w, screen_h, window_w):
    import transport.ppms.app_shell as shell_module

    original = shell_module.calculate_window_layout

    class FakeScreen:
        def __init__(self, _root):
            pass

        def winfo_screenwidth(self):
            return screen_w

        def winfo_screenheight(self):
            return screen_h

    shell_module.calculate_window_layout = lambda root: original(FakeScreen(root))
    try:
        root = tk.Tk()
        root.tk.call("tk", "scaling", 1.333)  # 96 DPI, as on the lab PC
        root.maxsize(4000, 3000)
        app = module.AppShell(root)
    finally:
        shell_module.calculate_window_layout = original
    if tuple(app.window_layout["screen"]) != (screen_w, screen_h):
        raise RuntimeError(f"the emulated {screen_w}x{screen_h} screen did not reach the window layout")
    width = window_w or app.window_layout["control"][0]
    # As tall as the program's window when it is maximized: the screen less
    # the taskbar and the window's own title bar.
    height = max(300, int(app.window_layout["usable_height"]) - 40)
    root.geometry(f"{width}x{height}+0+0")
    root.update()
    return root, app, app.notebook


def show(root, notebook, name):
    for index in range(notebook.index("end")):
        if notebook.tab(index, "text") == name:
            notebook.select(index)
            for _ in range(4):
                root.update()
            return notebook.nametowidget(notebook.tabs()[index])
    raise KeyError(name)


def widget_font(widget):
    """The font the widget draws in: its own, else its style's, else its
    class's (a ttk widget's font option is empty when the style sets it)."""
    spec = ""
    try:
        if "font" in widget.keys():
            spec = str(widget.cget("font"))
        if not spec:
            style = tk.ttk.Style(widget)
            name = str(widget.cget("style")) if "style" in widget.keys() else ""
            spec = str(style.lookup(name or widget.winfo_class(), "font") or "")
            if not spec:
                spec = str(style.lookup(widget.winfo_class(), "font") or "")
    except tk.TclError:
        spec = ""
    try:
        return tkinter.font.nametofont(spec or "TkDefaultFont")
    except (tk.TclError, KeyError):
        try:
            return tkinter.font.Font(root=widget, font=spec)
        except tk.TclError:
            return tkinter.font.nametofont("TkDefaultFont")


def text_fits(widget):
    try:
        text = widget.cget("text")
    except tk.TclError:
        return True
    if not text or ("textvariable" in widget.keys() and str(widget.cget("textvariable"))):
        return True
    font = widget_font(widget)
    slack = {"TButton": 10, "TCheckbutton": 22, "TLabel": 0}.get(widget.winfo_class(), 0)
    # Text with a wrap width shows in full on several lines, as long as the
    # wrap width fits the widget.
    try:
        wrap = widget.cget("wraplength") if "wraplength" in widget.keys() else ""
        if not str(wrap) and "style" in widget.keys():
            wrap = tk.ttk.Style(widget).lookup(str(widget.cget("style")) or widget.winfo_class(), "wraplength")
        wrap = int(float(str(wrap or 0)))
    except (tk.TclError, ValueError):
        wrap = 0
    if wrap > 0:
        longest = max(font.measure(line) for line in str(text).splitlines() or [""])
        return min(wrap, longest) <= widget.winfo_width() - slack + 2
    # Tk measures a string as one line; a wrapped label is as wide as its
    # longest line.
    longest = max(font.measure(line) for line in str(text).splitlines() or [""])
    return longest <= widget.winfo_width() - slack


def entry_text(widget):
    try:
        return str(widget.get())
    except (tk.TclError, AttributeError):
        return ""


def entry_fits(widget):
    """Whether the text in an entry or drop-down shows whole: the box's
    width less its frame, padding and (for a drop-down) the arrow."""
    text = entry_text(widget)
    if not text:
        return True
    font = widget_font(widget)
    if widget.winfo_class() == "TEntry" and not str(widget.cget("font")):
        font = tkinter.font.nametofont("TkTextFont")
    # The frame and padding, and a drop-down's arrow (about 0.7 of its height).
    extra = 6 + (int(0.7 * widget.winfo_height()) if widget.winfo_class() == "TCombobox" else 0)
    return font.measure(text) <= widget.winfo_width() - extra


def hidden_on_measure(panel):
    """Measure-page text left out to save height (should be none)."""
    hidden = []
    captions = list(getattr(panel, "ppms_manual_captions", []) or [])
    if captions and not captions[0].winfo_ismapped():
        hidden.append("Manual captions")
    line = getattr(panel, "ppms_save_preview_label", None)
    if line is not None and not line.winfo_ismapped():
        hidden.append("save hint line")
    return hidden


def inspect(tab):
    right = tab.winfo_rootx() + tab.winfo_width()
    bottom = tab.winfo_rooty() + tab.winfo_height()
    clipped, cut, pairs = [], [], []

    def walk(widget):
        for child in widget.winfo_children():
            if child.winfo_ismapped():
                over = child.winfo_rootx() + child.winfo_width() - right
                if over > 1:
                    label = child.cget("text") if "text" in child.keys() else ""
                    clipped.append(f"{child.winfo_class()}[{str(label)[:24]}] over by {over}px")
                under = child.winfo_rooty() + child.winfo_height() - bottom
                if under > 1:
                    label = child.cget("text") if "text" in child.keys() else ""
                    clipped.append(f"{child.winfo_class()}[{str(label)[:24]}] below by {under}px")
                if child.winfo_class() in ("TEntry", "TCombobox") and not entry_fits(child):
                    cut.append(f"box: {entry_text(child)[:28]}")
                if child.winfo_class() in ("TButton", "TCheckbutton", "TLabel") and not text_fits(child):
                    cut.append(str(child.cget("text"))[:28])
                if getattr(child, "zurich_chooser", False) is True:
                    font = tkinter.font.nametofont("TkTextFont")
                    # The text area: ttk sizes it as width x the width of "0";
                    # the rest of the requested width is arrow, border, padding.
                    room = child.winfo_width() - (
                        child.winfo_reqwidth() - int(child.cget("width")) * font.measure("0"))
                    for value in child.cget("values"):
                        if font.measure(value) > room:
                            cut.append(f"Zurich list: {value}")
            if hasattr(child, "_pair_side_by_side"):
                pairs.append("side" if child._pair_side_by_side else "stack")
            walk(child)

    walk(tab)
    return sorted(set(clipped)), sorted(set(cut)), pairs


def screenshot(root, tab, path):
    """Save the page as shown, even when it is larger than the machine's screen.

    GitHub's Windows machines have a 1024x768 desktop, so the page is shot in
    screen-sized tiles, moving the window so each tile is on screen, and the
    tiles are stitched together.
    """
    try:
        from PIL import Image, ImageGrab
    except ImportError:
        return "Pillow missing"
    root.lift()
    root.attributes("-topmost", True)
    for _ in range(4):
        root.update()
    width, height = tab.winfo_width(), tab.winfo_height()
    screen_w, screen_h = root.winfo_screenwidth(), root.winfo_screenheight()
    if sys.platform == "win32":
        screen_h -= 80  # stay clear of the taskbar, which stays on top
    page = Image.new("RGB", (width, height), "black")
    try:
        for top in range(0, height, screen_h):
            for left in range(0, width, screen_w):
                # Move the window until this tile's corner is at the screen's.
                for _ in range(3):
                    dx = tab.winfo_rootx() + left
                    dy = tab.winfo_rooty() + top
                    if (dx, dy) == (0, 0):
                        break
                    root.geometry(f"+{root.winfo_x() - dx}+{root.winfo_y() - dy}")
                    for _ in range(4):
                        root.update()
                time.sleep(0.2)
                root.update()
                tile_w = min(screen_w, width - left)
                tile_h = min(screen_h, height - top)
                page.paste(ImageGrab.grab(bbox=(0, 0, tile_w, tile_h)), (left, top))
    except Exception as error:  # no grabbable display
        return f"screenshot failed: {error}"
    finally:
        root.geometry("+0+0")
        root.update()
    page.save(path)
    print_shot(page, path)
    return str(path)


def print_shot(page, path):
    """Print the screenshot into the job's log on Windows, as base64 JPEG.

    The job's uploaded files cannot always be fetched by whoever reads the
    log, so the picture travels in the log itself, between SHOT-BEGIN and
    SHOT-END lines (one base64 chunk per line)."""
    if sys.platform != "win32":
        return
    import base64
    import io

    picture = page.convert("RGB")
    if picture.width > 1600:
        picture = picture.resize(
            (1600, round(picture.height * 1600 / picture.width))
        )
    data = io.BytesIO()
    picture.save(data, "JPEG", quality=72)
    text = base64.b64encode(data.getvalue()).decode("ascii")
    print(f"SHOT-BEGIN {Path(path).name}")
    for start in range(0, len(text), 3000):
        print("SHOT " + text[start:start + 3000])
    print(f"SHOT-END {Path(path).name}", flush=True)


def preset_shot(root, app, tab, path):
    """The Measure page with the preset "30-70 K, 15 kOe" chosen."""
    import tempfile

    from transport.ppms.settings import PPMSSettingsStore

    panel = app.ppms_panel
    with tempfile.TemporaryDirectory() as folder:
        app.settings_store = PPMSSettingsStore(Path(folder))
        try:
            for var, text in zip(panel.ppms_simple_range, ("-15000", "15000", "1000")):
                var.set(text)
            for var, text in zip(panel.ppms_temperature_scan_range, ("30", "70", "10")):
                var.set(text)
            name = app.settings_store.save_preset(
                "30-70 K, 15 kOe", panel._ppms_values(panel._ppms_preset_fields())
            )
            app.settings_store.save_preset("Field only, 0-9 T", {"scan.mode": "Field"})
            panel.ppms_preset_selected = name
            panel._refresh_ppms_preset_shown()
            for _ in range(3):
                root.update()
            if panel.ppms_preset_shown_var.get() != name:
                raise RuntimeError(f"the Preset box shows {panel.ppms_preset_shown_var.get()!r}")
            return screenshot(root, tab, path)
        finally:
            app.settings_store = None
            panel.ppms_preset_selected = None
            panel._refresh_ppms_preset_shown()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--shots", type=Path, help="folder for page screenshots")
    args = parser.parse_args()
    ci_dir = Path(__file__).resolve().parent
    if str(ci_dir) not in sys.path:
        sys.path.insert(0, str(ci_dir))
    from remote_test_guard import enforce_remote_test_policy

    enforce_remote_test_policy("Other-files/ci/ppms_checks.py")
    import transport.ppms.app as module
    failed = []
    for screen_w, screen_h, window_w in SCREENS:
        root, app, notebook = build(module, screen_w, screen_h, window_w)
        try:
            print(f"screen {screen_w}x{screen_h}, window {root.winfo_width()} px, ui_scale {app.ui_scale:.2f}")
            titles = tuple(notebook.tab(index, "text") for index in range(notebook.index("end")))
            if root.title() != module.MAIN_WINDOW_TITLE or titles != PAGES:
                failed.append(f"window {root.title()!r} with pages {titles}")
            panel = app.ppms_panel
            if type(panel) is not module.PPMSPanelView or not app.state.ppms_instrument_controllers:
                failed.append("no PPMS panel with its instrument controllers")
            app.append_log("PPMS checks: the log page shows this line")
            for name in PAGES:
                tab = show(root, notebook, name)
                clipped, cut, pairs = inspect(tab)
                marker = "note" if clipped or cut else "ok  "
                hidden = hidden_on_measure(panel) if name == "Measure" else []
                if hidden:
                    marker = "note"
                print(f"  {marker} {name:5s} layouts {pairs} | clipped {clipped or 'none'} | text cut {cut or 'none'}"
                      f" | hidden {hidden or 'none'}")
                if args.shots and screen_h != 1586:
                    args.shots.mkdir(parents=True, exist_ok=True)
                    size = f"{screen_w}x{screen_h}_{root.winfo_width()}x{root.winfo_height()}"
                    shot = args.shots / f"{name}_{size}.png"
                    print(f"       screenshot: {screenshot(root, tab, shot)}")
                    if name == "Measure":
                        # Connections is its own page now; its pictures come with the pages.
                        # Every scan mode builds its rows; Field+Temperature is shot.
                        was = panel.ppms_simple_mode.get()
                        for mode in (*panel.ppms_scan_mode_combo.cget("values"), was):
                            panel.ppms_simple_mode.set(mode)
                            panel.ppms_scan_mode_combo.event_generate("<<ComboboxSelected>>")
                            root.update()
                            if mode == "Field+Temperature":
                                m_clipped, m_cut, _pairs = inspect(tab)
                                m_hidden = hidden_on_measure(panel)
                                print(f"       Field+Temperature | clipped {m_clipped or 'none'} | "
                                      f"text cut {m_cut or 'none'} | hidden {m_hidden or 'none'}")
                                shot = args.shots / f"Measure_Field-Temperature-mode_{size}.png"
                                print(f"       screenshot: {screenshot(root, tab, shot)}")
                                # The Preset row with a preset chosen (2026-12-12),
                                # saved to a folder of its own for the picture.
                                shot = args.shots / f"Measure_preset-chosen_{size}.png"
                                print(f"       screenshot: {preset_shot(root, app, tab, shot)}")
            shown = app.log_text.get("1.0", "end")
            if "PPMS checks: the log page shows this line" not in shown:
                failed.append("the log page did not take a line")
            for line in shown.splitlines():
                if "Traceback" in line or "Error" in line:
                    failed.append(f"log: {line[:160]}")
        finally:
            app.closing = True
            app.safe_close_hardware()
            root.destroy()
    for problem in failed:
        print("FAIL " + problem)
    print("PPMS CHECKS FAILED" if failed else "PPMS CHECKS OK")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

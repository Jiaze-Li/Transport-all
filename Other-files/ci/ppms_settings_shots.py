"""Pictures of the remembered settings and presets, step by step (user,
2026-12-12: "你给我操作截图让我看看吧").  Windows runner only; the program
runs in preview mode, with no instrument.

    python Other-files/ci/ppms_settings_shots.py --session 1 --dir D --shots S
    python Other-files/ci/ppms_settings_shots.py --session 2 --dir D --shots S

Session 1 types a scan, saves two presets, chooses one, edits a box, tries
to save over the preset (answers No) and closes the program as the user does.
Session 2 starts the program again from the same folder.
"""
import argparse
import ctypes
import os
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import simpledialog

CI_DIR = Path(__file__).resolve().parent
ROOT = CI_DIR.parents[1]
for path in (ROOT, CI_DIR):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from remote_test_guard import enforce_remote_test_policy  # noqa: E402

PRESET = "30-70 K 15 kOe"
IDYES, IDNO, WM_COMMAND = 6, 7, 0x0111


class RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


def native_window(title, timeout=20.0):
    user32 = ctypes.windll.user32
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        hwnd = user32.FindWindowW(None, title)
        if hwnd:
            return hwnd
        time.sleep(0.1)
    raise RuntimeError(f"no window titled {title!r}")


def native_rect(hwnd):
    rect = RECT()
    ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect))
    return rect.left, rect.top, rect.right, rect.bottom


class Pictures:
    def __init__(self, settings_dir: Path, shots: Path) -> None:
        from transport.ppms import preview as preview_mod
        from transport.ppms.app_shell import AppShell

        self.shots = shots
        shots.mkdir(parents=True, exist_ok=True)
        scratch = settings_dir.parent / "scratch"
        scratch.mkdir(parents=True, exist_ok=True)
        self.root = tk.Tk()
        self.root.tk.call("tk", "scaling", 1.333)  # 96 DPI, as on the lab PC
        config = preview_mod.PreviewConfig(
            scratch_dir=scratch, source_revision="settings-pictures", mock_connected=False
        )
        self.app = AppShell(self.root, preview_config=config, settings_dir=settings_dir)
        self.panel = self.app.ppms_panel
        self.root.geometry("1500x950+0+0")
        self.settle(1.0)

    def settle(self, seconds=0.5):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.root.update()
            time.sleep(0.02)

    def page(self, name):
        notebook = self.app.notebook
        for index in range(notebook.index("end")):
            if notebook.tab(index, "text") == name:
                notebook.select(index)
        self.root.lift()
        self.root.focus_force()
        self.settle(0.8)

    @staticmethod
    def box(widget, pad=0):
        x, y = widget.winfo_rootx(), widget.winfo_rooty()
        return (x - pad, y - pad, x + widget.winfo_width() + pad, y + widget.winfo_height() + pad)

    def save(self, name, *boxes, pad=16):
        from PIL import ImageGrab

        from ppms_checks import print_shot

        left = max(0, min(b[0] for b in boxes) - pad)
        top = max(0, min(b[1] for b in boxes) - pad)
        right = max(b[2] for b in boxes) + pad
        bottom = max(b[3] for b in boxes) + pad
        time.sleep(0.3)
        picture = ImageGrab.grab(bbox=(left, top, right, bottom), all_screens=True)
        path = self.shots / f"{name}.png"
        picture.save(path)
        print_shot(picture, path)
        print(f"picture: {path}", flush=True)

    def scan_card(self):
        return self.box(self.panel.ppms_scan_card)

    def type_name(self, text, picture=None):
        """Answer the Save… name window (a Tk window) once it is open."""
        def answer():
            dialogs = [w for w in self.root.winfo_children() if isinstance(w, simpledialog._QueryString)]
            if not dialogs:
                self.root.after(200, answer)
                return
            dialog = dialogs[0]
            dialog.entry.delete(0, "end")
            dialog.entry.insert(0, text)
            dialog.update()
            if picture:
                time.sleep(0.4)
                dialog.update()
                self.save(picture, self.scan_card(), self.box(dialog))
            dialog.ok()
        self.root.after(700, answer)

    def answer_native(self, title, button, picture=None, around=None):
        """Answer a system message box from a second thread (the program
        waits inside it), after taking its picture."""
        def run():
            hwnd = native_window(title)
            time.sleep(0.8)
            if picture:
                self.save(picture, around, native_rect(hwnd))
            ctypes.windll.user32.PostMessageW(hwnd, WM_COMMAND, button, 0)
        threading.Thread(target=run, daemon=True).start()

    def choose(self, combo, text):
        combo.set(text)
        combo.event_generate("<<ComboboxSelected>>")
        self.settle()

    def type(self, variable, text):
        variable.set(text)
        self.settle(0.2)


def session_one(p: Pictures) -> None:
    panel = p.panel
    p.page("Measure")
    p.choose(panel.ppms_scan_mode_combo, "Field+Temperature")
    for variable, text in zip(panel.ppms_simple_range, ("-15000", "15000", "1000")):
        p.type(variable, text)
    for variable, text in zip(panel.ppms_temperature_scan_range, ("30", "70", "10")):
        p.type(variable, text)
    p.settle()
    p.save("1_preset_row_before_saving", p.scan_card())

    p.type_name(PRESET, picture="2_save_name_window")
    panel.ppms_preset_save_button.invoke()
    p.settle()

    # A second preset, so the list has two names.
    p.choose(panel.ppms_scan_mode_combo, "Field")
    for variable, text in zip(panel.ppms_simple_range, ("0", "90000", "5000")):
        p.type(variable, text)
    p.type_name("0-9 T field")
    panel.ppms_preset_save_button.invoke()
    p.settle()

    combo = panel.ppms_preset_combo
    p.choose(combo, PRESET)
    combo.tk.call("ttk::combobox::Post", combo)
    p.settle(0.8)
    popdown = combo.tk.call("ttk::combobox::PopdownWindow", combo)
    x = int(combo.tk.call("winfo", "rootx", popdown))
    y = int(combo.tk.call("winfo", "rooty", popdown))
    w = int(combo.tk.call("winfo", "width", popdown))
    h = int(combo.tk.call("winfo", "height", popdown))
    p.save("3_preset_list_open", p.scan_card(), (x, y, x + w, y + h))
    combo.tk.call("ttk::combobox::Unpost", combo)
    p.settle()
    p.save("4_preset_chosen", p.scan_card())

    p.type(panel.ppms_simple_range[2], "500")
    p.settle()
    p.save("5_box_changed_edited", p.scan_card())

    around = p.scan_card()
    p.type_name(PRESET)
    p.answer_native("Replace preset", IDNO, picture="6_replace_asks_first", around=around)
    panel.ppms_preset_save_button.invoke()
    p.settle()
    p.save("7_after_no_preset_unchanged", p.scan_card())

    p.answer_native("Close the PPMS program", IDYES)
    p.app.request_close()


def session_two(p: Pictures) -> None:
    p.page("Connections")
    p.save("8_restart_connections_restored", p.box(p.panel.ppms_connections_frame))
    p.page("Measure")
    p.save("9_restart_measure_restored", p.box(p.root.nametowidget(p.app.notebook.select())))
    # Very long values: the layout stays as it is, the text is cut.
    panel = p.panel
    panel.ppms_save_folder_var.set("D:/Data/" + "a very long folder name/" * 6)
    panel.ppms_file_name_var.set("a very long file name " * 5)
    panel.ppms_simple_range[0].set("-150000000000000000000")
    for _ in range(4):
        p.root.update()
    p.save("10_long_values_layout_unchanged", p.box(p.root.nametowidget(p.app.notebook.select())))
    p.app.closing = True
    p.app.safe_close_hardware()
    p.root.destroy()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--session", type=int, choices=(1, 2), required=True)
    parser.add_argument("--dir", type=Path, required=True)
    parser.add_argument("--shots", type=Path, required=True)
    args = parser.parse_args()
    enforce_remote_test_policy("Other-files/ci/ppms_settings_shots.py")
    if sys.platform != "win32":
        print("Windows only")
        return 0
    # A stuck system window must not hold the job until it is cancelled.
    threading.Timer(300, lambda: os._exit(3)).start()
    args.dir.mkdir(parents=True, exist_ok=True)
    if args.session == 1:
        # Session 1 also types the Connections boxes that session 2 shows.
        pictures = Pictures(args.dir.resolve(), args.shots.resolve())
        pictures.panel.ppms_host_var.set("192.168.10.20")
        pictures.panel.ppms_lockin_selection["zurich"].set(False)
        steps = session_one
    else:
        pictures = Pictures(args.dir.resolve(), args.shots.resolve())
        steps = session_two
    errors = []

    def go():
        try:
            steps(pictures)
        except BaseException as error:
            import traceback

            traceback.print_exc()
            errors.append(error)
            try:
                pictures.root.destroy()
            except tk.TclError:
                pass

    pictures.root.after(1500, go)
    pictures.root.mainloop()
    for name in sorted(os.listdir(args.dir)):
        print(f"settings folder: {name}")
    os._exit(1 if errors else 0)


if __name__ == "__main__":
    sys.exit(main())

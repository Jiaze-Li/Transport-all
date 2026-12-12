"""Tkinter dialogs, connection overview, and run-recording UI helpers."""

from __future__ import annotations

import datetime as datetime_module
import sys
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, font as tkfont, messagebox, simpledialog, ttk

from transport.core.scan_recording import (
    ScanRunRecorder as _CoreScanRunRecorder,
    make_scan_run_folder as _make_scan_run_folder,
    scan_file_stem as _scan_file_stem,
    scan_log_line as _scan_log_line,
)
from transport.ppms.controllers.zurich import ZURICH_MFLI_CHOICES, zurich_mfli_label
from transport.ppms.ui.theme import (
    APP_VERSION,
    LAMP_SIZE_PX,
    THEME_COLORS,
    _PROGRAM_FILE,
    create_lamp,
    set_lamp,
)

_ENGLISH_TK_DIALOGS = r"""
package require msgcat
::msgcat::mclocale en
foreach {name file} {
    ::tk::MessageBox msgbox.tcl
    ::tk::dialog::file:: tkfbox.tcl
} {
    if {[info commands $name] eq ""} { catch {auto_load $name} }
    if {[info commands $name] eq ""} {
        uplevel #0 [list source [file join $::tk_library $file]]
    }
}
foreach {command target} {
    ::tk_messageBox {::tk::MessageBox}
    ::tk_getOpenFile {::tk::dialog::file:: open}
    ::tk_getSaveFile {::tk::dialog::file:: save}
} {
    if {[interp alias {} $command] ne ""} { continue }
    if {[info commands ${command}_native] eq ""} { rename $command ${command}_native }
    interp alias {} $command {} {*}$target
}
"""
_ENGLISH_MESSAGE_BUTTONS = {
    "ok": (("ok", "OK"),),
    "okcancel": (("ok", "OK"), ("cancel", "Cancel")),
    "yesno": (("yes", "Yes"), ("no", "No")),
    "yesnocancel": (("yes", "Yes"), ("no", "No"), ("cancel", "Cancel")),
    "retrycancel": (("retry", "Retry"), ("cancel", "Cancel")),
    "abortretryignore": (("abort", "Abort"), ("retry", "Retry"), ("ignore", "Ignore")),
}
_ENGLISH_MESSAGE_ICONS = {
    "error": "error",
    "warning": "warning",
    "info": "information",
    "question": "question",
}
_NATIVE_MESSAGE_SHOW = None


def english_message_box(
    title=None, message=None, _icon=None, _type=None, **options
) -> str:
    parent = options.get("parent") or getattr(tk, "_default_root", None)
    if not isinstance(parent, tk.Misc) or _NATIVE_MESSAGE_SHOW is None:
        if _NATIVE_MESSAGE_SHOW is None:
            raise RuntimeError("A message box needs a Tk window")
        return _NATIVE_MESSAGE_SHOW(title, message, _icon, _type, **options)
    rest = {key: value for key, value in options.items() if key != "parent"}
    try:
        return _english_message_box(parent, title, message, _icon, _type, **rest)
    except Exception:
        return _NATIVE_MESSAGE_SHOW(title, message, _icon, _type, **options)


def _english_message_box(
    parent, title, message, _icon, _type, **options
) -> str:
    kind = str(options.get("type") or _type or "ok")
    buttons = _ENGLISH_MESSAGE_BUTTONS.get(kind, _ENGLISH_MESSAGE_BUTTONS["ok"])
    names = [name for name, _text in buttons]
    default = str(options.get("default") or names[0])
    cancel = next(
        (name for name in ("cancel", "no", "abort", "ok") if name in names), names[-1]
    )
    top = tk.Toplevel(parent, class_="EnglishMessageBox")
    try:
        return _show_english_message_box(
            top, parent, title, message, _icon, kind, buttons, names, default, cancel, options
        )
    except BaseException:
        try:
            top.destroy()
        except tk.TclError:
            pass
        raise


def _show_english_message_box(
    top, parent, title, message, _icon, kind, buttons, names, default, cancel, options
) -> str:
    top.withdraw()
    top.title(str(title or ""))
    try:
        owner = parent.winfo_toplevel()
        if owner.winfo_viewable():
            top.transient(owner)
    except tk.TclError:
        owner = None
    answer = tk.StringVar(top, value=cancel)
    bar = ttk.Frame(top, padding=(12, 0, 12, 12), name="buttons")
    bar.pack(side="bottom", fill="x")
    row = ttk.Frame(bar)
    row.pack(side="right")
    widgets = {}
    for name, text in buttons:
        button = ttk.Button(
            row, text=text, name=name, command=lambda value=name: answer.set(value)
        )
        button.pack(side="left", padx=(6, 0))
        widgets[name] = button
    body = ttk.Frame(top, padding=(12, 12, 12, 8))
    body.pack(side="top", fill="both", expand=True)
    icon = _ENGLISH_MESSAGE_ICONS.get(
        str(options.get("icon") or _icon or "info"), "information"
    )
    image = f"::tk::icons::{icon}"
    try:
        has_image = image in top.tk.splitlist(top.tk.call("image", "names"))
    except tk.TclError:
        has_image = False
    if has_image:
        ttk.Label(body, image=image).pack(side="left", anchor="n", padx=(0, 12))
    else:
        tk.Label(
            body, bitmap={"information": "info"}.get(icon, icon)
        ).pack(side="left", anchor="n", padx=(0, 12))
    text = ttk.Frame(body)
    text.pack(side="left", fill="both", expand=True)
    try:
        wrap = max(360, min(640, int(top.winfo_screenwidth() * 0.4)))
    except tk.TclError:
        wrap = 520
    ttk.Label(text, text=str(message or ""), wraplength=wrap, justify="left").pack(
        anchor="w"
    )
    if options.get("detail"):
        ttk.Label(
            text, text=str(options["detail"]), wraplength=wrap, justify="left"
        ).pack(anchor="w", pady=(6, 0))
    top.protocol("WM_DELETE_WINDOW", lambda: answer.set(cancel))
    top.bind("<Escape>", lambda _event: answer.set(cancel))

    def press(_event=None) -> None:
        focused = top.focus_get()
        target = (
            focused
            if focused in widgets.values()
            else widgets.get(default, widgets[names[0]])
        )
        target.invoke()

    top.bind("<Return>", press)
    top.update_idletasks()
    width, height = top.winfo_reqwidth(), top.winfo_reqheight()
    try:
        if owner is not None and owner.winfo_viewable():
            x = owner.winfo_rootx() + (owner.winfo_width() - width) // 2
            y = owner.winfo_rooty() + (owner.winfo_height() - height) // 3
        else:
            x = (top.winfo_screenwidth() - width) // 2
            y = (top.winfo_screenheight() - height) // 3
        x = max(0, min(x, top.winfo_screenwidth() - width))
        y = max(0, min(y, top.winfo_screenheight() - height - 40))
        top.geometry(f"+{x}+{y}")
    except tk.TclError:
        pass
    top.deiconify()
    try:
        top.lift()
        top.attributes("-topmost", True)
        top.focus_force()
    except tk.TclError:
        pass
    try:
        previous_grab = str(top.tk.call("grab", "current", top._w)) or None
    except tk.TclError:
        previous_grab = None
    try:
        top.grab_set()
    except tk.TclError:
        pass
    widgets.get(default, widgets[names[0]]).focus_set()
    try:
        top.wait_variable(answer)
        value = answer.get()
    finally:
        try:
            top.grab_release()
            top.destroy()
        except tk.TclError:
            pass
        if previous_grab is not None:
            try:
                if int(parent.tk.call("winfo", "exists", previous_grab)) and int(
                    parent.tk.call("winfo", "viewable", previous_grab)
                ):
                    parent.tk.call("grab", "set", previous_grab)
            except tk.TclError:
                pass
    return value


SCAN_FILE_NAME_PROMPT = "Optional file name (leave blank for a timestamped default):"


def use_english_tk_dialogs(root: tk.Misc) -> bool:
    import tkinter.messagebox as tk_messagebox

    global _NATIVE_MESSAGE_SHOW
    if hasattr(tk_messagebox, "_show"):
        native = getattr(tk_messagebox, "_english_native_show", None)
        if native is None:
            native = tk_messagebox._english_native_show = tk_messagebox._show
        _NATIVE_MESSAGE_SHOW = native
        tk_messagebox._show = english_message_box
    try:
        system = str(root.tk.call("tk", "windowingsystem"))
        if system == "x11":
            root.tk.call("package", "require", "msgcat")
            root.tk.call("::msgcat::mclocale", "en")
            return True
        root.tk.eval(_ENGLISH_TK_DIALOGS)
        return True
    except tk.TclError as error:
        print(
            f"Tk's own dialogs are not available; the system's are used: {error}",
            file=sys.stderr,
        )
        return False


def connection_overview_text(pages) -> tuple[str, str, str]:
    states = [state for page_states in pages.values() for state in page_states]
    connected = sum(state in ("on", "warning", "fault") for state in states)
    total = len(states)
    lamp = "fault" if "fault" in states else "on" if connected else "off"
    return (f"{connected}/{total}", f"{connected} of {total} instruments connected", lamp)


def connection_overview_lines(pages) -> list[str]:
    lines = []
    for page, states in pages.items():
        if not states:
            continue
        connected = sum(state in ("on", "warning", "fault") for state in states)
        fault = " (fault)" if "fault" in states else ""
        lines.append(f"{page}: {connected} of {len(states)} connected{fault}")
    return lines


class ConnectionOverview:
    def __init__(self, root, notebook, *, pad: int = 4) -> None:
        self.root, self.notebook, self.pad = root, notebook, pad
        self.frame = ttk.Frame(
            root, style="Overview.TFrame", padding=(pad, 0, pad, 0)
        )
        self.lamp = create_lamp(
            self.frame, kind="overview", background=THEME_COLORS["page"]
        )
        self.lamp[0].pack(side="left", padx=(0, 4))
        self.text = tk.StringVar(value="")
        self.label = ttk.Label(
            self.frame, textvariable=self.text, style="Overview.TLabel"
        )
        self.label.pack(side="left")
        self.tooltip = None
        self.pending = None
        self.texts = ("", "", "off")
        root._look_overview_refresh = self.schedule
        for widget in (self.frame, self.label, self.lamp[0]):
            widget.bind("<Enter>", self._show_tooltip, add="+")
            widget.bind("<Leave>", self._hide_tooltip, add="+")
        notebook.bind("<Configure>", lambda _event: self.schedule(), add="+")
        notebook.bind(
            "<<NotebookTabChanged>>", lambda _event: self.schedule(), add="+"
        )
        self.schedule()

    def pages(self) -> dict[str, list[str]]:
        tabs = {}
        for tab in self.notebook.tabs():
            tabs[str(tab)] = str(self.notebook.tab(tab, "text"))
        pages = {name: [] for name in tabs.values()}
        alive = []
        for canvas in self.root.__dict__.get("_look_lamps", []):
            try:
                if not canvas.winfo_exists():
                    continue
            except tk.TclError:
                continue
            alive.append(canvas)
            if getattr(canvas, "_lamp_kind", "") != "connection":
                continue
            path = str(canvas)
            for tab, name in tabs.items():
                if path.startswith(tab + "."):
                    pages[name].append(getattr(canvas, "_lamp_state", "off"))
                    break
        self.root._look_lamps = alive
        return pages

    def schedule(self) -> None:
        if self.pending is None:
            try:
                self.pending = self.root.after_idle(self.refresh)
            except tk.TclError:
                self.pending = None

    def refresh(self) -> None:
        self.pending = None
        try:
            self.texts = connection_overview_text(self.pages())
            set_lamp(self.lamp, self.texts[2])
            self._place()
        except tk.TclError:
            pass

    def _tab_row_height(self) -> int:
        x = 12
        found = 0
        for y in range(0, 80, 2):
            if self._tab_at(x, y):
                found = y
            elif found:
                break
        return found + 2 if found else 0

    def _tab_at(self, x: int, y: int) -> bool:
        return (
            str(self.notebook.tk.call(str(self.notebook), "index", f"@{x},{y}"))
            != ""
        )

    def _place(self) -> None:
        width = self.notebook.winfo_width()
        height = self._tab_row_height()
        self.frame.place_forget()
        if width <= 1 or height < LAMP_SIZE_PX:
            return
        for text in self.texts[1], self.texts[0]:
            self.text.set(text)
            need = 2 * self.pad + LAMP_SIZE_PX + 4 + self.label.winfo_reqwidth()
            left = width - self.pad - need
            if left > 0 and not any(
                self._tab_at(x, y)
                for x in range(left - 6, width, 4)
                for y in (2, height // 2, height - 3)
            ):
                self.frame.place(
                    in_=self.notebook,
                    x=width - self.pad,
                    y=0,
                    anchor="ne",
                    height=height,
                )
                return

    def _show_tooltip(self, _event=None) -> None:
        self._hide_tooltip()
        lines = connection_overview_lines(self.pages()) or ["No instruments"]
        try:
            tip = tk.Toplevel(self.root)
            tip.wm_overrideredirect(True)
            ttk.Label(
                tip, text="\n".join(lines), style="Tooltip.TLabel", justify="left"
            ).pack()
            x = self.frame.winfo_rootx() + self.frame.winfo_width() - 4
            y = self.frame.winfo_rooty() + self.frame.winfo_height() + 2
            tip.update_idletasks()
            tip.wm_geometry(f"+{max(0, x - tip.winfo_reqwidth())}+{y}")
            self.tooltip = tip
        except tk.TclError:
            self.tooltip = None

    def _hide_tooltip(self, _event=None) -> None:
        if self.tooltip is not None:
            try:
                self.tooltip.destroy()
            except tk.TclError:
                pass
            self.tooltip = None


def create_zurich_chooser(
    parent, variable, *, match_chars: int | None = None, width: int = 16
):
    variable.set(zurich_mfli_label(variable.get()))
    chooser = ttk.Combobox(
        parent,
        textvariable=variable,
        values=tuple(ZURICH_MFLI_CHOICES),
        state="readonly",
        width=match_chars or width,
    )
    chooser.zurich_chooser = True
    chooser.zurich_shortfall = 0
    if not match_chars:
        return chooser
    try:
        probe = ttk.Entry(parent, width=match_chars)
        target = int(probe.winfo_reqwidth())
        probe.destroy()
        while int(chooser.cget("width")) > 8 and int(chooser.winfo_reqwidth()) > target:
            chooser.configure(width=int(chooser.cget("width")) - 1)
        spare = target - int(chooser.winfo_reqwidth())
        if spare > 0:
            style = ttk.Style(parent)
            raw = [
                int(round(float(str(value))))
                for value in parent.tk.splitlist(style.lookup("TCombobox", "padding"))
            ] or [0]
            pad_left = raw[0]
            pad_top = raw[1] if len(raw) > 1 else pad_left
            pad_right = raw[2] if len(raw) > 2 else pad_left
            pad_bottom = raw[3] if len(raw) > 3 else pad_top
            name = f"Zurich{spare}.TCombobox"
            style.configure(
                name, padding=(pad_left, pad_top, pad_right + spare, pad_bottom)
            )
            chooser.configure(style=name)
        chooser.zurich_shortfall = max(0, target - int(chooser.winfo_reqwidth()))
    except (tk.TclError, TypeError, ValueError, AttributeError):
        chooser.zurich_shortfall = 0
    return chooser


def ask_scan_start(parent, title, question, expected, warning="", **_options) -> bool:
    top = tk.Toplevel(parent)
    top.title(title)
    top.transient(parent)
    top.resizable(False, False)
    body = ttk.Frame(top, padding=18)
    body.grid(row=0, column=0, sticky="nsew")
    base = tkfont.nametofont("TkDefaultFont")
    size = int(base.cget("size"))
    big = base.copy()
    big.configure(weight="bold", size=round(size * 1.4))
    row = 0
    if warning:
        ttk.Label(
            body, text=warning, foreground="#b00020", wraplength=460, justify="left"
        ).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 12))
        row = 1
    ttk.Label(body, text="Expected scan time:").grid(
        row=row, column=0, columnspan=2, sticky="w"
    )
    ttk.Label(body, text=expected, foreground="#d00000", font=big).grid(
        row=row + 1, column=0, columnspan=2, sticky="w", pady=(4, 12)
    )
    ttk.Label(body, text="Is this time OK? Start the scan?").grid(
        row=row + 2, column=0, columnspan=2, sticky="w", pady=(0, 14)
    )
    answer = [False]

    def close(value: bool) -> None:
        answer[0] = value
        top.grab_release()
        top.destroy()

    yes = ttk.Button(body, text="Yes", width=10, command=lambda: close(True))
    yes.grid(row=row + 3, column=0, sticky="e", padx=(0, 8))
    ttk.Button(body, text="No", width=10, command=lambda: close(False)).grid(
        row=row + 3, column=1, sticky="w"
    )
    body.columnconfigure(0, weight=1)
    top.protocol("WM_DELETE_WINDOW", lambda: close(False))
    top.bind("<Escape>", lambda _event: close(False))
    top.bind("<Return>", lambda _event: close(True))
    top.ask_scan_start_font = big
    top.update_idletasks()
    try:
        x = parent.winfo_rootx() + max(
            0, (parent.winfo_width() - top.winfo_reqwidth()) // 2
        )
        y = parent.winfo_rooty() + max(
            0, (parent.winfo_height() - top.winfo_reqheight()) // 3
        )
        top.geometry(f"+{x}+{y}")
    except tk.TclError:
        pass
    yes.focus_set()
    top.grab_set()
    top.wait_window()
    return answer[0]


def show_trimmed(label, variable) -> None:
    if not isinstance(label, tk.Widget):
        label.configure(textvariable=variable)
        return
    spec = (
        str(label.cget("font"))
        or ttk.Style(label).lookup(label.winfo_class(), "font")
        or "TkDefaultFont"
    )

    def measure(text: str) -> int:
        return int(label.tk.call("font", "measure", spec, "-displayof", label, text))

    def refresh(*_args) -> None:
        try:
            text = str(variable.get())
            room = label.winfo_width()
            if room <= 1 or measure(text) <= room:
                shown = text
            else:
                low, high = 0, len(text)
                while low < high:
                    middle = (low + high + 1) // 2
                    if measure(text[:middle].rstrip() + "…") <= room:
                        low = middle
                    else:
                        high = middle - 1
                shown = text[:low].rstrip() + "…"
            if str(label.cget("text")) != shown:
                label.configure(text=shown)
        except tk.TclError:
            pass

    variable.trace_add("write", refresh)
    label.bind("<Configure>", refresh, add="+")
    refresh()


def widget_idle_state(widget) -> str:
    return "readonly" if getattr(widget, "zurich_chooser", False) is True else "normal"


def scan_file_stem(name: str) -> str:
    return _scan_file_stem(name)


def ask_scan_file_stem(parent, title: str) -> str | None:
    name = simpledialog.askstring(title, SCAN_FILE_NAME_PROMPT, parent=parent)
    if name is None:
        return None
    try:
        return scan_file_stem(name)
    except ValueError as error:
        messagebox.showerror(title, str(error), parent=parent)
        return None


def make_scan_run_folder(parent: Path, stem: str) -> Path:
    return _make_scan_run_folder(parent, stem)


def scan_log_line(name: str, details: dict) -> str:
    return _scan_log_line(name, details, datetime_class=datetime_module.datetime)


class ScanRunRecorder(_CoreScanRunRecorder):
    """Application-bound ScanRunRecorder."""

    @property
    def PROGRAM_NAME(self):
        return Path(_PROGRAM_FILE).name

    @property
    def APPLICATION_VERSION(self):
        return APP_VERSION

    def _validated_stem(self, stem: str) -> str:
        return scan_file_stem(stem)

    def _make_run_folder(self, parent: Path, stem: str) -> Path:
        return make_scan_run_folder(parent, stem)

    def _format_log(self, name: str, details: dict) -> str:
        return scan_log_line(name, details)


def begin_scan_run(
    parent,
    page_label: str,
    folder_title: str,
    initial_dir,
    settings: dict,
    *,
    prefix: str | None = None,
    make=None,
) -> ScanRunRecorder | None:
    where = {"initialdir": str(initial_dir)} if initial_dir else {}
    folder = filedialog.askdirectory(parent=parent, title=folder_title, **where)
    if not folder:
        return None
    typed = ask_scan_file_stem(parent, f"{page_label} file name")
    if typed is None:
        return None
    try:
        if make is not None:
            return make(Path(folder), typed)
        return ScanRunRecorder(
            Path(folder), prefix or page_label, typed, settings, label=page_label
        )
    except Exception as error:
        messagebox.showerror(
            f"{page_label} run folder",
            f"Could not create the run folder and its files; the scan was not started: {error}",
            parent=parent,
        )
        return None

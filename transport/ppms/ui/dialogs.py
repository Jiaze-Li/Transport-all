"""Tkinter dialogs, connection overview, and run-recording UI helpers."""

from __future__ import annotations

import csv
import datetime as datetime_module
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, font as tkfont, messagebox, simpledialog, ttk

from transport.core.scan_recording import (
    ScanRunRecorder as _CoreScanRunRecorder,
    scan_file_stem as _scan_file_stem,
    scan_log_line as _scan_log_line,
)
from transport.ppms.controllers.zurich import ZURICH_MFLI_CHOICES, zurich_mfli_label
from transport.ppms.output import (
    PPMS_RUN_DETAILS_FOLDER,
    ppms_clean_columns,
    ppms_clean_row,
    ppms_log_text,
)
from transport.ppms.ui.theme import (
    APP_VERSION,
    LAMP_SIZE_PX,
    THEME_COLORS,
    _PROGRAM_FILE,
    create_lamp,
    set_lamp,
)

SCAN_FILE_NAME_PROMPT = "Optional file name (leave blank for a timestamped default):"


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


def attach_tooltip(widget, text: str) -> None:
    """A small note under the widget while the pointer is on it."""
    if not isinstance(widget, tk.Widget):
        return
    shown = {"tip": None}

    def hide(_event=None) -> None:
        tip, shown["tip"] = shown["tip"], None
        if tip is not None:
            try:
                tip.destroy()
            except tk.TclError:
                pass

    def show(_event=None) -> None:
        hide()
        try:
            tip = tk.Toplevel(widget)
            tip.wm_overrideredirect(True)
            ttk.Label(
                tip, text=text, style="Tooltip.TLabel", justify="left", wraplength=360
            ).pack()
            tip.update_idletasks()
            x = widget.winfo_rootx() + widget.winfo_width() - tip.winfo_reqwidth()
            y = widget.winfo_rooty() + widget.winfo_height() + 4
            tip.wm_geometry(f"+{max(0, x)}+{y}")
            shown["tip"] = tip
        except tk.TclError:
            shown["tip"] = None

    widget.bind("<Enter>", show, add="+")
    widget.bind("<Leave>", hide, add="+")
    widget.bind("<ButtonPress>", hide, add="+")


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
    def measure(text: str) -> int:
        # The label's own font, else its style's (which can change with a
        # reading's tone), else its class's.
        spec = str(label.cget("font"))
        if not spec:
            style = ttk.Style(label)
            spec = (
                str(style.lookup(str(label.cget("style") or label.winfo_class()), "font"))
                or str(style.lookup(label.winfo_class(), "font"))
                or "TkDefaultFont"
            )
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
    """Make and return <parent>/<stem>/, or <stem>_2, _3 ... when the name
    is taken (by a folder or a file): an earlier run is never overwritten
    (user, 2026-12-12 layout: "Adds _2 if it exists")."""
    number = 1
    while True:
        directory = Path(parent) / (f"{stem}_{number}" if number > 1 else stem)
        try:
            directory.mkdir()
        except FileExistsError:
            number += 1
            continue
        return directory


def scan_log_line(name: str, details: dict) -> str:
    return _scan_log_line(name, details, datetime_class=datetime_module.datetime)


def run_log_text(name: str, details: dict) -> str:
    """One record of a PPMS run's plain-text log (transport/ppms/output.py)."""
    return ppms_log_text(name, details, now=datetime_module.datetime.now())


class ScanRunRecorder(_CoreScanRunRecorder):
    """Application-bound ScanRunRecorder, with the PPMS run folder of
    transport/ppms/output.py (user, 2026-12-12):

        <name>/<name>.csv                  clean_csv_path: the core columns
        <name>/details/<name>_full.csv     csv_path: every column
        <name>/details/<name>.log          log_path: plain text

    ``events`` holds every record written to the log, as the old JSON lines
    did ({"timestamp", "event", **details}), for the page and the tests;
    the file itself is for people to read."""

    def __init__(self, *args, **kwargs) -> None:
        self.events: list[dict] = []
        self.clean_csv_path: Path | None = None
        self.clean_fieldnames: list[str] | None = None
        self.scan_mode: str | None = None
        self.harmonic_passes = 1
        super().__init__(*args, **kwargs)

    def _file_paths(self, directory: Path, stem: str) -> tuple[Path, Path]:
        details = Path(directory) / PPMS_RUN_DETAILS_FOLDER
        details.mkdir()
        self.clean_csv_path = Path(directory) / f"{stem}.csv"
        return details / f"{stem}_full.csv", details / f"{stem}.log"

    def _created_files(self):
        return [(self.clean_csv_path, "utf-8-sig"), *super()._created_files()]

    def set_clean_layout(self, mode: str | None, harmonic_passes: int = 1) -> None:
        """The scan mode and its number of harmonic passes, which pick the
        clean CSV's columns; call before the first row."""
        self.scan_mode = mode
        self.harmonic_passes = int(harmonic_passes or 1)

    def _now(self):
        return datetime_module.datetime.now()

    def _format_log(self, name: str, details: dict) -> str:
        return run_log_text(name, details)

    def _remember(self, name: str, details: dict) -> None:
        self.events.append(
            {"timestamp": self._now().astimezone().isoformat(timespec="milliseconds"), "event": name, **details}
        )

    def event(self, name: str, /, **details) -> bool:
        written = super().event(name, **details)
        if written:
            self._remember(name, details)
        return written

    def close(self, outcome: str, /, **details) -> list[str]:
        was_closed = self.closed
        errors = super().close(outcome, **details)
        if not was_closed and not errors:
            self._remember("run_finished", dict(outcome=outcome, **details))
        return errors

    def append_row(self, row: dict) -> None:
        """The full row onto details/<name>_full.csv, then its core columns
        onto <name>.csv; either failing raises, to end the scan."""
        super().append_row(row)
        with self.lock:
            if self.closed:
                raise RuntimeError(f"The {self.label} clean CSV is closed")
            first = self.clean_fieldnames is None
            if first:
                self.clean_fieldnames = ppms_clean_columns(row, self.scan_mode, self.harmonic_passes)
            # The BOM once, with the header; every later row is plain UTF-8.
            encoding = "utf-8-sig" if first else "utf-8"
            with self.clean_csv_path.open("a", newline="", encoding=encoding) as handle:
                writer = csv.DictWriter(handle, fieldnames=self.clean_fieldnames, restval="")
                if first:
                    writer.writeheader()
                writer.writerow(ppms_clean_row(row, self.clean_fieldnames, now=self._now()))
                self._sync(handle)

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


def begin_scan_run(
    parent,
    page_label: str,
    folder_title: str,
    initial_dir,
    settings: dict,
    *,
    prefix: str | None = None,
    make=None,
    folder=None,
    name: str | None = None,
) -> ScanRunRecorder | None:
    """The run's folder and file name, then its recorder.  folder: the
    folder already chosen on the page (none: the folder picker); name: the
    file name typed on the page (None: asked for)."""
    if not folder or not Path(folder).is_dir():
        where = {"initialdir": str(initial_dir)} if initial_dir else {}
        folder = filedialog.askdirectory(parent=parent, title=folder_title, **where)
    if not folder:
        return None
    if name is None:
        typed = ask_scan_file_stem(parent, f"{page_label} file name")
    else:
        try:
            typed = scan_file_stem(name)
        except ValueError as error:
            messagebox.showerror(f"{page_label} file name", str(error), parent=parent)
            typed = None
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

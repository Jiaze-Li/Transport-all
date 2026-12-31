"""What a PPMS run folder holds, and how its files read (user, 2026-12-12).

    <name>/
        <name>.csv                 the clean data: the core columns only
        <name>_plots_snapshot.png  the plots at the end
        details/
            <name>_full.csv        every column, as the live CSV always had
            <name>.log             plain text: the settings, then what happened

"Too much data is as useless as none": the clean CSV keeps what a plot or an
analysis needs, the same columns for every scan mode, and the full CSV keeps
the rest for when something looks wrong.  The log says, one line per event
with its time, what was set and what happened (start and end, stops, errors,
harmonic passes, temperature steps, every SR830 range change); it no longer
repeats each point.  Instrument connections and helium go to the equipment
log beside the program, not into a run folder.

Nothing here knows Tkinter or an instrument.
"""

from __future__ import annotations

import datetime as datetime_module
import re
import threading
from pathlib import Path

PPMS_RUN_DETAILS_FOLDER = "details"
PPMS_EQUIPMENT_LOG_FILENAME = "PPMS_equipment_log.txt"

# The clean CSV's columns, in order.  The names are the full CSV's, so a
# script that read those columns reads these.  "time" is the local time the
# point was saved (only in the clean CSV).
PPMS_CLEAN_LEADING_COLUMNS = ("time", "elapsed_s", "loop", "point")
# Always in the clean CSV, in every scan mode (user, 2026-12-12): the
# harmonic pass, the target temperature and the target angle of each point.
# SpinLab's 3-omega reading of the clean CSV needs all three; a cell is
# blank where the run had none.
PPMS_CLEAN_TARGET_COLUMNS = ("harmonic_pass", "target_temperature_k", "target_angle_deg")
# The outer target of a two-variable scan: the measured value is too noisy to
# tell its curves apart (Frequency+Current has its exact frequency column).
PPMS_CLEAN_OUTER_TARGET_COLUMNS = {
    "Field+Temperature": "target_temperature_k",
    "Angle+Temperature": "target_temperature_k",
    "Current+Temperature": "target_temperature_k",
    "Angle+Field": "target_field_oe",
}
_SR830_X = re.compile(r"^(sr830_.+)_x_v$")
_ZURICH_ENABLED = re.compile(r"^(zurich_demod\d+)_enabled$")


def ppms_clean_columns(row: dict, mode: str | None = None, harmonic_passes: int = 1) -> list[str]:
    """The clean CSV's header for a run whose first full row is ``row``.

    - time, elapsed_s, loop, point
    - harmonic_pass, target_temperature_k, target_angle_deg, in every mode
    - target_field_oe, in Angle+Field (its outer target)
    - measured_field_oe, temperature_k
    - measured_angle_deg, when the motor was read
    - 6221_current_rms_ma, 6221_frequency_hz
    - X and Y of each SR830, then of each Zurich demod that is enabled
    """
    columns = list(PPMS_CLEAN_LEADING_COLUMNS) + list(PPMS_CLEAN_TARGET_COLUMNS)
    outer = PPMS_CLEAN_OUTER_TARGET_COLUMNS.get(str(mode or ""))
    if outer is not None and outer not in columns:
        columns.append(outer)
    columns += ["measured_field_oe", "temperature_k"]
    if row.get("measured_angle_deg", "") != "":
        columns.append("measured_angle_deg")
    columns += ["6221_current_rms_ma", "6221_frequency_hz"]
    for name in row:
        match = _SR830_X.match(str(name))
        if match:
            columns += [name, f"{match.group(1)}_y_v"]
    for name, value in row.items():
        match = _ZURICH_ENABLED.match(str(name))
        if match and str(value) in ("1", "True"):
            columns += [f"{match.group(1)}_x_v", f"{match.group(1)}_y_v"]
    return columns


def ppms_clean_row(row: dict, columns, *, now: datetime_module.datetime | None = None) -> dict:
    """The clean CSV's cells for one full row (blank where the row has none)."""
    when = now or datetime_module.datetime.now()
    clean = {}
    for name in columns:
        if name == "time":
            clean[name] = when.strftime("%Y-%m-%d %H:%M:%S")
        else:
            clean[name] = row.get(name, "")
    return clean


# --- The plain-text log ---------------------------------------------------

_INDENT = "    "
_LIST_SHOWN = 12


def _text(value) -> str:
    if isinstance(value, float):
        return f"{value:.6g}"
    if isinstance(value, (list, tuple)):
        if not value:
            return "(none)"
        if len(value) > _LIST_SHOWN:
            # A long sequence (a scan's points) stays readable: its ends and
            # its length; every value is in the full CSV.
            head = ", ".join(_text(item) for item in value[:3])
            return f"{head}, ..., {_text(value[-1])} ({len(value)} values)"
        return ", ".join(_text(item) for item in value)
    if value is None or value == "":
        return "(blank)"
    return " ".join(str(value).split()) if "\n" not in str(value) else str(value)


def _flatten(details: dict, prefix: str = "") -> list[tuple[str, str]]:
    pairs = []
    for key, value in details.items():
        name = f"{prefix}{key}"
        if isinstance(value, dict):
            nested = _flatten(value, f"{name}.")
            pairs += nested if nested else [(name, "(none)")]
        else:
            pairs.append((name, _text(value)))
    return pairs


def _pairs(details: dict) -> str:
    return ", ".join(f"{name} = {value}" for name, value in _flatten(details))


def _sentence(name: str, details: dict) -> tuple[str, list[tuple[str, str]]]:
    """The event's line, and any "name = value" lines that follow it."""
    d = dict(details)
    if name == "run_prepared":
        settings = d.pop("settings", None) or {}
        head = f"Run prepared: {_text(d.get('file_name') or Path(str(d.get('run_folder', ''))).name)}"
        lines = [(k, _text(v)) for k, v in d.items() if k != "python_version"]
        if "python_version" in d:
            lines.append(("python_version", str(d["python_version"]).split()[0]))
        return head, lines + _flatten(settings, "settings.")
    if name == "note":
        return _text(d.get("text", "")), []
    if name == "scan_started":
        passes = d.pop("harmonic_passes", None)
        head = f"Scan started: {_text(d.pop('mode', ''))}, {_text(d.pop('points', ''))} points"
        if passes not in (None, ""):
            head += f", {passes} harmonic pass{'es' if passes != 1 else ''}"
        return head + (f" ({_pairs(d)})" if d else ""), []
    if name == "harmonic_pass":
        harmonics = d.pop("harmonics", {}) or {}
        head = f"Harmonic pass {_text(d.pop('harmonic_pass', ''))}"
        if harmonics:
            head += ": " + ", ".join(f"{k} harmonic {_text(v)}" for k, v in harmonics.items())
        return head + (f" ({_pairs(d)})" if d else ""), []
    if name == "field_step":
        head = (f"Outer field {_text(d.pop('index', ''))}/{_text(d.pop('count', ''))}: "
                f"{_text(d.pop('target_field_oe', ''))} Oe")
        return head + (f" ({_pairs(d)})" if d else ""), []
    if name == "sr830_range":
        lockin = _text(d.pop("lockin", "SR830"))
        before, after = d.pop("from_range", ""), d.pop("to_range", "")
        reason = d.pop("reason", "")
        wait = d.pop("wait_s", "")
        change = d.pop("change", "")
        head = (f"{lockin} range {_text(before)} -> {_text(after)}" if before != after
                else f"{lockin}: {_text(change)}")
        if reason:
            head += f" ({_text(reason)})"
        if wait not in ("", None):
            head += f"; readings wait {_text(wait)} s"
        return head + (f" ({_pairs(d)})" if d else ""), []
    if name == "stop_requested":
        return f"Stop requested: {_text(d.pop('button', ''))}" + (f" ({_pairs(d)})" if d else ""), []
    if name == "outputs_zeroed":
        return "Outputs at the end: " + (_pairs(d) if d else "(none)"), []
    if name == "plot_snapshots":
        files, status = d.pop("files", []), d.pop("status", "")
        error, reason = d.pop("error", ""), d.pop("reason", "")
        d.pop("saved", None)
        if status == "saved":
            head = f"Plot snapshot saved: {_text(files)}"
        else:
            head = f"Plot snapshot {_text(status)}" + (f": {_text(reason or error)}" if reason or error else "")
        return head + (f" ({_pairs(d)})" if d else ""), []
    if name == "run_finished":
        head = f"Run finished: {_text(d.pop('outcome', ''))}"
        return head + (f" ({_pairs(d)})" if d else ""), []
    return f"{name}" + (f": {_pairs(d)}" if d else ""), []


def ppms_log_text(name: str, details: dict, *, now: datetime_module.datetime | None = None) -> str:
    """One event of a run as plain text: "<date> <time>  <sentence>", then any
    "name = value" lines indented under it (the settings of run_prepared)."""
    when = (now or datetime_module.datetime.now()).strftime("%Y-%m-%d %H:%M:%S")
    head, lines = _sentence(name, details)
    head_lines = str(head).splitlines() or [""]
    text = f"{when}  {head_lines[0]}\n" + "".join(f"{_INDENT}{line}\n" for line in head_lines[1:])
    text += "".join(f"{_INDENT}{key} = {value}\n" for key, value in lines)
    return text


# --- The equipment log ----------------------------------------------------

# The instrument drivers' own connection lines, and the helium record's.  A
# scan's error that only mentions a connection ("... is not connected") is
# not one of them and stays in the run's log.
_CONNECTION_MESSAGES = (
    re.compile(r"(?<!not )\bconnected: "),
    re.compile(r"\bconnected (directly|by|through) "),
    re.compile(r"(?i)\bmock-connected\b|^\[PREVIEW\] Disconnected\b"),
    re.compile(r"\bdisconnected( \(|$)"),
)
_EQUIPMENT_MESSAGES = (
    re.compile(r"^(The current Python |MFLI network pre-check|The legacy LabOne 18\.12 bridge is unavailable)"),
    re.compile(r"^(PPMS )?He (history|trend)"),
)
# A line with one of these words tells of a fault or a stop, so it is the
# run's even when it ends like a connection line ("... failed: disconnected").
_FAULT_WORDS = re.compile(r"(?i)\b(fail|error|warning|stop|abort|cancel|lost\b|overload|timed? ?out)")


def ppms_is_equipment_message(message: str) -> bool:
    """A program-log line about the instruments' state (connections, the
    helium record) rather than about a run: it goes to the equipment log and
    is not a note of the run open at the time."""
    text = str(message)
    if any(pattern.search(text) for pattern in _EQUIPMENT_MESSAGES):
        return True
    return not _FAULT_WORDS.search(text) and any(
        pattern.search(text) for pattern in _CONNECTION_MESSAGES
    )


_EQUIPMENT_LOCK = threading.Lock()


def append_equipment_log(directory, message: str, *, now: datetime_module.datetime | None = None) -> bool:
    """Append one dated line to the equipment log in ``directory``; best
    effort (False when it could not be written), as a log must never stop the
    program."""
    when = (now or datetime_module.datetime.now()).strftime("%Y-%m-%d %H:%M:%S")
    line = f"{when}  {' '.join(str(message).split())}\n"
    try:
        path = Path(directory) / PPMS_EQUIPMENT_LOG_FILENAME
        with _EQUIPMENT_LOCK, path.open("a", encoding="utf-8") as handle:
            handle.write(line)
        return True
    except Exception:
        return False


def ppms_run_files_text(recorder) -> str:
    """The run's files, for the program log: "<name>.csv, details/<name>_full.csv
    and details/<name>.log" (just the CSV and the log for a plain recorder)."""
    directory = Path(recorder.directory)

    def shown(path) -> str:
        path = Path(path)
        try:
            return path.relative_to(directory).as_posix()
        except ValueError:
            return path.name

    clean = getattr(recorder, "clean_csv_path", None)
    files = ([shown(clean)] if clean is not None else []) + [shown(recorder.csv_path), shown(recorder.log_path)]
    return ", ".join(files[:-1]) + " and " + files[-1]

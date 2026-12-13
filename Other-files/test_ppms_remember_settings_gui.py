"""The PPMS program remembers its last settings and named presets across a
real close and restart (user, 2026-12-12).

Each "session" is the real program (AppShell in preview mode, no instrument)
in a Python process of its own: the test types into the boxes, picks from
the drop-downs and presses the buttons, closes the window the way the user
does (Exit confirmed), and the next process starts the program again from
the same settings folder.  Every dialog is answered by the test and noted.

What the user asked for, as checked here:
- the Connections and Measure boxes come back after a restart;
- a preset saved by "Save…" fills the Scan and Manual boxes when chosen;
- choosing a preset or restoring never connects, sets or starts anything;
- a box changed after choosing a preset shows "edited" and the saved
  preset stays as it was until "Save…" with its name is confirmed;
- a broken settings file is kept aside and reported, never silently lost;
- a settings file that cannot be written is reported at close, and the old
  one is kept.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import traceback
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
PRESET = "30-70 K 15 kOe"
SESSION_TIMEOUT_S = 180


# --- the child: one start of the program ---


class Session:
    """The program, started once; answers its dialogs as scripted."""

    def __init__(self, settings_dir: Path, scratch_dir: Path) -> None:
        import tkinter as tk
        from tkinter import filedialog, messagebox, simpledialog

        from transport.ppms import preview as preview_mod
        from transport.ppms.app_shell import AppShell

        self.tk = tk
        self.dialogs: list[list[str]] = []
        self.yes_answers: dict[str, list[bool]] = {}
        self.names: list[str | None] = []
        self.folders: list[str] = []
        self.name_prompts: list[str] = []
        self.snapshots: dict[str, dict] = {}
        self.errors: list[str] = []

        def note(kind):
            def show(title, message=None, **_options):
                self.dialogs.append([kind, str(title), str(message)])
                return "ok"
            return show

        def askyesno(title, message=None, **_options):
            self.dialogs.append(["askyesno", str(title), str(message)])
            answers = self.yes_answers.get(str(title))
            if answers:
                return answers.pop(0)
            return str(title) == "Close the PPMS program"

        def askstring(title, prompt, initialvalue=None, **_options):
            self.dialogs.append(["askstring", str(title), str(prompt)])
            self.name_prompts.append(str(initialvalue or ""))
            return self.names.pop(0) if self.names else None

        messagebox.showinfo = note("showinfo")
        messagebox.showwarning = note("showwarning")
        messagebox.showerror = note("showerror")
        messagebox.askyesno = askyesno
        simpledialog.askstring = askstring

        def askdirectory(**options):
            self.dialogs.append(["askdirectory", str(options.get("title")), ""])
            return self.folders.pop(0) if self.folders else ""

        filedialog.askdirectory = askdirectory

        self.root = tk.Tk()
        self.root.withdraw()
        config = preview_mod.PreviewConfig(
            scratch_dir=scratch_dir, source_revision="settings-test", mock_connected=False
        )
        self.app = AppShell(self.root, preview_config=config, settings_dir=settings_dir)
        self.panel = self.app.ppms_panel
        self.scratch_dir = scratch_dir
        self.settings_dir = settings_dir

    # --- what the user does ---

    def update(self) -> None:
        """Let the window handle the action (and its log lines) as it would
        between two clicks."""
        end = time.monotonic() + 0.3
        while time.monotonic() < end:
            self.root.update()
            time.sleep(0.02)

    def type(self, variable, text) -> None:
        variable.set(text)
        self.update()

    def choose(self, combo, text: str) -> None:
        values = list(self.root.tk.splitlist(combo.cget("values")))
        if text not in values:
            raise AssertionError(f"{text!r} is not in the drop-down {values}")
        combo.set(text)
        combo.event_generate("<<ComboboxSelected>>")
        self.update()

    def press(self, button) -> None:
        if "disabled" in button.state():
            raise AssertionError(f"{button.cget('text')!r} is greyed out")
        button.invoke()
        self.update()

    def presets_on_disk(self) -> dict:
        path = self.settings_dir / "PPMS_presets.json"
        if not path.exists():
            return {}
        content = json.loads(path.read_text(encoding="utf-8"))
        return {name: entry["values"] for name, entry in content["presets"].items()}

    def snapshot(self, name: str) -> None:
        panel = self.panel
        state = self.app.state
        log = self.app.log_text.get("1.0", "end-1c")
        self.snapshots[name] = {
            "values": panel._ppms_values(panel._ppms_last_fields()),
            # The name in the box, and "(edited)" when "edited" shows
            # under the row's name.
            "preset_shown": panel.ppms_preset_shown_var.get()
            + (" (edited)" if panel.ppms_preset_is_edited else ""),
            "preset_caption": panel.ppms_preset_caption_var.get(),
            # The drop-down without its last line, "Choose folder…".
            "preset_names": list(
                self.root.tk.splitlist(panel.ppms_preset_combo.cget("values"))
            )[:-1],
            "preset_list_last": list(
                self.root.tk.splitlist(panel.ppms_preset_combo.cget("values"))
            )[-1],
            "presets_on_disk": self.presets_on_disk(),
            "outer_rows_shown": len(panel.ppms_scan_card.grid_slaves(row=4)),
            "row_name": panel.ppms_scan_row_name_var.get(),
            "scan_running": bool(state.scan_running),
            "run_folder": str(state.run_folder or ""),
            "ppms_connected": bool(state.ppms_environment_controller.connected),
            "instruments_connected": sorted(
                key
                for key, controller in state.ppms_instrument_controllers.items()
                if getattr(controller, "connected", False)
            ),
            "zurich_connected": bool(getattr(state.zurich_controller, "mfli_connected", False)),
            "log": log,
            "dialogs": [list(entry) for entry in self.dialogs],
        }

    def close(self) -> None:
        self.app.request_close()

    def run(self, steps) -> dict:
        def go():
            try:
                steps(self)
            except BaseException:
                self.errors.append(traceback.format_exc())
            try:
                self.close()
            except BaseException:
                self.errors.append(traceback.format_exc())
                self.root.destroy()

        # After the start-up warnings (shown 800 ms after start).
        self.root.after(1500, go)
        self.root.after(SESSION_TIMEOUT_S * 1000 - 20000, self.root.destroy)
        self.root.mainloop()
        return {
            "snapshots": self.snapshots,
            "dialogs": self.dialogs,
            "errors": self.errors,
            "name_prompts": self.name_prompts,
        }


def steps_first_start(s: Session) -> None:
    p = s.panel
    s.snapshot("start")
    # Connections page.
    s.type(p.ppms_host_var, "192.168.10.20")
    s.type(p.ppms_port_var, 50123)
    s.type(p.ppms_resource_vars["6221"], "GPIB0::12::INSTR")
    s.type(p.ppms_lockin_selection["zurich"], False)
    # Measure page: the Scan card.
    s.choose(p.ppms_scan_mode_combo, "Field+Temperature")
    for variable, text in zip(p.ppms_simple_range, ("-15000", "15000", "1000")):
        s.type(variable, text)
    for variable, text in zip(p.ppms_temperature_scan_range, ("30", "70", "10")):
        s.type(variable, text)
    s.type(p.ppms_field_scan_stable_var, "5")
    s.type(p.ppms_save_folder_var, str(s.scratch_dir / "data"))
    s.type(p.ppms_file_name_var, "sampleA")
    s.snapshot("typed")
    # Save it as a preset.
    s.names.append(PRESET)
    s.press(p.ppms_preset_save_button)
    s.snapshot("preset_saved")
    # A change for this run only.
    s.type(p.ppms_simple_range[2], "500")
    s.snapshot("edited")


def steps_second_start(s: Session) -> None:
    p = s.panel
    s.snapshot("start")
    # Back to the preset as saved.
    s.choose(p.ppms_preset_combo, PRESET)
    s.snapshot("preset_chosen")
    # Change the step and try to save over the preset: first "No".
    s.type(p.ppms_simple_range[2], "2000")
    s.yes_answers["Replace preset"] = [False]
    s.names.append(PRESET)
    s.press(p.ppms_preset_save_button)
    s.snapshot("replace_declined")
    s.yes_answers["Replace preset"] = [True]
    s.names.append(PRESET)
    s.press(p.ppms_preset_save_button)
    s.snapshot("replaced")
    # A second preset, in another mode.
    s.choose(p.ppms_scan_mode_combo, "Field")
    for variable, text in zip(p.ppms_simple_range, ("0", "90000", "5000")):
        s.type(variable, text)
    s.names.append("Field only")
    s.press(p.ppms_preset_save_button)
    s.snapshot("second_saved")
    # Back to the first.
    s.choose(p.ppms_preset_combo, PRESET)
    s.snapshot("first_again")


def steps_third_start(s: Session) -> None:
    p = s.panel
    s.snapshot("start")
    s.choose(p.ppms_preset_combo, "Field only")
    s.yes_answers["Delete preset"] = [True]
    s.press(p.ppms_preset_delete_button)
    s.snapshot("deleted")


def steps_just_look(s: Session) -> None:
    s.snapshot("start")


def steps_change_host(s: Session) -> None:
    s.snapshot("start")
    s.type(s.panel.ppms_host_var, "10.0.0.99")


LONG_PRESET = "Long name " + "x" * 50  # the 60 characters a name may have


def layout_widths(s: Session) -> dict:
    """The widths of the left column, its cards and the Connections card,
    each measured with its own page shown."""
    p = s.panel
    widths = {}
    for tab in s.app.notebook.tabs():
        s.app.notebook.select(tab)
        s.update()
        for name, widget in (
            ("left column", p.ppms_left_holder),
            ("Scan card", p.ppms_scan_card),
            ("Connections card", p.ppms_connections_frame),
        ):
            if widget.winfo_ismapped():
                widths[name] = int(widget.winfo_width())
    return widths


def steps_fixed_layout(s: Session) -> None:
    """Long values everywhere; the layout must not move (user, 2026-12-13:
    "要求ui是规定的，如果长度大于输入框长度可以隐藏")."""
    p = s.panel
    s.root.deiconify()
    s.root.geometry("1400x900+0+0")
    s.update()
    s.snapshots["fixed_width_px"] = {"value": getattr(p, "ppms_left_width_px", None)}
    s.snapshots["widths_start"] = layout_widths(s)
    s.names.append(LONG_PRESET)
    s.press(p.ppms_preset_save_button)
    s.choose(p.ppms_preset_combo, LONG_PRESET)
    s.type(p.ppms_simple_range[2], "500")  # shows "edited"
    s.type(p.ppms_save_folder_var, str(s.scratch_dir / ("very long folder name " * 8)))
    s.type(p.ppms_file_name_var, "a very long file name " * 6)
    s.type(p.ppms_host_var, "192.168.100.200 a very long host name typed by hand")
    for key in p.ppms_resource_vars:
        s.type(p.ppms_resource_vars[key], f"GPIB0::{key}::INSTR with a long note " * 3)
    for variable in p.ppms_device_connection_vars.values():
        s.type(variable, "A very long status message from the instrument " * 3)
    s.type(p.ppms_simple_range[0], "-150000000000000000000000000")
    s.snapshots["widths_long"] = layout_widths(s)
    for mode in s.root.tk.splitlist(p.ppms_scan_mode_combo.cget("values")):
        s.choose(p.ppms_scan_mode_combo, mode)
        s.snapshots[f"widths_mode_{mode}"] = layout_widths(s)


def steps_my_folder(s: Session) -> None:
    """Choose a folder of one's own, save a preset there."""
    p = s.panel
    s.snapshot("start")
    mine = s.scratch_dir / "Jack presets"
    mine.mkdir(exist_ok=True)
    s.folders.append(str(mine))
    s.choose(p.ppms_preset_combo, "Choose folder…")
    s.snapshot("folder_chosen")
    s.type(p.ppms_simple_range[2], "250")
    s.names.append("Jack 250")
    s.press(p.ppms_preset_save_button)
    s.snapshot("saved_in_my_folder")


def steps_folder_cancelled(s: Session) -> None:
    p = s.panel
    s.snapshot("start")
    s.choose(p.ppms_preset_combo, "Choose folder…")  # the picker is cancelled
    s.snapshot("cancelled")


STEPS = {
    "my_folder": steps_my_folder,
    "folder_cancelled": steps_folder_cancelled,
    "fixed_layout": steps_fixed_layout,
    "first": steps_first_start,
    "second": steps_second_start,
    "third": steps_third_start,
    "look": steps_just_look,
    "change_host": steps_change_host,
}


def child_main(argv: list[str]) -> int:
    kind, settings_dir, scratch_dir, out, *flags = argv
    if "fail_writes" in flags:
        # The settings folder cannot be written (as a folder the user may
        # not change); only the settings files are refused.
        import transport.ppms.settings as settings_mod

        def refuse(path, _payload):
            raise settings_mod.SettingsError(
                f"Could not write {path}: [Errno 13] Permission denied (test)"
            )

        settings_mod.write_json_atomic = refuse
    session = Session(Path(settings_dir), Path(scratch_dir))
    result = session.run(STEPS[kind])
    Path(out).write_text(json.dumps(result, indent=2), encoding="utf-8")
    return 0


# --- the test: starts the program again and again ---


class RememberSettingsAcrossRestarts(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        base = Path(self._tmp.name)
        self.settings_dir = base / "program folder"
        self.settings_dir.mkdir()
        self.scratch_dir = base / "scratch"
        self.scratch_dir.mkdir()
        self.runs = 0

    def tearDown(self):
        self._tmp.cleanup()

    def start_program(self, kind: str, *flags: str) -> dict:
        self.runs += 1
        out = Path(self._tmp.name) / f"session{self.runs}.json"
        env = dict(os.environ)
        env["PYTHONPATH"] = os.pathsep.join(
            [str(REPO_ROOT), env.get("PYTHONPATH", "")]
        ).rstrip(os.pathsep)
        completed = subprocess.run(
            [sys.executable, str(Path(__file__).resolve()), "--session", kind,
             str(self.settings_dir), str(self.scratch_dir), str(out), *flags],
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=SESSION_TIMEOUT_S,
        )
        if completed.returncode != 0 or not out.exists():
            self.fail(
                f"the program ({kind}) ended with {completed.returncode}\n"
                f"stdout:\n{completed.stdout[-4000:]}\nstderr:\n{completed.stderr[-4000:]}"
            )
        result = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(result["errors"], [], "\n".join(result["errors"]))
        return result

    def last_file(self) -> dict:
        return json.loads((self.settings_dir / "PPMS_last_settings.json").read_text(encoding="utf-8"))

    def presets_file(self) -> dict:
        return json.loads((self.settings_dir / "PPMS_presets.json").read_text(encoding="utf-8"))

    def assertNothingStarted(self, snapshot):
        self.assertFalse(snapshot["scan_running"])
        self.assertEqual(snapshot["run_folder"], "")
        self.assertFalse(snapshot["ppms_connected"])
        self.assertEqual(snapshot["instruments_connected"], [])
        self.assertFalse(snapshot["zurich_connected"])

    def test_close_restart_presets(self):
        # 1. First start: nothing remembered yet; type, save a preset, edit.
        first = self.start_program("first")
        shots = first["snapshots"]
        self.assertEqual(shots["start"]["preset_shown"], "")
        self.assertEqual(shots["start"]["preset_names"], [])
        self.assertFalse([d for d in first["dialogs"] if d[0] in ("showwarning", "showerror")],
                         first["dialogs"])
        self.assertEqual(shots["preset_saved"]["preset_shown"], PRESET)
        self.assertEqual(shots["preset_saved"]["preset_names"], [PRESET])
        self.assertEqual(shots["edited"]["preset_shown"], f"{PRESET} (edited)")
        self.assertEqual(first["name_prompts"], [""])
        preset = self.presets_file()["presets"][PRESET]["values"]
        self.assertEqual(preset["scan.mode"], "Field+Temperature")
        self.assertEqual(preset["scan.sweep.step"], "1000", "the edit did not change the preset")
        self.assertEqual(preset["scan.outer_temperature.start"], "30")
        self.assertNotIn("connections.ppms_host", preset, "a preset holds the scan, not the address")
        last = self.last_file()["values"]
        self.assertEqual(last["connections.ppms_host"], "192.168.10.20")
        self.assertEqual(last["connections.ppms_port"], 50123)
        self.assertEqual(last["scan.sweep.step"], "500")
        self.assertEqual(last["preset.selected"], PRESET)
        self.assertNothingStarted(shots["edited"])

        # 2. Restart: everything is back, nothing is connected or started.
        second = self.start_program("second")
        shots = second["snapshots"]
        start = shots["start"]["values"]
        self.assertEqual(start["connections.ppms_host"], "192.168.10.20")
        self.assertEqual(start["connections.ppms_port"], 50123)
        self.assertEqual(start["connections.resource.6221"], "GPIB0::12::INSTR")
        self.assertFalse(start["lockin.zurich.measure"])
        self.assertEqual(start["scan.mode"], "Field+Temperature")
        self.assertEqual(
            [start[f"scan.sweep.{part}"] for part in ("start", "end", "step")],
            ["-15000", "15000", "500"],
        )
        self.assertEqual(start["scan.outer_temperature.end"], "70")
        self.assertEqual(start["scan.settle_s"], "5")
        self.assertEqual(start["save.file_name"], "sampleA")
        self.assertEqual(start["save.folder"], str(self.scratch_dir / "data"))
        self.assertGreater(shots["start"]["outer_rows_shown"], 0, "the temperature row is shown")
        self.assertEqual(shots["start"]["preset_shown"], f"{PRESET} (edited)")
        self.assertIn("settings from the last session filled in", shots["start"]["log"])
        self.assertNothingStarted(shots["start"])
        # Choosing the preset puts its values back, and starts nothing.
        chosen = shots["preset_chosen"]
        self.assertEqual(chosen["values"]["scan.sweep.step"], "1000")
        self.assertEqual(chosen["preset_shown"], PRESET)
        self.assertEqual(chosen["values"]["connections.ppms_host"], "192.168.10.20")
        self.assertIn("nothing was set or started", chosen["log"])
        self.assertNothingStarted(chosen)
        # Replace answered "No": the preset is as it was.
        self.assertEqual(shots["replace_declined"]["preset_shown"], f"{PRESET} (edited)")
        self.assertEqual(shots["replace_declined"]["presets_on_disk"][PRESET]["scan.sweep.step"], "1000")
        self.assertEqual(shots["replaced"]["presets_on_disk"][PRESET]["scan.sweep.step"], "2000")
        self.assertEqual(second["name_prompts"][0], PRESET, "Save… offers the chosen name")
        replace_questions = [d for d in second["dialogs"] if d[1] == "Replace preset"]
        self.assertEqual(len(replace_questions), 2)
        self.assertEqual(shots["replaced"]["preset_shown"], PRESET)
        self.assertEqual(shots["second_saved"]["preset_names"], [PRESET, "Field only"])
        again = shots["first_again"]
        self.assertEqual(again["values"]["scan.mode"], "Field+Temperature")
        self.assertEqual(again["values"]["scan.sweep.step"], "2000")
        self.assertGreater(again["outer_rows_shown"], 0)
        self.assertEqual(shots["second_saved"]["outer_rows_shown"], 0)
        self.assertNothingStarted(again)
        presets = self.presets_file()["presets"]
        self.assertEqual(presets[PRESET]["values"]["scan.sweep.step"], "2000")
        self.assertEqual(presets["Field only"]["values"]["scan.mode"], "Field")

        # 3. Restart: both presets are there; delete one.
        third = self.start_program("third")
        shots = third["snapshots"]
        self.assertEqual(shots["start"]["preset_names"], [PRESET, "Field only"])
        self.assertEqual(shots["start"]["preset_shown"], PRESET)
        self.assertEqual(shots["deleted"]["preset_names"], [PRESET])
        self.assertEqual(shots["deleted"]["preset_shown"], "")
        self.assertEqual(shots["deleted"]["values"]["scan.mode"], "Field", "the boxes keep what they show")
        self.assertEqual(list(self.presets_file()["presets"]), [PRESET])

        # 4. A broken last-settings file: kept aside, reported, presets kept.
        (self.settings_dir / "PPMS_last_settings.json").write_text('{"format": 1, "values": {', encoding="utf-8")
        broken = self.start_program("look")
        warnings = [d for d in broken["dialogs"] if d[0] == "showwarning"]
        self.assertEqual(len(warnings), 1, broken["dialogs"])
        self.assertEqual(warnings[0][1], "PPMS settings")
        kept = sorted(p.name for p in self.settings_dir.glob("PPMS_last_settings.json.bad-*"))
        self.assertEqual(len(kept), 1)
        self.assertIn(kept[0], warnings[0][2])
        self.assertEqual(broken["snapshots"]["start"]["preset_names"], [PRESET])
        self.assertNotEqual(broken["snapshots"]["start"]["values"]["connections.ppms_host"], "192.168.10.20")
        self.assertIn("connections.ppms_host", self.last_file()["values"], "a fresh file at close")

        # 5. The folder cannot be written at close: said so, old file kept.
        before = (self.settings_dir / "PPMS_last_settings.json").read_bytes()
        failed = self.start_program("change_host", "fail_writes")
        warnings = [d for d in failed["dialogs"] if d[0] == "showwarning"]
        self.assertEqual([d[1] for d in warnings], ["PPMS settings not saved"], failed["dialogs"])
        self.assertIn("Permission denied", warnings[0][2])
        self.assertEqual((self.settings_dir / "PPMS_last_settings.json").read_bytes(), before)
        leftovers = [p.name for p in self.settings_dir.iterdir() if p.name.endswith(".tmp")]
        self.assertEqual(leftovers, [])

        # 6. And the next start comes up with the settings saved before.
        after = self.start_program("look")
        self.assertNotEqual(after["snapshots"]["start"]["values"]["connections.ppms_host"], "10.0.0.99")
        self.assertFalse([d for d in after["dialogs"] if d[0] == "showwarning"])

    def test_each_user_sees_the_presets_of_their_folder(self):
        """User, 2026-12-13: choose a folder, the drop-down lists only the
        presets in it, Save… saves there, and the folder is remembered."""
        self.start_program("first")  # PRESET, saved beside the program
        mine = self.start_program("my_folder")
        shots = mine["snapshots"]
        self.assertEqual(shots["start"]["preset_names"], [PRESET])
        self.assertEqual(shots["start"]["preset_list_last"], "Choose folder…")
        self.assertEqual(shots["start"]["preset_caption"], "edited · program folder")
        chosen = shots["folder_chosen"]
        self.assertEqual(chosen["preset_names"], [])
        self.assertEqual(chosen["preset_shown"], "")
        self.assertEqual(chosen["preset_caption"], "Jack presets")
        self.assertEqual(chosen["values"], shots["start"]["values"], "no box changed")
        self.assertNothingStarted(chosen)
        self.assertEqual(shots["saved_in_my_folder"]["preset_names"], ["Jack 250"])
        my_file = self.scratch_dir / "Jack presets" / "PPMS_presets.json"
        self.assertIn("Jack 250", json.loads(my_file.read_text(encoding="utf-8"))["presets"])
        beside = json.loads(
            (self.settings_dir / "PPMS_presets.json").read_text(encoding="utf-8")
        )["presets"]
        self.assertEqual(sorted(beside), [PRESET], "the program folder's presets untouched")
        # Next start: the same folder, its presets only.
        again = self.start_program("look")["snapshots"]["start"]
        self.assertEqual(again["preset_names"], ["Jack 250"])
        self.assertEqual(again["preset_shown"], "Jack 250")
        self.assertEqual(again["preset_caption"], "Jack presets")
        # A cancelled picker changes nothing.
        cancelled = self.start_program("folder_cancelled")["snapshots"]
        self.assertEqual(cancelled["cancelled"]["preset_names"], ["Jack 250"])
        self.assertEqual(cancelled["cancelled"]["preset_shown"], "Jack 250")
        # The folder is gone (a network drive): said, and still remembered.
        import shutil

        shutil.move(str(self.scratch_dir / "Jack presets"), str(self.scratch_dir / "away"))
        gone = self.start_program("look")
        warnings = [d for d in gone["dialogs"] if d[0] == "showwarning"]
        self.assertEqual(len(warnings), 1, gone["dialogs"])
        self.assertIn("Jack presets", warnings[0][2])
        self.assertEqual(gone["snapshots"]["start"]["preset_names"], [PRESET])
        self.assertIn("Jack presets", self.last_file()["values"]["preset.folder"])

    def test_long_values_do_not_move_the_layout(self):
        """The left column and the Connections card keep their width when
        every box holds a very long value; what is too long is cut."""
        result = self.start_program("fixed_layout")
        shots = result["snapshots"]
        start = shots["widths_start"]
        self.assertEqual(
            sorted(start), ["Connections card", "Scan card", "left column"], start
        )
        self.assertEqual(start["left column"], shots["fixed_width_px"]["value"])
        for name, widths in shots.items():
            if name.startswith("widths_"):
                self.assertEqual(widths, start, name)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--session":
        sys.path.insert(0, str(REPO_ROOT))
        sys.exit(child_main(sys.argv[2:]))
    unittest.main()

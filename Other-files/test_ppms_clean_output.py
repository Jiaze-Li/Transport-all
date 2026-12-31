"""The PPMS run folder after the output cleanup (user, 2026-12-12: "给太多的数据
和没有数据是一样的"): <name>.csv with the core columns, details/ with the full
CSV and a plain-text log, and an equipment log beside the program.

Window-free: no Tk window, no instrument."""
import csv
import datetime
import shutil
import sys
import tempfile
import types
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE.parent) not in sys.path:
    sys.path.insert(0, str(_HERE.parent))
import transport.ppms.ui.dialogs as dialogs
from transport.ppms import output
from transport.ppms.app_shell import AppShell

WHEN = datetime.datetime(2026, 12, 12, 15, 4, 5)


def full_row(**extra):
    row = {
        "elapsed_s": "1.5", "loop": "1", "point": "1", "harmonic_pass": "1",
        "target_field_oe": "100", "measured_field_oe": "99.8",
        "target_temperature_k": "10", "temperature_k": "10.01",
        "measured_angle_deg": "", "6221_current_rms_ma": "0.1", "6221_frequency_hz": "17.77",
        "sr830_1_x_v": "1e-6", "sr830_1_y_v": "2e-7", "sr830_1_r_v": "1.02e-6",
        "sr830_2_x_v": "3e-6", "sr830_2_y_v": "4e-7",
        "zurich_demod1_enabled": "1", "zurich_demod1_x_v": "5e-6", "zurich_demod1_y_v": "6e-7",
        "zurich_demod2_enabled": "0", "zurich_demod2_x_v": "", "zurich_demod2_y_v": "",
        "range_wait_s": "0",
    }
    row.update(extra)
    return row


class CleanColumnTests(unittest.TestCase):

    def test_a_single_variable_scan(self):
        self.assertEqual(output.ppms_clean_columns(full_row(), "Field"), [
            "time", "elapsed_s", "loop", "point",
            "harmonic_pass", "target_temperature_k", "target_angle_deg",
            "measured_field_oe", "temperature_k",
            "6221_current_rms_ma", "6221_frequency_hz",
            "sr830_1_x_v", "sr830_1_y_v", "sr830_2_x_v", "sr830_2_y_v",
            "zurich_demod1_x_v", "zurich_demod1_y_v"])

    def test_every_mode_has_the_same_core_columns(self):
        from transport.ppms.engine.planning import PPMS_SCAN_MODES
        for mode in PPMS_SCAN_MODES:
            with self.subTest(mode=mode):
                columns = output.ppms_clean_columns(full_row(), mode)
                self.assertEqual(columns[:7], ["time", "elapsed_s", "loop", "point", "harmonic_pass",
                                               "target_temperature_k", "target_angle_deg"])
                for name in ("measured_field_oe", "temperature_k", "6221_current_rms_ma",
                             "sr830_1_x_v", "sr830_1_y_v"):
                    self.assertIn(name, columns)
                self.assertNotIn("sr830_1_r_v", columns)
                self.assertNotIn("range_wait_s", columns)

    def test_the_targets_are_in_every_mode(self):
        """SpinLab's 3-omega rule reads harmonic_pass, target_temperature_k
        and target_angle_deg from the clean CSV, in every scan mode (user,
        2026-12-12); Angle+Field adds its outer target field."""
        from transport.ppms.engine.planning import PPMS_SCAN_MODES
        for mode in PPMS_SCAN_MODES:
            with self.subTest(mode=mode):
                columns = output.ppms_clean_columns(full_row(), mode, harmonic_passes=1)
                for name in ("harmonic_pass", "target_temperature_k", "target_angle_deg"):
                    self.assertEqual(columns.count(name), 1, name)
                self.assertEqual("target_field_oe" in columns, mode == "Angle+Field")
        columns = output.ppms_clean_columns(full_row(), "Angle+Field")
        self.assertEqual(columns[7], "target_field_oe")
        row = output.ppms_clean_row(full_row(target_angle_deg="45"), columns, now=WHEN)
        self.assertEqual((row["harmonic_pass"], row["target_temperature_k"], row["target_angle_deg"]),
                         ("1", "10", "45"))
        row = output.ppms_clean_row({k: v for k, v in full_row().items() if k != "target_angle_deg"},
                                    columns, now=WHEN)
        self.assertEqual(row["target_angle_deg"], "", "blank where the run had none")

    def test_harmonic_passes_and_the_motor(self):
        columns = output.ppms_clean_columns(full_row(measured_angle_deg="30"), "Angle", harmonic_passes=2)
        self.assertEqual(columns[4], "harmonic_pass")
        self.assertIn("measured_angle_deg", columns)
        self.assertIn("harmonic_pass", output.ppms_clean_columns(full_row(), "Field", harmonic_passes=1),
                      "one pass too (SpinLab reads it)")

    def test_a_clean_row(self):
        columns = ["time", "point", "sr830_1_x_v", "missing"]
        self.assertEqual(output.ppms_clean_row(full_row(), columns, now=WHEN),
                         {"time": "2026-12-12 15:04:05", "point": "1", "sr830_1_x_v": "1e-6", "missing": ""})


class LogTextTests(unittest.TestCase):

    def text(self, name, **details):
        return output.ppms_log_text(name, details, now=WHEN)

    def test_settings_come_first_one_per_line(self):
        text = self.text("run_prepared", file_name="B1", program="Transport_PPMS.py",
                         settings={"mode": "Field", "field": {"sequence_oe": list(range(20))}})
        self.assertTrue(text.startswith("2026-12-12 15:04:05  Run prepared: B1\n"))
        self.assertIn("    program = Transport_PPMS.py\n", text)
        self.assertIn("    settings.mode = Field\n", text)
        self.assertIn("    settings.field.sequence_oe = 0, 1, 2, ..., 19 (20 values)\n", text)

    def test_a_range_change_says_old_new_reason_and_wait(self):
        text = self.text("sr830_range", lockin="SR830-1", from_range="1 mV", to_range="2 mV",
                         reason="overload", change="SENS 17->18 (overload)", wait_s=0.3)
        self.assertEqual(text, "2026-12-12 15:04:05  SR830-1 range 1 mV -> 2 mV (overload); readings wait 0.3 s\n")

    def test_other_events_read_as_sentences(self):
        self.assertEqual(self.text("scan_started", mode="Field", points=21, harmonic_passes=1),
                         "2026-12-12 15:04:05  Scan started: Field, 21 points, 1 harmonic pass\n")
        self.assertEqual(self.text("stop_requested", button="Stop"),
                         "2026-12-12 15:04:05  Stop requested: Stop\n")
        self.assertEqual(self.text("note", text="SR830-1 overload"),
                         "2026-12-12 15:04:05  SR830-1 overload\n")
        self.assertIn("Run finished: completed", self.text("run_finished", outcome="completed", points=21))
        self.assertNotIn("{", self.text("outputs_zeroed", **{"6221": "zeroed"}))


class EquipmentLogTests(unittest.TestCase):

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder, True)

    def test_connections_and_helium_are_equipment(self):
        for text in ("PPMS MultiVu connected: 127.0.0.1:5000", "SR830-1 disconnected",
                     "[PREVIEW] Disconnected all", "PPMS He history saved", "6221 mock-connected"):
            with self.subTest(text=text):
                self.assertTrue(output.ppms_is_equipment_message(text))
        # What a run needs to know stays in its log: faults and stops, also
        # those that speak of a connection.
        for text in ("Zurich MFLI is not connected: check it", "SR830-1 overload", "Scan started",
                     "SR830-1 read failed: the connection was lost", "PPMS rotator status unavailable: timeout",
                     "PPMS scan stopped: 6221 is not connected", "PPMS scan failed: SR830-1 disconnected",
                     "PPMS Field scan error: 6221 connected by another program"):
            with self.subTest(text=text):
                self.assertFalse(output.ppms_is_equipment_message(text))

    def test_lines_are_appended_with_their_time(self):
        self.assertTrue(output.append_equipment_log(self.folder, "A connected: x", now=WHEN))
        self.assertTrue(output.append_equipment_log(self.folder, "B\nconnected: y", now=WHEN))
        self.assertEqual((self.folder / output.PPMS_EQUIPMENT_LOG_FILENAME).read_text(encoding="utf-8"),
                         "2026-12-12 15:04:05  A connected: x\n2026-12-12 15:04:05  B connected: y\n")
        self.assertFalse(output.append_equipment_log(self.folder / "missing", "x"))

    def test_the_shell_sends_equipment_lines_there_and_not_into_the_run(self):
        notes, shown = [], []
        shell = types.SimpleNamespace(
            preview_config=types.SimpleNamespace(scratch_dir=str(self.folder)),
            state=types.SimpleNamespace(record_note=notes.append),
            post_ui=lambda callback: callback(), append_log=shown.append)
        shell.equipment_log_directory = lambda: AppShell.equipment_log_directory(shell)
        AppShell.thread_log(shell, "PPMS MultiVu connected: 127.0.0.1:5000")
        AppShell.thread_log(shell, "SR830-1 overload")
        self.assertEqual(shown, ["PPMS MultiVu connected: 127.0.0.1:5000", "SR830-1 overload"])
        self.assertEqual(notes, ["SR830-1 overload"])
        self.assertIn("PPMS MultiVu connected", (self.folder / output.PPMS_EQUIPMENT_LOG_FILENAME).read_text())


class RunFolderTests(unittest.TestCase):

    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder, True)

    def test_the_folder_the_clean_csv_and_the_log(self):
        recorder = dialogs.ScanRunRecorder(self.folder, "PPMS", "B1", {"mode": "Angle+Field"})
        recorder.set_clean_layout("Angle+Field", 1)
        recorder.append_row(full_row(measured_angle_deg="26"))
        recorder.event("sr830_range", lockin="SR830-1", from_range="1 mV", to_range="2 mV",
                       reason="overload", change="SENS 17->18 (overload)", wait_s=0.3)
        recorder.close("completed")
        run = self.folder / "B1"
        self.assertEqual(sorted(p.name for p in run.iterdir()), ["B1.csv", "details"])
        self.assertEqual(sorted(p.name for p in (run / "details").iterdir()), ["B1.log", "B1_full.csv"])
        with (run / "B1.csv").open(encoding="utf-8-sig", newline="") as handle:
            (clean,) = list(csv.DictReader(handle))
        self.assertEqual(list(clean)[4:12], ["harmonic_pass", "target_temperature_k", "target_angle_deg",
                                             "target_field_oe", "measured_field_oe", "temperature_k",
                                             "measured_angle_deg", "6221_current_rms_ma"])
        self.assertEqual((clean["target_field_oe"], clean["measured_angle_deg"]), ("100", "26"))
        with (run / "details" / "B1_full.csv").open(encoding="utf-8-sig", newline="") as handle:
            header = next(csv.reader(handle))
        self.assertIn("range_wait_s", header)
        self.assertIn("sr830_1_r_v", header)
        log = (run / "details" / "B1.log").read_text(encoding="utf-8")
        self.assertIn("  Run prepared: B1\n", log)
        self.assertIn("  SR830-1 range 1 mV -> 2 mV (overload); readings wait 0.3 s\n", log)
        self.assertIn("  Run finished: completed", log)
        self.assertEqual([e["event"] for e in recorder.events], ["run_prepared", "sr830_range", "run_finished"])
        self.assertEqual(output.ppms_run_files_text(recorder),
                         "B1.csv, details/B1_full.csv and details/B1.log")

    def test_the_bom_is_written_once_however_many_rows(self):
        """Every row opens both CSVs again with utf-8-sig; Python writes the
        BOM only at the start of a file, so the first column stays clean."""
        recorder = dialogs.ScanRunRecorder(self.folder, "PPMS", "B1", {"mode": "Field"})
        recorder.set_clean_layout("Field", 1)
        for point in range(1, 4):
            recorder.append_row(full_row(point=str(point)))
        recorder.close("completed")
        bom = "\ufeff".encode("utf-8")
        for path in (recorder.clean_csv_path, recorder.csv_path):
            with self.subTest(path=path.name):
                data = path.read_bytes()
                self.assertTrue(data.startswith(bom))
                self.assertEqual(data.count(bom), 1)
                with path.open(encoding="utf-8-sig", newline="") as handle:
                    rows = list(csv.DictReader(handle))
                self.assertEqual([row["point"] for row in rows], ["1", "2", "3"])


if __name__ == "__main__":
    unittest.main()

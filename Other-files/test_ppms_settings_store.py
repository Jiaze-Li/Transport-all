"""The PPMS program's remembered settings files (transport/ppms/settings.py),
user, 2026-12-12: the last settings and named presets, never a silent save
failure, never a damaged file, never a preset changed without Save.

No Tk and no instruments: the store is plain files in a temporary folder.
"""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import transport.ppms.settings as settings_mod
from transport.ppms.settings import (
    CHOOSE_PRESET_FOLDER,
    LAST_SETTINGS_FILENAME,
    PRESETS_FILENAME,
    PPMSSettingsStore,
    SettingsError,
    validate_preset_name,
)


class SettingsStoreTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self._tmp.name)
        self.last = self.folder / LAST_SETTINGS_FILENAME
        self.presets = self.folder / PRESETS_FILENAME

    def tearDown(self):
        self._tmp.cleanup()

    def test_first_start_has_nothing_and_writes_nothing(self):
        store = PPMSSettingsStore(self.folder)
        self.assertEqual(store.load(), {})
        self.assertEqual(store.presets, {})
        self.assertEqual(store.warnings, [])
        self.assertEqual(list(self.folder.iterdir()), [], "reading creates no file")

    def test_last_settings_round_trip(self):
        values = {"connections.ppms_host": "192.168.1.5", "connections.ppms_port": 11000,
                  "lockin.zurich.measure": False, "scan.mode": "Field+Temperature",
                  "save.folder": "D:\\data\\Jack \u4e2d\u6587"}
        PPMSSettingsStore(self.folder).save_last(values, app_version="1.0")
        content = json.loads(self.last.read_text(encoding="utf-8"))
        self.assertEqual(content["format"], 1)
        self.assertEqual(content["values"], values)
        again = PPMSSettingsStore(self.folder)
        self.assertEqual(again.load(), values)
        self.assertEqual(again.warnings, [])
        self.assertEqual([p.name for p in self.folder.iterdir()], [LAST_SETTINGS_FILENAME],
                         "no temporary file is left behind")

    def test_a_failed_write_keeps_the_old_file_and_says_so(self):
        store = PPMSSettingsStore(self.folder)
        store.save_last({"connections.ppms_host": "old"})
        before = self.last.read_bytes()
        with mock.patch.object(settings_mod.os, "replace", side_effect=OSError(28, "No space left on device")):
            with self.assertRaises(SettingsError) as raised:
                store.save_last({"connections.ppms_host": "new"})
        self.assertIn("No space left", str(raised.exception))
        self.assertIn(str(self.last), str(raised.exception))
        self.assertEqual(self.last.read_bytes(), before, "the old file is untouched")
        self.assertEqual([p.name for p in self.folder.iterdir()], [LAST_SETTINGS_FILENAME],
                         "the temporary file is removed")

    def test_a_write_that_dies_half_way_keeps_the_old_file(self):
        store = PPMSSettingsStore(self.folder)
        store.save_last({"connections.ppms_host": "old"})
        before = self.last.read_bytes()
        with mock.patch.object(settings_mod.os, "fsync", side_effect=OSError(5, "I/O error")):
            with self.assertRaises(SettingsError):
                store.save_last({"connections.ppms_host": "new"})
        self.assertEqual(self.last.read_bytes(), before)

    def test_a_broken_file_is_kept_aside_and_reported(self):
        self.last.write_text('{"format": 1, "values": {"connections.ppms_host": ', encoding="utf-8")
        store = PPMSSettingsStore(self.folder)
        self.assertEqual(store.load(), {})
        self.assertEqual(len(store.warnings), 1)
        self.assertIn("could not be read", store.warnings[0])
        aside = [p for p in self.folder.iterdir() if p.name.startswith(LAST_SETTINGS_FILENAME + ".bad-")]
        self.assertEqual(len(aside), 1, "the broken file is kept, renamed")
        self.assertIn(aside[0].name, store.warnings[0])
        self.assertFalse(self.last.exists())
        # The next save writes a fresh file; the kept copy stays.
        store.save_last({"connections.ppms_host": "fresh"})
        self.assertEqual(PPMSSettingsStore(self.folder).load(), {"connections.ppms_host": "fresh"})
        self.assertTrue(aside[0].exists())

    def test_a_file_of_another_shape_is_kept_aside(self):
        for text in ("[1, 2]", '{"values": {}}', '{"format": "x"}', '{"format": 0}'):
            with self.subTest(text=text):
                for path in self.folder.iterdir():
                    path.unlink()
                self.presets.write_text(text, encoding="utf-8")
                store = PPMSSettingsStore(self.folder)
                store.load()
                self.assertEqual(store.presets, {})
                self.assertEqual(len(store.warnings), 1)
                self.assertFalse(self.presets.exists())
                store.save_preset("A", {"scan.mode": "Field"})
                check = PPMSSettingsStore(self.folder)
                check.load()
                self.assertEqual(check.presets, {"A": {"scan.mode": "Field"}})

    def test_a_newer_file_is_never_overwritten(self):
        newer = json.dumps({"format": 2, "presets": {"X": {"values": {"scan.mode": "Field"}}}})
        self.presets.write_text(newer, encoding="utf-8")
        self.last.write_text(json.dumps({"format": 2, "values": {}}), encoding="utf-8")
        store = PPMSSettingsStore(self.folder)
        self.assertEqual(store.load(), {})
        self.assertEqual(len(store.warnings), 2)
        self.assertTrue(all("newer version" in warning for warning in store.warnings))
        with self.assertRaises(SettingsError):
            store.save_preset("A", {"scan.mode": "Field"})
        with self.assertRaises(SettingsError):
            store.save_last({"scan.mode": "Field"})
        self.assertEqual(self.presets.read_text(encoding="utf-8"), newer)

    def test_a_file_that_cannot_be_opened_is_never_overwritten(self):
        self.presets.write_text(json.dumps({"format": 1, "presets": {}}), encoding="utf-8")
        real_read = Path.read_text

        def read_text(path, *args, **kwargs):
            if path == self.presets:
                raise PermissionError(13, "Permission denied")
            return real_read(path, *args, **kwargs)

        with mock.patch.object(Path, "read_text", read_text):
            store = PPMSSettingsStore(self.folder)
            store.load()
        self.assertEqual(len(store.warnings), 1)
        self.assertIn("Permission denied", store.warnings[0])
        with self.assertRaises(SettingsError):
            store.save_preset("A", {"scan.mode": "Field"})
        self.assertTrue(self.presets.exists())
        self.assertEqual(list(p.name for p in self.folder.iterdir()), [PRESETS_FILENAME])

    def test_values_of_unknown_kinds_are_dropped(self):
        self.last.write_text(json.dumps({"format": 1, "values": {
            "a": "x", "b": 3, "c": True, "d": None, "e": [1], "f": {"g": 1}}}), encoding="utf-8")
        self.assertEqual(PPMSSettingsStore(self.folder).load(), {"a": "x", "b": 3, "c": True})

    def test_presets_save_replace_delete(self):
        store = PPMSSettingsStore(self.folder)
        store.load()
        self.assertEqual(store.save_preset("  30-70 K   15 kOe ", {"scan.mode": "Field+Temperature"}),
                         "30-70 K 15 kOe")
        store.save_preset("b preset", {"scan.mode": "Field"})
        store.save_preset("A preset", {"scan.mode": "Angle"})
        self.assertEqual(store.preset_names(), ["30-70 K 15 kOe", "A preset", "b preset"])
        store.save_preset("A preset", {"scan.mode": "Current"})
        again = PPMSSettingsStore(self.folder)
        again.load()
        self.assertEqual(again.presets["A preset"], {"scan.mode": "Current"})
        again.delete_preset("b preset")
        third = PPMSSettingsStore(self.folder)
        third.load()
        self.assertEqual(third.preset_names(), ["30-70 K 15 kOe", "A preset"])

    def test_a_preset_saved_by_another_copy_is_kept(self):
        first, second = PPMSSettingsStore(self.folder), PPMSSettingsStore(self.folder)
        first.load()
        second.load()
        first.save_preset("from first", {"scan.mode": "Field"})
        second.save_preset("from second", {"scan.mode": "Angle"})
        check = PPMSSettingsStore(self.folder)
        check.load()
        self.assertEqual(check.preset_names(), ["from first", "from second"])

    def test_a_failed_preset_save_changes_nothing(self):
        store = PPMSSettingsStore(self.folder)
        store.load()
        store.save_preset("kept", {"scan.mode": "Field"})
        before = self.presets.read_bytes()
        with mock.patch.object(settings_mod.os, "replace", side_effect=OSError(30, "Read-only file system")):
            with self.assertRaises(SettingsError):
                store.save_preset("kept", {"scan.mode": "Angle"})
            with self.assertRaises(SettingsError):
                store.delete_preset("kept")
        self.assertEqual(store.presets, {"kept": {"scan.mode": "Field"}})
        self.assertEqual(self.presets.read_bytes(), before)

    def test_each_folder_has_its_own_presets(self):
        """User, 2026-12-13: each user picks their own folder and sees only
        the presets in it."""
        mine = self.folder / "Jack"
        mine.mkdir()
        store = PPMSSettingsStore(self.folder)
        store.load()
        store.save_preset("shared", {"scan.mode": "Field"})
        self.assertIsNone(store.use_preset_folder(mine))
        self.assertEqual(store.presets, {})
        store.save_preset("30-70 K", {"scan.mode": "Field+Temperature"})
        self.assertEqual(store.preset_names(), ["30-70 K"])
        self.assertTrue((mine / PRESETS_FILENAME).exists())
        on_disk = json.loads(self.presets.read_text(encoding="utf-8"))["presets"]
        self.assertEqual(sorted(on_disk), ["shared"], "the other folder is untouched")
        store.use_preset_folder(self.folder)
        self.assertEqual(store.preset_names(), ["shared"])

    def test_a_missing_preset_folder_changes_nothing(self):
        store = PPMSSettingsStore(self.folder)
        store.load()
        store.save_preset("kept", {"scan.mode": "Field"})
        with self.assertRaises(SettingsError):
            store.use_preset_folder(self.folder / "not there")
        self.assertEqual(store.preset_folder, self.folder)
        self.assertEqual(store.preset_names(), ["kept"])

    def test_a_preset_saved_by_another_user_shows_after_a_refresh(self):
        shared = PPMSSettingsStore(self.folder)
        shared.load()
        other = PPMSSettingsStore(self.folder)
        other.load()
        other.save_preset("theirs", {"scan.mode": "Field"})
        self.assertEqual(shared.preset_names(), [])
        shared.refresh_presets()
        self.assertEqual(shared.preset_names(), ["theirs"])

    def test_the_folder_line_is_never_a_preset_name(self):
        with self.assertRaises(ValueError):
            validate_preset_name(CHOOSE_PRESET_FOLDER)

    def test_preset_names(self):
        self.assertEqual(validate_preset_name("  a \n b "), "a b")
        for bad in ("", "   ", None, "x" * 61):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    validate_preset_name(bad)
        self.assertEqual(validate_preset_name("x" * 60), "x" * 60)


if __name__ == "__main__":
    unittest.main()

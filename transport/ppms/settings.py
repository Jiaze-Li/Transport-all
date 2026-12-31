"""The PPMS program's remembered settings: the last values used, and named
presets of scan parameters.

Two small JSON files beside the program (as ``PPMS_He_history.csv``):

- ``PPMS_last_settings.json``: written when the program closes and when a
  scan starts; read when the program opens, to fill in the page again.
- ``PPMS_presets.json``: named presets, written only when the user saves or
  deletes one.

Nothing here talks to instruments or starts anything; the page decides which
boxes the values go into.

Safety of the files (user, 2026-12-12: "不允许静默保存失败或损坏已有配置"):

- every write goes to a temporary file in the same folder, is flushed to
  disk, then replaces the old file in one step, so a crash or a full disk
  leaves the old file as it was;
- a write that fails raises ``SettingsError`` with a plain message for the
  page to show;
- a file that cannot be read as these settings (broken JSON, wrong shape)
  is renamed to ``<name>.bad-<time>`` and reported, and the program goes on
  with its own defaults; the next save writes a fresh file;
- a file that exists but cannot be opened, or was written by a newer
  version of the program, is left untouched and saving to it is refused,
  so it is never overwritten.
"""
from __future__ import annotations

import json
import os
import tempfile
import time
from pathlib import Path

LAST_SETTINGS_FILENAME = "PPMS_last_settings.json"
PRESETS_FILENAME = "PPMS_presets.json"
SETTINGS_FORMAT = 1
PRESET_NAME_MAX_CHARS = 60
# The last line of the Preset drop-down; never a preset's name.
CHOOSE_PRESET_FOLDER = "Choose folder…"
# The folder and file name of the last scan that started, kept with the
# last settings so Start can ask when they are unchanged (user, 2026-12-13).
LAST_RUN_FOLDER_KEY = "last_run.folder"
LAST_RUN_NAME_KEY = "last_run.file_name"


class SettingsError(Exception):
    """A settings file could not be read or written; the message says why."""


def write_json_atomic(path: Path, payload: dict) -> None:
    """Replace path with payload as JSON in one step (temporary file in the
    same folder, flushed to disk, then os.replace)."""
    path = Path(path)
    data = json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=False) + "\n"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{path.stem}_", suffix=".tmp", dir=str(path.parent)
        )
    except OSError as error:
        raise SettingsError(f"Could not write {path}: {error}") from error
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except BaseException as error:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        if isinstance(error, OSError):
            raise SettingsError(f"Could not write {path}: {error}") from error
        raise


def _clean_values(raw) -> dict[str, object]:
    """The values kept from a file: plain strings, numbers and booleans
    under string keys; anything else is dropped."""
    if not isinstance(raw, dict):
        return {}
    return {
        str(key): value
        for key, value in raw.items()
        if isinstance(key, str) and isinstance(value, (str, int, float, bool))
    }


class _SettingsFile:
    """One JSON settings file: read once, written whole and atomically."""

    def __init__(self, path: Path, kind: str) -> None:
        self.path = Path(path)
        self.kind = kind
        # None: may be written; otherwise why saving is refused.
        self.refused: str | None = None
        self.warning: str | None = None

    def _set_aside(self, reason: str) -> dict:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        aside = self.path.with_name(f"{self.path.name}.bad-{stamp}")
        number = 1
        while aside.exists():
            number += 1
            aside = self.path.with_name(f"{self.path.name}.bad-{stamp}-{number}")
        try:
            os.replace(self.path, aside)
        except OSError as error:
            self.refused = (
                f"The {self.kind} file {self.path} could not be read ({reason}) "
                f"and could not be renamed ({error}); it is left as it is and "
                "nothing will be saved to it."
            )
            self.warning = self.refused
            return {}
        self.warning = (
            f"The {self.kind} file could not be read ({reason}). It was kept as "
            f"{aside.name} in {self.path.parent}; the program uses its defaults."
        )
        return {}

    def read(self) -> dict:
        """The file's content, or {} when it is missing or set aside."""
        self.refused = self.warning = None
        if not self.path.exists():
            return {}
        try:
            text = self.path.read_text(encoding="utf-8")
        except OSError as error:
            self.refused = (
                f"The {self.kind} file {self.path} could not be opened ({error}); "
                "it is left as it is and nothing will be saved to it."
            )
            self.warning = self.refused
            return {}
        try:
            content = json.loads(text)
        except ValueError as error:
            return self._set_aside(f"not valid JSON: {error}")
        if not isinstance(content, dict):
            return self._set_aside("not a settings file")
        version = content.get("format")
        if isinstance(version, int) and not isinstance(version, bool) and version > SETTINGS_FORMAT:
            self.refused = (
                f"The {self.kind} file {self.path} was written by a newer version "
                "of the program; it is left as it is and nothing will be saved to it."
            )
            self.warning = self.refused
            return {}
        if version != SETTINGS_FORMAT:
            return self._set_aside("not a settings file")
        return content

    def write(self, content: dict) -> None:
        if self.refused:
            raise SettingsError(self.refused)
        write_json_atomic(self.path, {"format": SETTINGS_FORMAT, **content})


def validate_preset_name(name) -> str:
    """The preset name, trimmed; ValueError with a plain message if unusable."""
    text = " ".join(str(name or "").split())
    if not text:
        raise ValueError("Type a name for the preset.")
    if text == CHOOSE_PRESET_FOLDER:
        raise ValueError(f'"{CHOOSE_PRESET_FOLDER}" cannot be a preset name.')
    if len(text) > PRESET_NAME_MAX_CHARS:
        raise ValueError(
            f"The preset name is too long ({len(text)} characters; at most "
            f"{PRESET_NAME_MAX_CHARS})."
        )
    return text


class PPMSSettingsStore:
    """The last settings, beside the program, and the presets, in the
    preset folder: the program's folder until the user chooses another
    (each user can keep their own presets in their own folder)."""

    def __init__(self, directory: Path) -> None:
        self.directory = Path(directory)
        self.last_file = _SettingsFile(
            self.directory / LAST_SETTINGS_FILENAME, "last-settings"
        )
        self.preset_folder = self.directory
        self.presets_file = _SettingsFile(self.directory / PRESETS_FILENAME, "presets")
        self.presets: dict[str, dict[str, object]] = {}
        self.warnings: list[str] = []

    # --- reading, once at start ---

    def load(self) -> dict[str, object]:
        """Read both files; return the last values (or {}). Problems are in
        self.warnings, for the page to show."""
        self.warnings = []
        last = _clean_values(self.last_file.read().get("values"))
        if self.last_file.warning:
            self.warnings.append(self.last_file.warning)
        self.presets = self._presets_from(self.presets_file.read())
        if self.presets_file.warning:
            self.warnings.append(self.presets_file.warning)
        return last

    @staticmethod
    def _presets_from(content: dict) -> dict[str, dict[str, object]]:
        presets = content.get("presets") if isinstance(content, dict) else None
        if not isinstance(presets, dict):
            return {}
        kept = {}
        for name, entry in presets.items():
            if not isinstance(name, str) or not isinstance(entry, dict):
                continue
            values = _clean_values(entry.get("values"))
            if values:
                kept[name] = values
        return kept

    def use_preset_folder(self, folder) -> str | None:
        """Show and save the presets of this folder from now on.  Returns a
        warning to show (a broken presets file there was set aside, or it
        cannot be read), or None."""
        folder = Path(folder)
        if not folder.is_dir():
            raise SettingsError(f"The preset folder {folder} was not found.")
        presets_file = _SettingsFile(folder / PRESETS_FILENAME, "presets")
        presets = self._presets_from(presets_file.read())
        self.preset_folder = folder
        self.presets_file = presets_file
        self.presets = presets
        return presets_file.warning

    # --- the last settings ---

    def save_last(self, values: dict[str, object], *, app_version: str = "") -> None:
        self.last_file.write(
            {
                "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "app_version": str(app_version),
                "values": dict(values),
            }
        )

    # --- the presets ---

    def preset_names(self) -> list[str]:
        return sorted(self.presets, key=str.casefold)

    def _write_presets(self, presets: dict[str, dict[str, object]]) -> None:
        self.presets_file.write(
            {
                "presets": {
                    name: {"values": dict(presets[name])}
                    for name in sorted(presets, key=str.casefold)
                }
            }
        )
        self.presets = {name: dict(values) for name, values in presets.items()}

    def _presets_on_disk(self) -> dict[str, dict[str, object]]:
        """The presets as the file has them now (another copy of the
        program may have saved one), or this copy's when the file is gone."""
        if self.presets_file.refused:
            raise SettingsError(self.presets_file.refused)
        if not self.presets_file.path.exists():
            return dict(self.presets)
        reader = _SettingsFile(self.presets_file.path, "presets")
        try:
            text = reader.path.read_text(encoding="utf-8")
            content = json.loads(text)
        except (OSError, ValueError) as error:
            raise SettingsError(
                f"The presets file {reader.path} changed and cannot be read now "
                f"({error}); nothing was saved."
            ) from error
        if not isinstance(content, dict) or content.get("format") != SETTINGS_FORMAT:
            raise SettingsError(
                f"The presets file {reader.path} changed and is not a presets file "
                "now; nothing was saved."
            )
        return self._presets_from(content)

    def refresh_presets(self) -> None:
        """Read the presets again (another copy of the program, or another
        user of the same folder, may have saved some)."""
        self.presets = self._presets_on_disk()

    def save_preset(self, name: str, values: dict[str, object]) -> str:
        name = validate_preset_name(name)
        presets = self._presets_on_disk()
        presets[name] = _clean_values(values)
        self._write_presets(presets)
        return name

    def delete_preset(self, name: str) -> None:
        presets = self._presets_on_disk()
        presets.pop(name, None)
        self._write_presets(presets)


__all__ = [
    "CHOOSE_PRESET_FOLDER",
    "LAST_SETTINGS_FILENAME",
    "PPMSSettingsStore",
    "PRESETS_FILENAME",
    "PRESET_NAME_MAX_CHARS",
    "SETTINGS_FORMAT",
    "SettingsError",
    "validate_preset_name",
    "write_json_atomic",
]

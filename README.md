# Transport-PPMS

The PPMS page of [Transport-all](https://github.com/nbb2026/Transport-all) as
a program of its own: harmonic Hall and resistance measurements in a Quantum
Design PPMS with a Keithley 6221 source, up to three SR830 lock-ins and a
Zurich MFLI.

It runs without `Transport_all.py`. Everything it needs is in this branch:
the entry script [`Transport_PPMS.py`](Transport_PPMS.py) and the
[`transport`](transport) package beside it.

This is the `Transport-PPMS` branch (it was `modular`). The whole program,
with its MOKE, CIDWM, Non-local, SHHV & Switch, FMR and ST-FMR pages, stays on
`main`.

## Running it

**Windows .exe (no Python needed).** Download from the release
[Transport_PPMS v1.0](https://github.com/nbb2026/Transport-all/releases/tag/ppms-v1.0):

- `Transport_PPMS.exe`: one file. Put it in a folder you keep and
  double-click it.
- `Transport_PPMS-folder.zip`: the same program as one folder, which starts
  faster. Unzip it and double-click `Transport_PPMS\Transport_PPMS.exe`; keep
  the `_internal` folder beside it.

Both are rebuilt on eligible pushes in the upstream repository and its forks.
Only successful builds of the official `nbb2026/Transport-all` `Transport-PPMS`
branch are published to GitHub Releases. Fork builds remain downloadable from
Actions as the `Transport_PPMS-windows-x64` artifact. The official release
notes give the commit and the SHA-256 of each file. The version is this
program's own (`APP_VERSION` in [`transport/ppms/ui/theme.py`](transport/ppms/ui/theme.py), matched by `version` in `pyproject.toml`), not the main
program's. Raising it starts a new release, once the owner has pushed the tag
`ppms-v<version>` (only the owner can make tags in this repository).

**From the source (64-bit Python 3.11):**

```bash
python -m pip install -r requirements.txt
```

```bash
python Transport_PPMS.py
```

**As a package:** `pip install` the wheel built from `pyproject.toml`, then
start it with the `transport-ppms` command.

Still needed on the measuring PC, outside the program: NI-VISA and the GPIB
driver, LabOne for the Zurich MFLI, and MultiVu / QDInstrument for the PPMS.
`QDInstrument.dll` kept beside the main program goes beside this one. An MFLI
on LabOne 18.12 needs the Python 3.7 bridge from
[`Other-files/INSTALL_MFLI_LABONE_18_12.bat`](Other-files/INSTALL_MFLI_LABONE_18_12.bat).

## Keeping the lab computer's exe up to date

[`Update_Transport_PPMS.bat`](Update_Transport_PPMS.bat) puts the newest
`Transport_PPMS.exe` into the folder the `.bat` is in (user, 2026-11-27). Copy
it once into the folder the program is kept in and double-click it:

- It reads this branch's version and the SHA-256 of that version's exe from
  GitHub. If the exe in the folder already has that SHA-256, nothing happens.
- If `Transport_PPMS.exe` is running, nothing is changed (a measurement may be
  running): close the program and run it again.
- Otherwise it downloads the exe, checks its SHA-256, puts it in place and
  deletes the old one (user, 2026-11-27). A download that fails or does not
  match changes nothing: the old exe stays.

It uses only `curl`, `certutil` and `tasklist`, which are parts of Windows 10
and 11; nothing is installed. `Update_Transport_PPMS.bat start` also starts the
program afterwards (or set `START_AFTER=1` in the file and use it as the
shortcut); `quiet` does not wait for a key. It is also a file of the release,
beside the exe. Tests: `test_update_bat.py`.

## What is in the window

Two pages:

- **PPMS**: the page as in Transport-all, with the same scans (field, angle,
  temperature, current, frequency and their combinations),
  the motor controls, the helium history and warning, the SR830 time-constant
  control, and the Zurich with one or several harmonics. Files, columns, run
  logs and start questions are the main program's.
- **Log**: the communication log, with pause, copy and save.

Closing the window switches the 6221 output off and disconnects the
instruments. If a field scan is running, it first asks the PPMS to zero the
field.

**Beside Transport_all or another Transport program:** both can be open at
once. An instrument one program has connected is refused to the others, with
the holder's name, until it is disconnected there (a named object of Windows
per instrument address; it goes when the holder disconnects, closes or dies).

## How it is put together

| Part | What it holds |
|---|---|
| [`Transport_PPMS.py`](Transport_PPMS.py) | The entry script: starts `transport.ppms.app.main`. |
| [`transport/ppms/app_shell.py`](transport/ppms/app_shell.py), [`state.py`](transport/ppms/state.py), [`ui/`](transport/ppms/ui) | The application shell, the single-owner application state, and the UI panel/theme/dialogs (`app.py` is a thin facade). |
| [`transport/ppms/protocol.py`](transport/ppms/protocol.py) | PPMS limits and the checks of field and temperature commands. |
| [`transport/ppms/controllers`](transport/ppms/controllers) | Instrument controllers (VISA/lease, SR830, Zurich MFLI, QDInstrument, MultiPyVu, remote environment). |
| [`transport/ppms/engine`](transport/ppms/engine) | Hardware- and Tk-independent scan planning and validation helpers. |
| [`transport/core`](transport/core) | Scan sequences, the run recorder (run folder, live CSV, log), and the end-of-scan zeroing and close hand-off. |
| [`transport/common`](transport/common) | Harmonic planning, lock-in settling, and the check of the 6221 / SR830 scan settings. |

### Standalone package authority

The `Transport-PPMS` branch (`transport/ppms`, `transport/common`, `transport/core`)
is the sole authoritative source for this application. Edit the package modules
directly; the former `tools/extract_app.py` generator has been retired.

## What the program saves, and under which names

One rule since 2026-11-28 (the same on the four programs):

- A scan's run is `<folder>/<name>/` (`<name>_01`, ... when taken); a blank
  name is `PPMS_<date>_<time>`. Since 2026-12-12 (PPMS only) it holds:

  ```
  <name>/
      <name>.csv                 clean data: one row per point, core columns only
      <name>_plots_snapshot.png
      details/
          <name>_full.csv        every column (the former <name>.csv)
          <name>.log             plain text: the settings, then what happened
  ```

  The clean CSV has the same columns for every scan mode: `time`,
  `elapsed_s`, `loop`, `point`, `harmonic_pass` (only with more than one
  pass), the outer target of a two-variable scan (`target_temperature_k` for
  Field+Temperature, Angle+Temperature and Current+Temperature,
  `target_field_oe` for Angle+Field), `measured_field_oe`, `temperature_k`,
  `measured_angle_deg` (when the motor is read), `6221_current_rms_ma`,
  `6221_frequency_hz`, then X and Y of each SR830 and of each enabled Zurich
  demod. Its names are the full CSV's.
- The log is one line per event, `<date> <time>  <sentence>`: the settings
  (one `name = value` line each) at the top, then start and end, stops,
  errors and warnings, harmonic passes, outer steps, and every SR830 range
  change (old -> new range, why, and how long the readings waited). It no
  longer repeats each point.
- Instrument connections and the helium record go to
  `PPMS_equipment_log.txt` beside the program (appended, one dated line each),
  not into a run folder.
- The run's recorder is the only writer of these files (the main program's
  second writer, used when no run is open, is not in this program).
- Save CSV as suggests `<name>_copy.csv` in the run folder.
- The program log is suggested as `Transport_PPMS_log_<date>_<time>.txt`.
- `PPMS_He_history.csv`, beside the program, is not a run's file and is as it was.
- Since 2026-12-12 two settings files sit beside the program too
  (`transport/ppms/settings.py`); neither starts or sets anything:
  - `PPMS_last_settings.json`: every box typed or picked on the Connections
    and Measure pages (addresses, Measure ticks, lock-in choices, the Scan and
    Manual boxes, folder and file name). Written when the program closes and
    when a scan starts; filled in again at the next start.
  - `PPMS_presets.json`: named presets of the Scan and Manual boxes, from the
    Preset row of the Scan card (Save…, Delete, choose to fill in). The
    presets sit in a preset folder, beside the program until "Choose folder…"
    (the drop-down's last line) picks another: each user can keep their own
    folder and sees only its presets; the folder's name shows under
    "Preset" and is remembered. A box changed after choosing a preset shows
    "edited" under "Preset"; the preset changes only by Save… with its name,
    which asks before replacing it.
  - Not remembered: "Safe to control", the "After scan: 0 Oe, 300 K" toggle,
    readings and connection states.
  - Every write replaces the file in one step and a failed write is shown; a
    file that cannot be read is kept as `<name>.bad-<time>` and reported; a
    file from a newer program version is left as it is and not written.
- The names of the full CSV's columns are unchanged.

## Tests

Measurement tests are offline; no real instrument or VISA session is opened.
Updater tests use a loopback stand-in release; live release checks are opt-in.

All formal test execution (the `Other-files` suite, targeted/single-module tests,
`--no-gui` runs, and `Other-files/ci/ppms_checks.py` layout checks) runs on
GitHub Actions rather than on a local machine:

- Push to your PR branch to run [`.github/workflows/ppms-tests.yml`](.github/workflows/ppms-tests.yml)
  on Linux (Xvfb) and Windows, and [`.github/workflows/ppms-windows-exe.yml`](.github/workflows/ppms-windows-exe.yml)
  for the Windows executable.
- Test entrypoints (`pytest`, `Other-files/ci/run_suite.py`, and
  `Other-files/ci/ppms_checks.py`) fail fast locally unless
  `TRANSPORT_ALLOW_LOCAL_TESTS=1` is set with explicit user authorization.
- Locally, only read-only inspection and static checks (`git diff --check`,
  `python3 -m compileall -q transport`) are run by default.

On GitHub Actions, the runner executes:

```bash
cd Other-files
python ci/run_suite.py
```

- The main program's PPMS tests, run against this application. Tests of other
  pages in the same files were historically separated with
  `tools/prune_tests.py` (now retired).
- Jiaze Li's tests of the package modules.
- `Other-files/ci/ppms_checks.py` builds the real window on GitHub's machines
  at the lab PC's screen sizes and saves screenshots.

Passing tests are not hardware acceptance: nothing here has been run on the
PPMS.

## More

- [`Other-files/README_PPMS_SIMPLE_MODES.md`](Other-files/README_PPMS_SIMPLE_MODES.md),
  [`Other-files/README_PPMS_NESTED.md`](Other-files/README_PPMS_NESTED.md):
  the scan modes.
- [`Other-files/README_PPMS_MOTOR_DEBUG.md`](Other-files/README_PPMS_MOTOR_DEBUG.md):
  the motor.

License: GNU GPL v3.0 ([LICENSE](LICENSE)).

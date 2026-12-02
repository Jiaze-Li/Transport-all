<!-- Verbatim upstream review, preserved for triage. Not an independently verified assessment. -->

Source: https://github.com/nbb2026/Transport-all/pull/8#issuecomment-7299497866

Author: `nbb2026` · Posted 2026-12-01T03:14:39Z

The following is the original comment body, preserved without substantive edits. Findings concern the historical review baseline, not necessarily the current fork head.

---

# Transport-PPMS refactor review (PRs #7 and #8)

Nov 30, 2026

The refactor merged into `Transport-PPMS` at `702e242` keeps the scan logic intact, but it has faults that will show on the first scan and three changes in what the instruments are told. None of them is caught by the test suite, which is green. This is a static review against the previous commit `6806f07`: nothing was run on the instruments.

For Jiaze Li. Paths are relative to `transport/ppms/` unless they start with `Other-files/`. "Old" line numbers refer to `transport/ppms/app.py` at `6806f07`.

## Fix before the program is used on the PPMS

These five faults are in the published exe (release `ppms-v1.0`, built from `702e242`). The first two show on any scan.

| # | What the user sees | Where | Cause | Evidence |
| --- | --- | --- | --- | --- |
| 1 | The X and Y plots stop at the first saved point. The scan and the CSV continue; the end-of-scan PNG is empty; the Log tab fills with "Internal UI error: NameError". | `ui/theme.py:799` | `all_rows = [row for row in finite_series.values() for row in rows]`: the outer loop variable should be `rows` (old line 6320, and line 784 above it, have it right). `rows` is only assigned later in the function, so the comprehension raises whenever `auto_voltage_unit` is true and there is data. | Reproduced in isolation |
| 2 | Start scan, Stop, Save CSV and "Zero field + persist after scan" lie on top of the Mode row; the PPMS scan box covers Live readings. | `ui/panel.py:534–545`, `983–1014` | The old code kept these buttons in their own frame (`scan_actions`, old 5537–5544) on row 2 of the scan box. Now they are children of the scan box, so `start_button.master` is the scan box itself: line 984 re-grids the whole box and the buttons go into row 0, columns 0–3, the Mode cells. | Visible in the run's own `screenshots-windows/PPMS_1024px.png` |
| 3 | During an angle scan the live angle no longer updates while the rotator turns, and every motor read logs "Internal UI error: KeyError('temperature\_k')". | `engine/runner.py:1925–1932`, `ui/panel.py:2164–2177` | `motor.on_read` now posts `on_environment_readback({"motor_display": …})`. `_apply_ppms_environment_readback` first overwrites `state.last_readback` with that one-key dict and then reads `result['temperature_k']`. The old callback only set the angle label (old 8832, 6520–6525). | Read on both sides |
| 4 | After a macro ends, Start scan, Set T, Set H, Zero H, Persist and Set I stay disabled until something else refreshes them (for example the safety tick). "I off" still works. | `ui/panel.py:1468–1476`, `2140–2152`; `engine/macro.py:94–97` | `_update_ppms_control_ui` now also requires `not macro_running`. Its last call runs while `macro_runner.running` is still true; `_finish` then clears it and `on_macro_finished` does not refresh. | Traced in the code |
| 5 | An error window at the end of a scan freezes the live temperature and field readback, the helium warning and the log until it is closed. | `ui/panel.py:4658–4664` | `on_scan_finished` calls `messagebox.showerror` inside the `drain_ui_queue` callback. The old code deferred these windows with `root.after(0, …)` (`_ppms_show_later`, old 8533, 8688–8694), so the queue kept running. | Traced in the code |

A side effect of fault 3 that needs a run to confirm: `field_scan_worker` reads `last_readback["field_oe"]` (`engine/runner.py:1398–1402`). With the overwritten dict it falls back to `distance = abs(target)`, which lengthens the "field not settled" timeout in Angle+Field.

## Changes in what the instruments are told

The design document's non-goals say no SCPI, LabOne or QDInstrument command changes. These differ from `6806f07`:

| # | Instrument | Before | Now | Effect |
| --- | --- | --- | --- | --- |
| A | Keithley 6221, safe-off list | `("SOUR:WAVE:ABOR", "CURR 0", "OUTP OFF")` (old 5271) | `("SOUR:WAVE:ABOR", "OUTP OFF")` (`state.py:75`) | The output is still switched off, but a DC level left on the 6221 from the front panel or another program is no longer set to 0 A at Connect, I off, scan end or close. The list was retyped in `6058dc9`, not moved. No test pins it; `Other-files/test_visa_shared_manager.py:429` still uses the old triple for its own controller. |
| B | Zurich MFLI, connection path | `LabOneCAPIAdapter` and `LabOneDotNetAdapter` had no `setDouble`/`getDouble`, so the check against `NONLOCAL_MFLI_DAQ_METHODS` always skipped them and the program connected through `zhinst.core` (old 3971–3979, 4034–4038) | `e26defe` added the two methods (`controllers/zurich.py:223–226`, `365–370`) and the `ziAPISetValueD`/`ziAPIGetValueD` bindings. The unchanged check at `1061–1069` no longer skips. | On Windows the C API adapter is tried first, then .NET, then `zhinst.core`. If `ziAPI-win64.dll` is found, every set, read and auto-range goes through a ctypes path that has never talked to the MFLI. Under that adapter `getString` returns `""`, so MF-MD is decided only by probing nodes. `_find_c_api` (`307–351`) also searches the LabOne and National Instruments folders at every Connect. |
| C | Zurich MFLI, MF-MD guard | The worker refused the scan if `_zurich_needs_md_text` reported a problem, before `configure_mfli` (old 9854–9856) | `_configure_zurich_for_scan` (`engine/runner.py:624–649`) has no such check | The check at scan start remains (`ui/panel.py:3617`). Only the second guard is gone. |
| D | 6221 and 2400 at close | Clean-up ran at once unless a scan was running; the window closed immediately (old 9502–9558, 10250–10259) | `state.py:192–348`: waits for all in-flight tasks with no upper limit, and after 30 s sends the safe-off lists from a separate thread (`289–309`); the window waits (`app_shell.py:535–541`) | With a slow task in flight and no scan, the 6221 off at close can come up to 30 s later than before. A hung task keeps the window open. |
| E | SR830 at Connect | The three SR830 slots were plain `SafeVisaIdentityController`: `*IDN?` only, then the checked set-up (old 5273–5281, 9332–9358) | `SR830Controller.connect` sends `DDEF 1,0,0` and `DDEF 2,0,0` unchecked first (`controllers/sr830.py:63–68`) | Two extra writes; the checked set-up sends them again. |
| F | PPMS approach and end mode | An unknown label raised `ValueError` (old 6475–6510) | `.get(label, 1)` / `.get(label, 0)` (`ui/panel.py:1546–1553`) | Same values for the listed labels. An unexpected label is now sent as No overshoot / Persistent instead of refused. |
| G | Command spelling | `"OUTP:LTE OFF"` (old 1591); 2400 safe-off `"OUTP OFF"` (old 5286) | `"OUTP:LTE 0"` (`controllers/zurich.py:52`); `":OUTP OFF"` (`state.py:85`) | Same meaning in SCPI, but the bytes changed. |

A and B are the two to settle first: A is the only change in what the current source is told, and B changes the transport to the MFLI on the lab computer.

## Why the tests stayed green

The suite grew from 617 to 660 tests and passes on Linux and Windows, but the checks that would have caught the faults above were mocked or loosened.

| Check | What changed | What it hides |
| --- | --- | --- |
| Plot drawing | Every test that redraws patches `draw_nonlocal_series`; the three that call it for real leave `auto_voltage_unit` off. | Fault 1 |
| `Other-files/ci/ppms_checks.py:41–60` | It fakes the lab screen by replacing `calculate_window_layout` on the facade module `transport/ppms/app.py`, but `AppShell` uses the name imported into `app_shell.py:28/46`. The screenshots are now 1012 and 1024 px wide (the runner's real screen); before they were 1101 and 2000 px. | Fault 2, and the lab-screen layout check as a whole |
| `test_ppms_run_save_zero.py:226` | `assertEqual(len(page.later), 1, "opened from the Tk event loop")` became `assertGreaterEqual(…, 1)`, and the harness routes every `post_ui` into `later` (line 71). | Fault 5 |
| Scan-end status tests | `on_scan_finished` only displays the status it is given; the tests pass the expected string in and assert it back (`test_ppms_simple_modes.py:24–80`, `test_ppms_run_save_zero.py:375–438`, `test_ppms_frequency_scan.py:879–895`, `test_ppms_angle_field.py:181–221`). | Stop-plus-error handling in `runner.run` is exercised only for Angle+Field |
| `test_ppms_two_panels.py:153–172` | The titles test sets `panel._redraw_ppms_transport_plot = Mock()`; its only assertion is `frame.configure.assert_not_called()` on mocks. | The test can no longer fail |
| `test_sr830_display_xy.py:77` | `assertEqual(count, 5)` became `assertGreaterEqual(count, 3)`; "PPMS controller writes nothing itself" was renamed to "generic VISA controller". | Change E |
| `test_core_modules.py:17–24` | `assertIs` now sits behind `if hasattr`. | The identity check is skipped when the name is missing |
| `test_no_undefined_constants.py` | Still scans `transport/ppms/app.py`, which is now a 30-line facade. | Undefined names in the new modules (a scan of all of them found none today) |
| 6221 safe-off list | No test pins the list in `state.py`. | Change A |

Reported by the review but not re-read line by line:

- `SetIZurichTests.test_set_i_sets_the_6221_alone` patches the whole `configure_transport_scan`, so `configure_mfli.assert_not_called()` cannot fail.
- The macro tests build their own `MacroRunner` with a test-written `start_scan`; the panel's `_macro_start_scan` (`ui/panel.py:2109`) is used only in the architecture-contract tests.
- The large-rotation test asserts on a lambda written in the test; `_confirm_large_motor_move` (`ui/panel.py:1837`) has no test.
- `test_ppms_field_persistent.py` now has a class-wide `messagebox` mock and calls `runner.run`, which catches everything, so the zero-and-persist test may pass on an internal error.

Deleted with the generator: `test_unreachable_pruning.py` (30 tests). Also gone: the late-reply test of `LegacyMFLIBridge`, although the bridge is still in `controllers/zurich.py:795`.

## Smaller differences

Interface:

- **Nothing is greyed at start-up.** The old `build_ppms_ui` ended with `_update_ppms_control_ui()` (old 5688); the new construction never calls it (`ui/panel.py:186–194`), nor does `_on_ppms_backend_changed` (`1430–1446`). The handlers still refuse, so this is appearance only.
- **Connect / Disconnect and address boxes stay enabled during a scan** (old 6471–6473 disabled them). Clicks are ignored (`ui/panel.py:2760`, `2843`).
- **After Disconnect PPMS the status stays "Disconnecting PPMS client…"**; the old code set "Not connected" in `_set_ppms_environment_ui` (old 6433–6434).
- **Durations round to nearest instead of up**: `int(round(seconds))` (`engine/runner.py:186`) replaces `int(math.ceil(…))` (old 6255). This changes the red "about …" in the start window and every "Remaining" text; a test's expected text was edited from 13 s / 33 s to 12 s / 32 s.
- **Stop Macro during a scan reports "finished" before the scan has** (`engine/macro.py:131–134`; old 6746–6752 waited).
- **Changing Interface keeps a typed port**; it resets only if the box holds 11000 or 5000 (`ui/panel.py:1437–1446`).
- **The end-of-scan PNG can be skipped**: the worker waits 2 s for the UI (`ui/panel.py:4577`) and records `timed_out` if a window is open. Not confirmed by a run.

Saved files (CSV columns, their order, run names and `utf-8-sig` are unchanged):

- **Fewer `note` events in `<stem>.log`.** The old panel's `thread_log` copied every program-log line into the run log, and the controllers logged through it (old 9821–9823, 5265). Now `PPMSAppState(self.thread_log)` uses the shell's logger (`app_shell.py:67`), so "PPMS field setpoint: …", "PPMS temperature setpoint: …", motor commands and the start lines are only in the program log.
- **`plot_snapshots` has new fields** `status` and `reason`, and is now also written for a run with zero points (`ui/theme.py:1056–1058`, `ui/panel.py:4459–4622`).
- **`run_finished` at program close**: `stop_reason` becomes "the program closing" and `status` drops the "; field …" part (`engine/runner.py:2205–2212`).

Version: `APP_VERSION` is still "1.0", so the release files were replaced in place and the lab computer's updater fetches this build with no version change.

## Checked and found equivalent

Compared by AST and by reading both sides; these match `6806f07`:

- **6221 during a scan**: set-up order, read-backs, compliance trip, `OUTP?` checks, amplitude update, frequency set-up (`engine/runner.py:651–798`, old 7816–7923).
- **Field, temperature and settling**: field-ready criteria, timeouts, temperature segments and the 9 K rate rule, settle and time-constant waits, first-point handling.
- **SR830 auto-range**: thresholds, cooldown, overload floor and when it is forgotten, the `LIAS?` handling, the 180 s / 36-step limit.
- **Scan ends**: normal end, Stop, I off, field error, other errors and zero + persist are identical apart from change A. The field is zeroed before the 6221 is switched off, and the 6221 off is attempted even if the field zero fails.
- **Zurich controller**: the methods kept in `ZurichMFLIController` have identical bodies to the old class; constants, API level, node paths and device list are unchanged. The MF-MD handling of `0e56656` (one harmonic, reference on demodulator 2) is intact apart from change C.
- **PPMS control**: QDInstrument is moved code, not a new path; `controllers/qdinstrument.py`, `controllers/environment.py`, `multivu.py`, `protocol.py`, `transport/core` and `transport/common` are identical. The helium warning is still at 70 %.
- **Resource ownership**: shared VISA manager, cross-program lease, timeouts and terminations are identical; nothing lists or opens ports that were not asked for.
- **Interface and files**: start-up values of every box, the ten scan modes, the start window, the folder dialog with its Recycle Bin checks, the macro editor, CSV columns and run names, `Update_Transport_PPMS.bat`.

## Not covered

- Nothing was executed: no test, no program start, no instrument. Faults 3 to 5 and changes B and D are from reading the code.
- Whether `ziAPI-win64.dll` is present on the lab computer, and how the C API adapter behaves on a real MFLI.
- The real 6221's state after `SOUR:WAVE:ABOR` without `CURR 0`.
- The new test modules (close order, PNG lifecycle, architecture contracts) were listed, not audited.

## Open points

- The program has not been run on the PPMS since the refactor, and the exe in release `ppms-v1.0` is this build.
- `tools/extract_app.py` and `tools/ppms_host.py` are deleted, so a change to the PPMS page of `Transport_all.py` on `main` can no longer be regenerated into this branch. To be confirmed between Jiaze and Heng.
- Both pull requests were merged without a description or a review, and a merge into `Transport-PPMS` publishes the exe.


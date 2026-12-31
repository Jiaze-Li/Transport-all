"""Tk-independent PPMS measurement runner, scan request, and event sink."""

from __future__ import annotations

import math
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Protocol

from transport.core.scan_lifecycle import scan_end_outputs_text, zero_scan_outputs
from transport.ppms.controllers.zurich import ZurichMFLIController
from transport.core.scan_sequences import ppms_scan_axis
from transport.ppms.controllers.environment import PPMS_QDINSTRUMENT_BACKEND
from transport.ppms.controllers.qdinstrument import (
    PPMS_FIELD_RELATIVE_TOLERANCE,
    PPMS_FIELD_TOLERANCE_OE,
)
from transport.ppms.controllers.sr830 import (
    LOCKIN_DOWNRANGE_FRACTION,
    NONLOCAL_SR830_FULL_SCALE_V,
    SR830_TIME_CONSTANTS_S,
)
from transport.ppms.controllers.zurich import (
    K6221_OUTPUT_LOW_FLOATING,
    K6221_OUTPUT_LOW_QUERY,
    NONLOCAL_MARKER_LINE,
    NONLOCAL_MARKER_PHASE_DEG,
    NONLOCAL_SAMPLE_HZ,
    short_status_error,
)
from transport.ppms.engine.errors import (
    PPMSFieldScanError,
    PPMSLockinRangeError,
    PPMSMotorScanError,
    PPMSScanCancelled,
    PPMS_FIELD_NOT_ZEROED_TEXT,
)
from transport.ppms.engine.field_lifecycle import (
    PPMS_PERSIST_CLOSE_TIMEOUT_S,
    PPMS_PERSIST_RELEASE_TIMEOUT_S,
    finalize_ppms_field_persistent,
    is_ppms_field_persistent,
    ppms_field_within_tolerance,
    run_zero_field_and_300k_workflow,
)
from transport.ppms.engine.motor import PPMSMotorDebug
from transport.ppms.engine.planning import (
    K6221_MAX_ABS_CURRENT_A,
    LOCKIN_SETTLE_TAUS,
    PPMS_FIELD_COMMANDING_MODES,
    PPMS_FREQUENCY_SCAN_MODES,
    PPMS_PLOT_AXIS_COLUMNS,
    PPMS_SCAN_PLOT_AXES,
    PPMS_SR830_HARMONIC_SETTING_KEYS,
    PPMS_SR830_LABELS,
    ppms_lockin_settle_s,
    ppms_lockin_settle_text,
    ppms_settle_status_text,
    validate_ppms_transport_scan_settings,
)
from transport.ppms.output import ppms_run_files_text
from transport.ppms.protocol import (
    PPMS_FIELD_END_MODE_PERSISTENT,
    PPMS_FIELD_PERSIST_RELEASE_RATE_OE_S,
    PPMS_FIELD_PERSIST_ZERO_APPROACH,
    PPMS_FIELD_PERSIST_ZERO_RATE_OE_S,
    ppms_field_mode_label,
    PPMS_FIELD_RATE_DEFAULT_OE_S,
    PPMS_FIELD_STOP_ZERO_RATE_OE_S,
    PPMS_TEMPERATURE_LOW_BOUNDARY_K,
    PPMS_TEMPERATURE_LOW_MAX_RATE_K_MIN,
    ppms_scan_temperature_segments,
)

# SR830 auto-range (PPMS, user, 2026-12-12).  A step down goes straight to
# the smallest range that keeps R at or under this fraction of full scale ...
PPMS_SR830_DOWNRANGE_FRACTION = 0.20
# ... once this many points in a row ask for a smaller range ...
PPMS_SR830_DOWNRANGE_READINGS = 2
# ... and never more than this many codes at once (100x finer), because a
# reading far below the range in use may be too coarse to trust.
PPMS_SR830_DOWNRANGE_MAX_STEPS = 6
# After ANY change of range or time constant (by the program or by hand on
# the front panel), the readings stop for
#     max(PPMS_SR830_CHANGE_SETTLE_MIN_S, PPMS_SR830_CHANGE_SETTLE_TAUS * tau)
# and nothing read meanwhile is kept.  Tune the 20 s here.
PPMS_SR830_CHANGE_SETTLE_MIN_S = 20.0
PPMS_SR830_CHANGE_SETTLE_TAUS = 20.0
# An overload holds the range it stepped up to as a floor for this many points.
PPMS_SR830_FLOOR_POINTS = 10
# After this many step-downs in a row that still overloaded once the wait was
# over, the floor holds for the rest of the run (until a new scan, a scan's new
# first point, a time-constant change or a range change by hand).
PPMS_SR830_FAILED_DOWNRANGES_TO_STOP = 2
PPMS_SR830_RANGE_LIMIT_S = 180.0
PPMS_SR830_RANGE_LIMIT_STEPS = 36
PPMS_FIRST_POINT_MAX_WINDOWS = 10
PPMS_FIRST_POINT_TOLERANCE_FRACTION = 0.02
PPMS_FIRST_POINT_FLOOR_FRACTION = (
    PPMS_FIRST_POINT_TOLERANCE_FRACTION * 2.5 * LOCKIN_DOWNRANGE_FRACTION
)
PPMS_ZURICH_TIME_CONSTANT_S = 1.0
PPMS_ACQUISITION_S = 1.0
PPMS_TEMPERATURE_ACQUISITION_S = 5.0
PPMS_ROTATOR_MOVE_ALLOWANCE_S = 1.0
PPMS_SET_UP_ALLOWANCE_S = 12.0
PPMS_FREQUENCY_READBACK_TOL_HZ = 0.01
PPMS_ZURICH_LOCK_READS = 3
NONLOCAL_FSCAN_START_HZ = 7
NONLOCAL_FSCAN_STOP_HZ = 97
NONLOCAL_FSCAN_SETTLE_PERIODS = 5.0
NONLOCAL_IV6221_REFERENCE_WAIT_S = 20.0
PPMS_TEMPERATURE_DELAY_S = 0.0
# Wait s runs only after the temperature changed (user, 2026-12-12: "如果变了
# 温度，才hold", so the chamber evens out). A new setpoint always counts; at a
# run's first temperature the chamber counts as unchanged when its reading
# was already within this of the target.
PPMS_TEMPERATURE_UNCHANGED_K = 0.5  # user, 2026-12-12: "0.5吧"
PPMS_SCAN_POLL_S = 0.5
PPMS_PERSISTENT_CONFIRM_S = 10.0
PPMS_PERSISTENT_MARGIN_S = 1800.0
PPMS_TRANSPORT_CURRENT_RMS_MA = 0.001
PPMS_TRANSPORT_FREQUENCY_HZ = 317.3
PPMS_TRANSPORT_COMPLIANCE_V = 50.0
PPMS_TRANSPORT_HARMONIC = 1
PPMS_TRANSPORT_REFERENCE_TIMEOUT_S = 8.0
PPMS_SR830_REFERENCE_SLOPE = 1
PPMS_SR830_DEFAULT_TIME_CONSTANT = "1 s"


@dataclass
class SR830RangeState:
    """Per-lock-in auto-range memory of the PPMS SR830 rule in ``_autorange_sr830``."""

    sensitivity_index: int = 0
    low_range_count: int = 0
    low_range_target: int | None = None
    overload_floor: int | None = None
    floor_points_left: int = 0
    floor_for_run: bool = False
    failed_downranges: int = 0
    failed_range: int | None = None
    verify_downrange: bool = False
    seen_sensitivity: int | None = None
    seen_time_constant: int | None = None
    clear_latch_pending: bool = False


def sr830_change_settle_s(time_constant_code: int) -> float:
    """The wait after any SR830 range or time-constant change."""
    tau = SR830_TIME_CONSTANTS_S[int(time_constant_code)]
    return max(PPMS_SR830_CHANGE_SETTLE_MIN_S, PPMS_SR830_CHANGE_SETTLE_TAUS * tau)


def sr830_downrange_target(magnitude: float, old: int, floor: int) -> int:
    """The smallest range at or above ``floor`` (and at most
    PPMS_SR830_DOWNRANGE_MAX_STEPS codes below ``old``) whose full scale keeps
    R at or under PPMS_SR830_DOWNRANGE_FRACTION; ``old`` when none is smaller."""
    scales = NONLOCAL_SR830_FULL_SCALE_V
    lowest = max(0, int(floor), old - PPMS_SR830_DOWNRANGE_MAX_STEPS)
    target = old
    for index in range(old - 1, lowest - 1, -1):
        if magnitude <= PPMS_SR830_DOWNRANGE_FRACTION * scales[index]:
            target = index
        else:
            break
    return target


@dataclass(frozen=True)
class ScanRequest:
    """Immutable scan configuration captured at start."""

    mode: str
    sequence: tuple[tuple[int, int, int, float], ...]
    rate_oe_s: float
    stable_s: float
    approach_code: int
    transport_settings: dict[str, object]
    total_points: int
    sr830_tc_code: int = 10
    zurich_enabled: bool = False
    zurich_harmonic: str = "1+2+3"
    zurich_reference: str = "Trigger In 1"
    zurich_tau: float = PPMS_ZURICH_TIME_CONSTANT_S


class ScanEventSink(Protocol):
    """UI/observer callback contract (zero Tk types)."""

    def on_status(self, text: str) -> None: ...
    def on_transport_status(self, text: str) -> None: ...
    def on_eta(self, text: str) -> None: ...
    def on_progress(self, value: int) -> None: ...
    def on_environment_readback(self, data: dict[str, object]) -> None: ...
    def on_persistent_follow_up_ended(self, owner: str) -> None: ...
    def on_sr830_range(
        self, key: str, label: str, status: int, action: str, range_index: int | None
    ) -> None: ...
    def on_zurich_sample(self, sample: dict[str, object]) -> None: ...
    def on_zurich_autorange(self, action_text: str) -> None: ...
    def on_compliance_trip(self) -> None: ...
    def on_outputs_zeroed(self, results: dict[str, str]) -> None: ...
    def on_point_recorded(
        self,
        data: dict[str, object],
        progress: int,
        remaining_s: float,
        sample: dict[str, object],
    ) -> None: ...
    def on_motor_readback(self, data: dict[str, object]) -> None: ...
    def on_zero_persist_button_reset(self) -> None: ...
    def capture_plot_snapshots(self, recorder, points: int) -> None: ...
    def on_scan_finished(
        self,
        *,
        mode: str,
        outcome: str,
        status: str,
        results: dict[str, str] | None,
        outputs_confirmed: bool,
        field_note: str,
        error: BaseException | None,
        problems: list[str],
    ) -> None: ...
    def log(self, message: str) -> None: ...


def format_voltage_range(value) -> str:
    try:
        value = float(value)
    except (TypeError, ValueError):
        return "--"
    if not math.isfinite(value) or value <= 0:
        return "--"
    for factor, unit in ((1.0, "V"), (1e-3, "mV"), (1e-6, "uV"), (1e-9, "nV")):
        if value >= factor * (1 - 1e-9):
            return f"{value / factor:g} {unit}"
    return f"{value:g} V"


def format_sr830_full_scale(index) -> str:
    scales = NONLOCAL_SR830_FULL_SCALE_V
    if not isinstance(index, int) or not 0 <= index < len(scales):
        return "--"
    return format_voltage_range(scales[index])


def format_scan_duration(seconds: float) -> str:
    total = max(0, int(math.ceil(float(seconds))))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours:d} h {minutes:02d} min {secs:02d} s"
    if minutes:
        return f"{minutes:d} min {secs:02d} s"
    return f"{secs:d} s"


def ppms_field_is_ready(
    result: dict[str, object],
    target_oe: float,
    driven: bool = False,
    persistent: bool = False,
) -> bool:
    if driven and persistent:
        raise ValueError("ppms_field_is_ready cannot require both driven and persistent")
    measured = float(result["field_oe"])
    if persistent:
        return is_ppms_field_persistent(
            result.get("field_status", "")
        ) and ppms_field_within_tolerance(measured, target_oe)
    tolerance = max(
        PPMS_FIELD_TOLERANCE_OE, abs(target_oe) * PPMS_FIELD_RELATIVE_TOLERANCE
    )
    status = str(result.get("field_status", "")).casefold().replace(" ", "")
    if driven and "persistent" in status:
        return False
    stable_status = any(
        token in status for token in ("holding", "persistent", "stable", "standby")
    )
    return stable_status and abs(measured - target_oe) <= tolerance


def ppms_sr830_address(resource_name: str) -> int:
    match = re.fullmatch(
        r"GPIB\d*::(8|9|10)::INSTR", str(resource_name).strip(), flags=re.IGNORECASE
    )
    if match is None:
        raise ValueError("PPMS SR830 address must be GPIB 8, 9 or 10")
    return int(match.group(1))


class PPMSScanRunner:
    """Tk-independent PPMS measurement execution engine.

    Preserves the exact field/nested scan loops, harmonic passes, SR830 and
    Zurich MFLI acquisition/autorange, 6221 output-off readback, interrupted
    field zeroing, and deterministic Tk-independent recorder.close().
    """

    def __init__(
        self,
        state,
        *,
        post_ui: Callable[[Callable[[], None]], None],
        read_live_fn: Callable[[], dict[str, object]] | None = None,
    ) -> None:
        self.state = state
        self.post_ui = post_ui
        self._read_live_override = read_live_fn
        self._active_request: ScanRequest | None = None
        self._zurich_configured: bool = False
        # The last scan temperature set in this run, for the Wait s rule.
        self._temperature_held_at: float | None = None

    def _log(self, sink: ScanEventSink | None, message: str) -> None:
        if sink is not None:
            sink.log(message)
        else:
            self.state.logger(message)

    def _rec_event(self, name: str, **details) -> None:
        recorder = getattr(self.state, "run_recorder", None)
        if recorder is not None:
            recorder.event(name, **details)

    def _rec_check(self) -> None:
        recorder = self.state.run_recorder
        if recorder is not None:
            recorder.check()

    def _rec_append_row(self, row: dict[str, object]) -> None:
        recorder = self.state.run_recorder
        if recorder is None:
            raise RuntimeError("No active run recorder; acquisition stopped")
        recorder.append_row(row)

    def close_run(
        self, outcome: str, sink: ScanEventSink | None = None, **details
    ) -> list[str]:
        recorder = self.state.run_recorder
        self.state.run_recorder = None
        if recorder is None or recorder.closed:
            return []
        errors = recorder.close(outcome, **details)
        try:
            self._log(
                sink,
                f"PPMS run folder {recorder.directory}: {outcome}; {ppms_run_files_text(recorder)} closed",
            )
            if errors:
                self._log(sink, f"PPMS run log: {'; '.join(errors)}")
        except Exception:
            pass
        return errors

    def query_numbers(
        self, key: str, command: str, expected_count: int
    ) -> tuple[float, ...]:
        controller = self.state.ppms_instrument_controllers[key]
        last_response = ""
        last_error: BaseException | None = None
        zurich_cls = type(getattr(self.state, "zurich_controller", None))
        clear_queries = getattr(
            zurich_cls,
            "CLEAR_ON_READ_QUERIES",
            ZurichMFLIController.CLEAR_ON_READ_QUERIES,
        )
        once = command.strip().upper() in clear_queries
        with controller.lock:
            instrument = controller.instrument
            if instrument is None:
                raise RuntimeError(f"PPMS {controller.label} is not connected")
            for attempt in range(1, 2 if once else 4):
                try:
                    last_response = instrument.query(command).strip()
                    values = tuple(
                        float(part.strip()) for part in last_response.split(",")
                    )
                    if len(values) != expected_count:
                        raise ValueError(
                            f"expected {expected_count} values, received {len(values)}"
                        )
                    if not all(math.isfinite(value) for value in values):
                        raise ValueError("Reply contains a non-finite value")
                    return values
                except Exception as error:
                    last_error = error
                    if attempt >= 3:
                        break
                    try:
                        instrument.clear()
                    except Exception:
                        pass
                    time.sleep(0.08)
                    if once:
                        break
        raise RuntimeError(
            f"PPMS {controller.label} query {command!r} "
            + (
                "returned an abnormal reply (not asked again: it clears as it is read): "
                if once
                else "kept returning abnormal replies: "
            )
            + f"{last_response!r}"
        ) from last_error

    def query_lias(self, key: str, sink: ScanEventSink | None = None) -> int:
        try:
            value = self.query_numbers(key, "LIAS?", 1)[0]
            if not (float(value).is_integer() and 0 <= value <= 255):
                raise ValueError(f"not a status byte: {value!r}")
            return int(value)
        except Exception as error:
            if not self.state.ppms_instrument_controllers[key].connected:
                raise
            self._log(
                sink,
                f"PPMS {self.state.ppms_instrument_controllers[key].label} LIAS? reply unreadable ({error}); "
                "not asked again (it clears as it is read): the reading counts as overloaded",
            )
            return type(self.state.zurich_controller).SR830_LIAS_UNREADABLE

    def write_6221_checked(self, command: str) -> None:
        controller = self.state.ppms_instrument_controllers["6221"]
        with controller.lock:
            if self.state.scan_stop_event.is_set():
                raise PPMSScanCancelled("6221 setup cancelled")
            if controller.instrument is None:
                raise RuntimeError("PPMS Keithley 6221 is not connected")
            controller.instrument.write(command)
            time.sleep(0.03)
            response = controller.instrument.query("SYST:ERR?").strip()
            try:
                code = int(response.split(",", 1)[0].strip())
            except ValueError as error:
                raise RuntimeError(
                    f"6221 error status could not be parsed: {response}"
                ) from error
            if code != 0:
                raise RuntimeError(
                    f"6221 reported an error after {command!r}: {response}"
                )

    def write_sr830_checked(self, key: str, command: str) -> None:
        controller = self.state.ppms_instrument_controllers[key]
        with controller.lock:
            if controller.instrument is None:
                raise RuntimeError(f"PPMS {controller.label} is not connected")
            controller.instrument.write(command)
            time.sleep(0.03)
            event_status = int(round(self.query_numbers(key, "*ESR?", 1)[0]))
            if event_status & 0x30:
                raise RuntimeError(
                    f"{controller.label} rejected {command!r}; *ESR?={event_status}"
                )

    def initialize_6221(self) -> None:
        controller = self.state.ppms_instrument_controllers["6221"]
        with controller.lock:
            if self.query_numbers("6221", K6221_OUTPUT_LOW_QUERY, 1)[0] == 0:
                return
            controller.instrument.write("*CLS")
            self.write_sr830_checked("6221", K6221_OUTPUT_LOW_FLOATING)
            state = self.query_numbers("6221", K6221_OUTPUT_LOW_QUERY, 1)[0]
        if state != 0:
            raise RuntimeError(
                f"6221 output low stayed earth-grounded (OUTP:LTE? returned {state:g}); set TRIAX -> OUTPUT LOW -> FLOATING on the front panel"
            )

    def read_live(self) -> dict[str, object]:
        if self._read_live_override is not None:
            return self._read_live_override()
        result = self.state.ppms_environment_controller.read_environment()
        if getattr(self.state.ppms_environment_controller, "backend", "") == PPMS_QDINSTRUMENT_BACKEND:
            try:
                motor_data = PPMSMotorDebug(
                    self.state.ppms_environment_controller.active
                ).read()
                result["motor_display"] = (
                    f"{motor_data['angle_deg']:.4f}° / {motor_data['status']}"
                )
            except Exception as error:
                result["motor_display"] = f"Motor unavailable: {error}"
        return result

    def lockin_settle(
        self,
        stable_s: float,
        active_lockins,
        zurich: bool,
        fallback_code: int | None = None,
        zurich_tau: float | None = None,
    ) -> tuple[float, float, str]:
        codes = self.state.sr830_time_constant_codes
        meters = []
        for key in active_lockins:
            code = codes.get(key)
            if code is None and fallback_code is not None:
                code = fallback_code
            if code is None:
                code = 10
            meters.append(
                (SR830_TIME_CONSTANTS_S[int(code)], PPMS_SR830_LABELS.get(key, key))
            )
        if zurich:
            if zurich_tau is None and self._active_request is not None:
                zurich_tau = self._active_request.zurich_tau
            tau = float(
                PPMS_ZURICH_TIME_CONSTANT_S if zurich_tau is None else zurich_tau
            )
            if not math.isfinite(tau) or tau <= 0:
                tau = PPMS_ZURICH_TIME_CONSTANT_S
            meters.append((tau, "the Zurich"))
        slowest, meter = max(meters, key=lambda item: item[0], default=(0.0, ""))
        return (
            ppms_lockin_settle_s(stable_s, [tau for tau, _name in meters]),
            slowest,
            meter,
        )

    def _point_settle(
        self, stable_s: float, active_lockins, sink: ScanEventSink | None
    ) -> tuple[float, float]:
        req = self._active_request
        zurich = bool(req.zurich_enabled) if req is not None else False
        fallback_code = req.sr830_tc_code if req is not None else 10
        zurich_tau = req.zurich_tau if req is not None else None
        settle, slowest, meter = self.lockin_settle(
            stable_s,
            active_lockins,
            zurich,
            fallback_code=fallback_code,
            zurich_tau=zurich_tau,
        )
        if self.state.scan_settle_logged != settle:
            self.state.scan_settle_logged = settle
            self._log(
                sink,
                "PPMS scan: each reading now waits "
                + ppms_lockin_settle_text(stable_s, settle, slowest, meter),
            )
            status = f"Each reading now waits {ppms_settle_status_text(settle)} s" + (
                f": {LOCKIN_SETTLE_TAUS:g} x {ppms_settle_status_text(slowest)} s TC of {meter}"
                if slowest and settle > stable_s
                else " (Settle s)"
            )
            if sink is not None and not self.state.closed:
                self.post_ui(lambda s=status: sink.on_status(s))
        return settle, slowest

    def _read_sr830_time_constant_for_scan(
        self, key: str, address: int, sink: ScanEventSink | None
    ) -> None:
        verified = self.state.sr830_time_constant_codes
        previous = verified.pop(key, None)
        code = int(round(self.query_numbers(key, "OFLT?", 1)[0]))
        if not 0 <= code < len(SR830_TIME_CONSTANTS_S):
            raise RuntimeError(
                f"SR830 #{address} time-constant readback invalid: OFLT={code}"
            )
        verified[key] = code
        if previous is not None and code != previous:
            self._log(
                sink,
                f"PPMS {self.state.ppms_instrument_controllers[key].label}: the time constant reads "
                f"{SR830_TIME_CONSTANTS_S[code]:g} s (OFLT {code}), not the "
                f"{SR830_TIME_CONSTANTS_S[previous]:g} s last set (changed on the front panel?); "
                "the scan records the value read and counts it in the wait before each reading",
            )

    @staticmethod
    def _forget_sr830_floor(state) -> None:
        state.overload_floor = None
        state.floor_points_left = 0
        state.floor_for_run = False
        state.failed_downranges = 0
        state.failed_range = None

    def clear_sr830_range_floor(self, keys=None, zurich=None) -> None:
        """A new run (scan start, a scan's new first point): every range may
        be tried again."""
        for key, state in dict(self.state.sr830_range_states).items():
            if keys is None or key in keys:
                self._forget_sr830_floor(state)
        if keys is None if zurich is None else zurich:
            forget = getattr(
                getattr(self.state, "zurich_controller", None),
                "forget_mfli_range_guard",
                None,
            )
            if callable(forget):
                forget()

    def forget_sr830_range_counts(
        self, key: str, time_constant_code: int | None = None
    ) -> None:
        """A time-constant or range change: counts, floor and failures made
        before it no longer apply.  ``time_constant_code``: the time constant
        the program just set, so it is not taken for a change by hand."""
        state = self.state.sr830_range_states.get(key)
        if state is None:
            return
        state.low_range_count = 0
        state.low_range_target = None
        state.verify_downrange = False
        self._forget_sr830_floor(state)
        if time_constant_code is not None:
            state.seen_time_constant = int(time_constant_code)

    def _read_sr830_status(
        self, key: str, fresh: bool = False, sink: ScanEventSink | None = None
    ) -> int:
        state = self.state.sr830_range_states.get(key)
        if state is not None and getattr(state, "clear_latch_pending", False):
            self.query_lias(key, sink)
            state.clear_latch_pending = False
        if fresh:
            self.query_lias(key, sink)
        return self.query_lias(key, sink)

    def _autorange_sr830(
        self,
        key: str,
        r_value: float,
        status: int,
        enabled: bool = True,
        allow_down: bool = True,
        sink: ScanEventSink | None = None,
    ) -> float:
        """One reading's auto-range step.  Returns the seconds to wait before
        the next reading may be used (0 when nothing changed).

        - Any change of range or time constant, by this rule or by hand on
          the front panel, waits sr830_change_settle_s; nothing read in the
          wait is kept (the caller discards it).
        - An overload steps up one code at once and holds that range as a
          floor for PPMS_SR830_FLOOR_POINTS points.
        - A step down needs PPMS_SR830_DOWNRANGE_READINGS points in a row
          (``allow_down``: a point's first reading, or an idle poll) and goes
          straight to the range sr830_downrange_target picks.
        - A step down that still overloads after its wait has failed; after
          PPMS_SR830_FAILED_DOWNRANGES_TO_STOP failures in a row the floor
          holds for the rest of the run.
        """
        controller = self.state.ppms_instrument_controllers[key]
        with controller.lock:
            state = self.state.sr830_range_states.get(key)
            if state is None:
                state = SR830RangeState()
                self.state.sr830_range_states[key] = state
            old = int(self.query_numbers(key, "SENS?", 1)[0])
            scales = NONLOCAL_SR830_FULL_SCALE_V
            top = len(scales) - 1
            if not 0 <= old <= top:
                raise RuntimeError("SR830 sensitivity readback invalid")
            tc_code = int(round(self.query_numbers(key, "OFLT?", 1)[0]))
            if not 0 <= tc_code < len(SR830_TIME_CONSTANTS_S):
                raise RuntimeError("SR830 time-constant readback invalid")
            magnitude = abs(float(r_value))
            if not math.isfinite(magnitude):
                raise RuntimeError("SR830 amplitude readback invalid")
            seen_sens = getattr(state, "seen_sensitivity", None)
            seen_tc = getattr(state, "seen_time_constant", None)
            state.sensitivity_index = old
            # seen_sens and seen_tc above keep the values before this reading,
            # for the comparison below.  Recording the new ones here makes a
            # change count once: this call returns its whole wait, and
            # average_transport_sample waits it out and starts the point again.
            state.seen_sensitivity = old
            state.seen_time_constant = tc_code
            overloaded = bool(status & 7)
            action = ""
            changed = []
            if seen_sens is not None and seen_sens != old:
                changed.append(f"SENS {seen_sens}->{old}")
            if seen_tc is not None and seen_tc != tc_code:
                changed.append(
                    f"time constant {SR830_TIME_CONSTANTS_S[seen_tc]:g} s->"
                    f"{SR830_TIME_CONSTANTS_S[tc_code]:g} s"
                )
            if changed:
                # Changed outside this rule: wait, then judge afresh.
                self.forget_sr830_range_counts(key)
                state.clear_latch_pending = True
                action = ", ".join(changed) + " (changed on the instrument)"
            else:
                verifying = bool(getattr(state, "verify_downrange", False))
                state.verify_downrange = False
                floor = getattr(state, "overload_floor", None)
                if (
                    allow_down
                    and floor is not None
                    and not getattr(state, "floor_for_run", False)
                ):
                    left = int(getattr(state, "floor_points_left", 0) or 0)
                    if left <= 0:
                        state.overload_floor = floor = None
                    else:
                        state.floor_points_left = left - 1
                if overloaded:
                    if old >= top:
                        if sink is not None:
                            self.post_ui(
                                lambda: sink.on_sr830_range(
                                    key, "OVERLOAD; at maximum range", status, "", old
                                )
                            )
                        raise PPMSLockinRangeError(
                            f"{controller.label} OVERLOAD: already at maximum sensitivity, check the input and gain"
                        )
                    requested = old + 1
                    self._write_sr830_range(controller, requested, "autorange")
                    state.sensitivity_index = state.seen_sensitivity = requested
                    state.clear_latch_pending = True
                    state.low_range_count = 0
                    state.low_range_target = None
                    state.overload_floor = max(floor or 0, requested)
                    if verifying:
                        # The step down to ``old`` failed: a retry goes no
                        # lower than ``old``, and two failures in a row hold
                        # the floor for the rest of the run.
                        state.failed_range = old
                        state.failed_downranges = (
                            int(getattr(state, "failed_downranges", 0) or 0) + 1
                        )
                        if (
                            state.failed_downranges
                            >= PPMS_SR830_FAILED_DOWNRANGES_TO_STOP
                        ):
                            state.floor_for_run = True
                    if not getattr(state, "floor_for_run", False):
                        state.floor_points_left = PPMS_SR830_FLOOR_POINTS
                    action = f"SENS {old}->{requested} (overload)"
                else:
                    if verifying:
                        state.failed_downranges = 0
                        state.failed_range = None
                    if allow_down:
                        target = old
                        if enabled and not (status & 8):
                            target = sr830_downrange_target(
                                magnitude,
                                old,
                                max(
                                    floor or 0,
                                    getattr(state, "failed_range", None) or 0,
                                ),
                            )
                        if target < old:
                            count = int(getattr(state, "low_range_count", 0) or 0) + 1
                            previous = getattr(state, "low_range_target", None)
                            # Of the points that asked, the larger range.
                            target = target if previous is None else max(previous, target)
                            if count >= PPMS_SR830_DOWNRANGE_READINGS:
                                self._write_sr830_range(controller, target, "range-down")
                                state.sensitivity_index = state.seen_sensitivity = target
                                state.low_range_count = 0
                                state.low_range_target = None
                                state.verify_downrange = True
                                state.clear_latch_pending = True
                                action = f"SENS {old}->{target} (low signal)"
                            else:
                                state.low_range_count = count
                                state.low_range_target = target
                        else:
                            state.low_range_count = 0
                            state.low_range_target = None
            settle = sr830_change_settle_s(tc_code) if action else 0.0
            if action:
                # Every change of range or time constant, in the run's log.
                reason = re.search(r"\(([^)]*)\)$", action)
                self._rec_event(
                    "sr830_range",
                    lockin=controller.label,
                    from_range=format_sr830_full_scale(
                        seen_sens if changed and seen_sens is not None else old
                    ),
                    to_range=format_sr830_full_scale(state.sensitivity_index),
                    reason=reason.group(1) if reason else "",
                    change=action,
                    wait_s=settle,
                )
            label = ("OVERLOAD; " if overloaded else "") + (
                f"autorange {action}; waiting {settle:g} s"
                if action
                else "reference locked"
                if not status & 8
                else "reference unlocked"
            )
            if sink is not None:
                idx = state.sensitivity_index
                self.post_ui(
                    lambda: sink.on_sr830_range(key, label, status, action, idx)
                )
            return settle

    @staticmethod
    def _write_sr830_range(controller, requested: int, what: str) -> None:
        controller.instrument.write(f"SENS {requested}")
        actual = float(controller.instrument.query("SENS?").strip())
        if actual != requested:
            raise RuntimeError(
                f"SR830 {what} readback mismatch: requested {requested}, read {actual}"
            )

    def _configure_zurich_for_scan(self) -> None:
        req = self._active_request
        if req is not None and req.zurich_enabled and not self._zurich_configured:
            zurich = self.state.zurich_controller
            with zurich.lock:
                harmonic_mode = str(req.zurich_harmonic)
                dual = harmonic_mode in ("1+2", "1+2+3")
                problem = self.state.zurich_needs_md_text(harmonic_mode)
                if problem:
                    raise RuntimeError(problem)
                zurich.configure_mfli(
                    "AC",
                    1 if dual else int(harmonic_mode),
                    "R",
                    reference_source=req.zurich_reference,
                    sample_rate_hz=NONLOCAL_SAMPLE_HZ,
                    input_impedance="10 MΩ",
                    input_scaling=1.0,
                    timeconstant_s=req.zurich_tau,
                    external_reference_demodulator=(
                        3 if zurich.mfli_has_multi_demod() else None
                    ),
                )
                if dual:
                    zurich.configure_second_harmonic(req.zurich_tau)
                if harmonic_mode == "1+2+3":
                    zurich.configure_third_harmonic(req.zurich_tau)
                zurich.disable_unused_ppms_demods(harmonic_mode)
            self._zurich_configured = True

    def configure_transport_scan(
        self, settings: dict[str, object], sink: ScanEventSink | None = None
    ) -> None:
        self._configure_zurich_for_scan()
        if self.state.scan_stop_event.is_set():
            raise PPMSScanCancelled("Scan stopped; current source not reconfigured")
        active_lockins = tuple(settings["active_lockins"])
        required = ("6221", *active_lockins)
        missing = [
            self.state.ppms_instrument_controllers[key].label
            for key in required
            if not self.state.ppms_instrument_controllers[key].connected
        ]
        if missing:
            raise RuntimeError("Please connect first: " + ", ".join(missing))
        self.state.last_current_trip = False
        self.clear_sr830_range_floor(active_lockins, zurich=True)
        current_rms_ma = float(settings["current_rms_ma"])
        frequency_hz = float(settings["frequency_hz"])
        compliance_v = float(settings["compliance_v"])
        validated = validate_ppms_transport_scan_settings(
            current_rms_ma,
            frequency_hz,
            compliance_v,
            settings["harmonic_a"],
            settings["harmonic_b"],
            active_lockins,
            allow_no_lockins=bool(settings.get("allow_no_lockins", False)),
        )
        peak_a = validated["peak_a"]
        sweep_peak = float(settings.get("continuous_sweep_peak_a", peak_a))
        if not math.isfinite(sweep_peak) or not peak_a <= sweep_peak <= K6221_MAX_ABS_CURRENT_A:
            raise ValueError("Invalid continuous current sweep range")
        source = self.state.ppms_instrument_controllers["6221"]
        source.safe_output_off()
        with source.lock:
            source.instrument.write("*RST")
            source.instrument.write("*CLS")
        self.initialize_6221()
        if "continuous_sweep_peak_a" in settings:
            self.write_6221_checked(f"SOUR:CURR:RANG {sweep_peak:.12e}")
            actual_range = self.query_numbers("6221", "SOUR:CURR:RANG?", 1)[0]
            if actual_range * 1.05 + 1e-12 < sweep_peak:
                raise RuntimeError("6221 current range is too small for the sweep")
        for command in (
            f"CURR:COMP {compliance_v:.12g}",
            "SOUR:WAVE:FUNC SIN",
            f"SOUR:WAVE:FREQ {frequency_hz:.12g}",
            f"SOUR:WAVE:AMPL {peak_a:.12e}",
            "SOUR:WAVE:OFFS 0",
            "SOUR:WAVE:RANG FIX"
            if "continuous_sweep_peak_a" in settings
            else "SOUR:WAVE:RANG BEST",
            "SOUR:WAVE:DUR:CYCL INF",
            f"SOUR:WAVE:PMAR {NONLOCAL_MARKER_PHASE_DEG:g}",
            f"SOUR:WAVE:PMAR:OLIN {NONLOCAL_MARKER_LINE}",
            "SOUR:WAVE:PMAR:STAT ON",
            "OUTP OFF",
        ):
            self.write_6221_checked(command)
        actual_compliance = self.query_numbers("6221", "CURR:COMP?", 1)[0]
        actual_frequency = self.query_numbers("6221", "SOUR:WAVE:FREQ?", 1)[0]
        actual_peak = self.query_numbers("6221", "SOUR:WAVE:AMPL?", 1)[0]
        if not math.isclose(
            actual_compliance, compliance_v, rel_tol=0.0005, abs_tol=1e-06
        ):
            raise RuntimeError(
                f"6221 compliance readback mismatch: requested {compliance_v:g} V, read {actual_compliance:g} V"
            )
        frequency_tol_hz = settings.get("frequency_readback_tol_hz")
        if not (
            math.isclose(actual_frequency, frequency_hz, rel_tol=0.005, abs_tol=0.1)
            if frequency_tol_hz is None
            else abs(actual_frequency - frequency_hz) <= float(frequency_tol_hz)
        ):
            raise RuntimeError(
                f"6221 frequency readback mismatch: requested {frequency_hz:g} Hz, read {actual_frequency:g} Hz"
            )
        if not math.isclose(actual_peak, peak_a, rel_tol=5e-4, abs_tol=1e-12):
            raise RuntimeError(
                f"6221 amplitude readback mismatch: requested {peak_a:g} Apeak, read {actual_peak:g} Apeak"
            )
        harmonic_keys = PPMS_SR830_HARMONIC_SETTING_KEYS
        for key in active_lockins:
            controller = self.state.ppms_instrument_controllers[key]
            self.write_sr830_checked(key, "ILIN 0")
            self.write_sr830_checked(key, "SYNC 0")
            harmonic = int(settings[harmonic_keys[key]])
            address = ppms_sr830_address(controller.resource_name)
            actual_harmonic = int(round(self.query_numbers(key, "HARM?", 1)[0]))
            if actual_harmonic != harmonic:
                self.write_sr830_checked(key, f"HARM {harmonic}")
                actual_harmonic = int(round(self.query_numbers(key, "HARM?", 1)[0]))
            reference_mode = int(round(self.query_numbers(key, "FMOD?", 1)[0]))
            reference_slope = int(round(self.query_numbers(key, "RSLP?", 1)[0]))
            if reference_mode != 0 or reference_slope != PPMS_SR830_REFERENCE_SLOPE:
                self.write_sr830_checked(key, "FMOD 0")
                self.write_sr830_checked(key, f"RSLP {PPMS_SR830_REFERENCE_SLOPE}")
                reference_mode = int(round(self.query_numbers(key, "FMOD?", 1)[0]))
                reference_slope = int(round(self.query_numbers(key, "RSLP?", 1)[0]))
            if (
                actual_harmonic != harmonic
                or reference_mode != 0
                or reference_slope != PPMS_SR830_REFERENCE_SLOPE
            ):
                raise RuntimeError(
                    f"SR830 #{address} configuration readback mismatch: HARM={actual_harmonic}, FMOD={reference_mode}, RSLP={reference_slope}"
                )
            self._read_sr830_time_constant_for_scan(key, address, sink)
        for command in ("SOUR:WAVE:ABOR", "SOUR:WAVE:ARM", "SOUR:WAVE:INIT"):
            self.write_6221_checked(command)
        output_on = int(round(self.query_numbers("6221", "OUTP?", 1)[0]))
        if output_on != 1:
            raise RuntimeError("6221 sine output did not turn on")
        reference_timeout_s = float(
            settings.get("reference_timeout_s", PPMS_TRANSPORT_REFERENCE_TIMEOUT_S)
        )
        deadline = time.monotonic() + reference_timeout_s
        last_reference = {}
        while time.monotonic() < deadline:
            locked = True
            for key in active_lockins:
                frequency = self.query_numbers(key, "FREQ?", 1)[0]
                status = self.query_lias(key, sink)
                last_reference[key] = (frequency, status)
                if status & 8 or not math.isclose(
                    frequency, frequency_hz, rel_tol=0.005, abs_tol=0.1
                ):
                    locked = False
            if locked:
                if sink is not None:
                    self.post_ui(
                        lambda c=current_rms_ma, f=frequency_hz: sink.on_transport_status(
                            f"Transport acquisition: 6221 {c:g} mA RMS / {f:g} Hz ON; connected SR830 external references locked"
                        )
                    )
                return
            if self.state.scan_stop_event.wait(0.2):
                raise PPMSScanCancelled(
                    "Stopped as requested while waiting for the lock-in reference"
                )
        detail = "; ".join(
            f"SR830 #{ppms_sr830_address(self.state.ppms_instrument_controllers[key].resource_name)}: {value[0]:.6g} Hz, LIAS={value[1]}"
            for key, value in last_reference.items()
        )
        raise RuntimeError(
            f"Connected SR830 failed to lock the 6221 external reference within {reference_timeout_s:g} s; {detail}"
        )

    def update_transport_current(self, settings: dict[str, object]) -> None:
        if self.state.scan_stop_event.is_set() or self.state.closed:
            raise PPMSScanCancelled("Scan stopped; current not updated")
        validated = validate_ppms_transport_scan_settings(
            settings["current_rms_ma"],
            settings["frequency_hz"],
            settings["compliance_v"],
            settings["harmonic_a"],
            settings["harmonic_b"],
            settings["active_lockins"],
            allow_no_lockins=bool(settings.get("allow_no_lockins", False)),
        )
        peak = validated["peak_a"]
        if peak > settings["continuous_sweep_peak_a"] + 1e-12:
            raise ValueError("Current target exceeds reserved sweep range")
        if self.query_numbers("6221", "OUTP?", 1)[0] != 1:
            raise RuntimeError("6221 output is off; continuous sweep cannot continue")
        self.write_6221_checked(f"SOUR:WAVE:AMPL {peak:.12e}")
        actual = self.query_numbers("6221", "SOUR:WAVE:AMPL?", 1)[0]
        if not math.isclose(actual, peak, rel_tol=5e-4, abs_tol=1e-12):
            raise RuntimeError("6221 live amplitude readback mismatch")
        if self.query_numbers("6221", "OUTP?", 1)[0] != 1:
            raise RuntimeError("6221 output stopped during amplitude update")

    def read_transport_sample(
        self,
        expected_frequency_hz: float,
        active_lockins: tuple[str, ...],
        allow_down: bool = True,
        sink: ScanEventSink | None = None,
    ) -> dict[str, object]:
        output_on = int(round(self.query_numbers("6221", "OUTP?", 1)[0]))
        measurement_condition = int(
            round(self.query_numbers("6221", "STAT:MEAS:COND?", 1)[0])
        )
        if output_on != 1:
            raise RuntimeError("6221 output turned off unexpectedly during the scan")
        if measurement_condition & 8:
            self.state.last_current_trip = True
            if sink is not None:
                self.post_ui(sink.on_compliance_trip)
            raise RuntimeError(
                "6221 hit compliance; scan stopped and output turned off"
            )
        sample: dict[str, object] = {
            "6221_output_on": True,
            "6221_measurement_condition": measurement_condition,
        }
        zero_current = self.query_numbers("6221", "SOUR:WAVE:AMPL?", 1)[0] == 0.0
        for key in active_lockins:
            address = ppms_sr830_address(
                self.state.ppms_instrument_controllers[key].resource_name
            )
            prefix = f"sr830_{address}"
            x, y, r_value, theta, frequency = self.query_numbers(
                key, "SNAP? 1,2,3,4,9", 5
            )
            lia_status = self._read_sr830_status(key, sink=sink)
            reference_valid = not (lia_status & 8) and math.isclose(
                frequency, expected_frequency_hz, rel_tol=0.005, abs_tol=0.1
            )
            sample.update(
                {
                    f"{prefix}_x_v": x,
                    f"{prefix}_y_v": y,
                    f"{prefix}_r_v": r_value,
                    f"{prefix}_theta_deg": theta,
                    f"{prefix}_frequency_hz": frequency,
                    f"{prefix}_lias": lia_status,
                    f"{prefix}_reference_valid": reference_valid,
                }
            )
            settling = self._autorange_sr830(
                key,
                r_value,
                lia_status,
                enabled=not zero_current,
                allow_down=allow_down,
                sink=sink,
            )
            sample["range_settle_s"] = max(sample.get("range_settle_s", 0.0), settling)
            sample[f"{prefix}_overload"] = bool(lia_status & 7)
            sample[f"{prefix}_sensitivity_index"] = self.state.sr830_range_states[
                key
            ].sensitivity_index
        return sample

    def read_zurich_ranged(
        self,
        frequency: float,
        *,
        scanning: bool = False,
        sink: ScanEventSink | None = None,
    ) -> dict[str, object]:
        actions: list[str] = []
        for attempt in range(4):
            if (
                self.state.closed
                or (scanning and self.state.scan_stop_event.is_set())
            ):
                raise PPMSScanCancelled("Zurich autorange wait cancelled")
            enabled = (
                scanning or self.state.idle_autorange_enabled
            ) and not self.state.k6221_zero_output
            initial = enabled and self.state.zurich_autorange_pending
            with self.state.zurich_controller.lock:
                sample = self.state.zurich_controller.read_stfmr_mfli(
                    frequency,
                    auto_range=enabled,
                    initial=initial,
                    attempts=attempt,
                )
            if initial:
                self.state.zurich_autorange_pending = False
            action = sample.get("auto_range", "")
            if not action:
                return dict(sample, ppms_autorange_actions="; ".join(actions))
            actions.append(str(action))
            self._log(sink, f"PPMS Zurich autorange: {action}")
            if sink is not None:
                text = str(action)
                self.post_ui(lambda t=text: sink.on_zurich_autorange(t))
            tau = float(
                self.state.zurich_controller.mfli_config.get(
                    "timeconstant_s", PPMS_ZURICH_TIME_CONSTANT_S
                )
            )
            deadline = time.monotonic() + max(0.2, 10.0 * tau)
            while time.monotonic() < deadline:
                if (
                    self.state.closed
                    or (scanning and self.state.scan_stop_event.is_set())
                ):
                    raise PPMSScanCancelled("Zurich autorange wait cancelled")
                time.sleep(min(0.05, max(0.0, deadline - time.monotonic())))
        raise RuntimeError(
            "Zurich autorange did not settle; current point not saved; field kept"
        )

    def average_transport_sample(
        self,
        frequency: float,
        lockins: tuple[str, ...],
        duration: float,
        sink: ScanEventSink | None = None,
    ) -> dict[str, object]:
        start = call_start = time.monotonic()
        range_limit_s = PPMS_SR830_RANGE_LIMIT_S
        count, sums, last = 0, {}, None
        overloaded_samples = 0
        range_wait_s = 0.0
        first_reading = True
        trace = self.state.sample_trace
        if trace is not None:
            trace.clear()
        while True:
            if self.state.scan_stop_event.is_set() or self.state.closed:
                raise PPMSScanCancelled(
                    "Acquisition aborted; the unfinished point is not saved"
                )
            sample = self.read_transport_sample(
                frequency, lockins, first_reading, sink=sink
            )
            first_reading = False
            if self.state.scan_stop_event.is_set() or self.state.closed:
                raise PPMSScanCancelled(
                    "Acquisition aborted; the unfinished point is not saved"
                )
            settling = float(sample.get("range_settle_s", 0.0))
            if settling:
                range_limit_s = max(
                    range_limit_s, PPMS_SR830_RANGE_LIMIT_STEPS * settling
                )
                if time.monotonic() + settling > call_start + range_limit_s:
                    raise PPMSLockinRangeError(
                        f"SR830 autorange did not settle within {range_limit_s:.0f} s; current point not saved"
                    )
                if self.state.scan_stop_event.wait(settling):
                    raise PPMSScanCancelled(
                        "Autorange wait stopped; current point not saved"
                    )
                # Nothing read before or during the wait is kept: the
                # point's averaging starts again after it.
                range_wait_s += settling
                start = time.monotonic()
                count, sums, overloaded_samples = 0, {}, 0
                if trace is not None:
                    trace.clear()
                continue
            for name, value in sample.items():
                if name.endswith("_reference_valid") and not value:
                    raise RuntimeError(
                        "SR830 reference unlocked or frequency mismatch during acquisition; acquisition stopped"
                    )
            if any(
                name.endswith("_overload") and value for name, value in sample.items()
            ):
                overloaded_samples += 1
                last = dict(sample)
            else:
                for name, value in sample.items():
                    if name.endswith(("_x_v", "_y_v", "_frequency_hz")):
                        sums[name] = sums.get(name, 0.0) + float(value)
                count += 1
                last = dict(sample)
                if trace is not None:
                    trace.append(
                        (
                            time.monotonic(),
                            {
                                name: float(value)
                                for name, value in sample.items()
                                if name.endswith(("_x_v", "_y_v"))
                            },
                        )
                    )
            remaining = duration - (time.monotonic() - start)
            if remaining <= 0:
                if count == 0:
                    raise PPMSLockinRangeError(
                        "Every SR830 reading in the acquisition window was overloaded; current point not saved"
                    )
                break
            if self.state.scan_stop_event.wait(min(0.05, remaining)):
                raise PPMSScanCancelled(
                    "Acquisition aborted; the unfinished point is not saved"
                )
        for name, value in sums.items():
            last[name] = value / count
        for name in sums:
            if name.endswith("_x_v"):
                prefix = name[:-4]
                x, y = last[name], last[prefix + "_y_v"]
                last[prefix + "_r_v"] = math.hypot(x, y)
                last[prefix + "_theta_deg"] = math.degrees(math.atan2(y, x))
        last.update(
            acquisition_s=duration,
            acquisition_elapsed_s=time.monotonic() - start,
            sample_count=count,
            overloaded_sample_count=overloaded_samples,
            range_wait_s=range_wait_s,
        )
        if self._active_request is not None and self._active_request.zurich_enabled:
            with self.state.zurich_controller.lock:
                all_demods = self.state.zurich_controller.read_mfli_four_demods()
                measured = (
                    self.read_zurich_ranged(frequency, scanning=True, sink=sink)
                    if all_demods["zurich_demod1_enabled"]
                    else None
                )
                if measured is not None and measured.get("ppms_autorange_actions"):
                    all_demods = self.state.zurich_controller.read_mfli_four_demods()
            if measured is not None and (
                not measured["reference_valid"] or measured.get("input_overload")
            ):
                raise RuntimeError(
                    f"Zurich reference unlocked or input overload: {measured['status_text']}; field kept"
                )
            if measured is not None and not all(
                math.isfinite(float(measured[k]))
                for k in ("X", "Y", "R", "phase_deg")
            ):
                raise RuntimeError("Zurich readback is not finite; field kept")
            last.update(all_demods)
            last.update(
                zurich_x_v=all_demods["zurich_demod1_x_v"],
                zurich_y_v=all_demods["zurich_demod1_y_v"],
                zurich_r_v=all_demods["zurich_demod1_r_v"],
                zurich_theta_deg=all_demods["zurich_demod1_theta_deg"],
                zurich_reference_hz=(
                    measured["reference_frequency_hz"]
                    if measured is not None
                    else ""
                ),
                zurich_harmonic=self._active_request.zurich_harmonic,
                zurich_sample_count=int(measured is not None),
                zurich_input_range_v=(
                    measured.get("input_range_v", "") if measured else ""
                ),
                zurich_autorange=(
                    measured.get("ppms_autorange_actions", "") if measured else ""
                ),
            )
            if measured is not None and sink is not None:
                snapshot = dict(measured)
                self.post_ui(lambda s=snapshot: sink.on_zurich_sample(s))
        return last

    @staticmethod
    def first_point_settled(previous, current) -> bool:
        scales = NONLOCAL_SR830_FULL_SCALE_V
        checked = False
        for name, value in current.items():
            if not name.endswith("_x_v") or name not in previous:
                continue
            prefix = name[:-4]
            try:
                x0, y0 = float(previous[name]), float(previous[prefix + "_y_v"])
                x1, y1 = float(value), float(current[prefix + "_y_v"])
            except (KeyError, TypeError, ValueError):
                continue
            if not all(math.isfinite(v) for v in (x0, y0, x1, y1)):
                return False
            floor = 0.0
            index = current.get(prefix + "_sensitivity_index")
            if isinstance(index, int) and 0 <= index < len(scales):
                floor = PPMS_FIRST_POINT_FLOOR_FRACTION * scales[index]
            elif prefix.startswith("zurich"):
                try:
                    input_range = float(current.get("zurich_input_range_v", ""))
                except (TypeError, ValueError):
                    input_range = math.nan
                if math.isfinite(input_range) and input_range > 0:
                    floor = PPMS_FIRST_POINT_FLOOR_FRACTION * input_range
            tolerance = max(
                PPMS_FIRST_POINT_TOLERANCE_FRACTION * math.hypot(x1, y1), floor
            )
            checked = True
            if abs(x1 - x0) > tolerance or abs(y1 - y0) > tolerance:
                return False
        return checked

    def _acquire_first_point(
        self,
        frequency: float,
        lockins: tuple[str, ...],
        acquisition_s: float,
        sink: ScanEventSink | None = None,
    ) -> tuple[dict[str, object], int]:
        self.clear_sr830_range_floor()
        previous = None
        sample = None
        range_wait_s = 0.0
        for window in range(1, PPMS_FIRST_POINT_MAX_WINDOWS + 1):
            if sink is not None:
                self.post_ui(
                    lambda w=window: sink.on_status(
                        f"First point: settling, window {w}/{PPMS_FIRST_POINT_MAX_WINDOWS} of {acquisition_s:g} s…"
                    )
                )
            sample = self.average_transport_sample(
                frequency, lockins, acquisition_s, sink=sink
            )
            range_wait_s += float(sample.get("range_wait_s", 0.0) or 0.0)
            sample["range_wait_s"] = range_wait_s
            if previous is not None and self.first_point_settled(previous, sample):
                return sample, window
            previous = sample
        self._log(
            sink,
            f"PPMS first point did not settle within {PPMS_FIRST_POINT_MAX_WINDOWS} windows; keeping the last one",
        )
        return sample, PPMS_FIRST_POINT_MAX_WINDOWS

    def wait_zurich_reference(
        self,
        frequency: float,
        timeout_s: float,
        previous_hz: float | None = None,
        sink: ScanEventSink | None = None,
    ) -> None:
        frequency = float(frequency)
        self.state.zurich_expected_frequency = frequency
        if self._active_request is None or not self._active_request.zurich_enabled:
            return
        stop = self.state.scan_stop_event
        try:
            previous = float(previous_hz)
        except (TypeError, ValueError):
            previous = math.nan
        unchanged = (
            not math.isfinite(previous)
            or abs(previous - frequency) <= PPMS_FREQUENCY_READBACK_TOL_HZ
        )
        deadline = time.monotonic() + float(timeout_s)
        in_a_row = 0
        while True:
            if stop.is_set() or self.state.closed:
                raise PPMSScanCancelled(
                    "Stopped as requested while waiting for the Zurich reference"
                )
            with self.state.zurich_controller.lock:
                sample = self.state.zurich_controller.read_mfli(frequency)
            try:
                reported = float(sample.get("reference_frequency_hz"))
            except (TypeError, ValueError):
                reported = math.nan
            followed = unchanged or (
                math.isfinite(reported)
                and abs(reported - frequency) < abs(reported - previous)
            )
            if sample.get("reference_valid") and followed:
                in_a_row += 1
                if in_a_row >= PPMS_ZURICH_LOCK_READS:
                    if sink is not None:
                        snapshot = dict(sample)
                        self.post_ui(lambda s=snapshot: sink.on_zurich_sample(s))
                    return
            else:
                in_a_row = 0
            if time.monotonic() >= deadline:
                raise RuntimeError(
                    f"Zurich failed to lock the 6221 external reference at {frequency:g} Hz within {float(timeout_s):g} s (it reads {reported:g} Hz); {sample.get('status_text', '')}"
                )
            if stop.wait(0.2):
                raise PPMSScanCancelled(
                    "Stopped as requested while waiting for the Zurich reference"
                )

    def _stop_transport_source(
        self, *, read_back: bool = False, sink: ScanEventSink | None = None
    ) -> None:
        self.state.idle_autorange_enabled = False
        controller = self.state.ppms_instrument_controllers["6221"]
        controller.safe_output_off()
        text = "Transport acquisition: 6221 output OFF"
        if read_back:
            try:
                state = self.query_numbers("6221", "OUTP?", 1)[0]
            except Exception as error:
                text = f"Transport acquisition: 6221 OFF sent; read-back failed: {short_status_error(error, 60)}"
            else:
                if state == 0:
                    text = "Transport acquisition: 6221 output OFF (read back)"
                else:
                    text = f"Transport acquisition: 6221 still ON (OUTP?={state:g}); switch it off"
                    self._log(
                        sink,
                        f"PPMS: the 6221 still reads ON (OUTP?={state:g}) after the scan's output off",
                    )
        if sink is not None and not self.state.closed:
            self.post_ui(lambda t=text: sink.on_transport_status(t))

    def _zero_6221_after_scan(self) -> str:
        controller = self.state.ppms_instrument_controllers["6221"]
        if not controller.connected:
            return "not connected"
        self.state.idle_autorange_enabled = False
        with controller.lock:
            controller.safe_output_off()
            state = self.query_numbers("6221", "OUTP?", 1)[0]
        if state != 0:
            raise RuntimeError(
                f"the 6221 output did not read back OFF (OUTP? {state:g})"
            )
        return "zeroed"

    def _zero_outputs_after_scan(
        self, sink: ScanEventSink | None = None
    ) -> dict[str, str]:
        results = zero_scan_outputs((("6221", self._zero_6221_after_scan),))
        try:
            self._rec_event("outputs_zeroed", **results)
            self._log(sink, f"PPMS scan end: 6221 {results['6221']}")
            if sink is not None and not self.state.closed:
                self.post_ui(lambda r=dict(results): sink.on_outputs_zeroed(r))
        except Exception:
            pass
        return results

    def _preserve_stopped_scan(self) -> bool:
        return (
            self.state.scan_preserve_on_stop
            and self.state.scan_stop_event.is_set()
            and not self.state.closed
        )

    def _zero_field_after_interrupted_scan(
        self, rate_oe_s: float, approach_code: int, sink: ScanEventSink | None = None
    ) -> bool:
        if self.state.scan_field_zero_accepted:
            return True
        zero_rate = (
            PPMS_FIELD_STOP_ZERO_RATE_OE_S
            if self.state.scan_stop_event.is_set()
            else rate_oe_s
        )
        if sink is not None and not self.state.closed:
            self.post_ui(
                lambda: sink.on_persistent_follow_up_ended("The scan clean-up")
            )
        try:
            self.state.ppms_environment_controller.set_field(
                0.0, zero_rate, approach_code, PPMS_FIELD_END_MODE_PERSISTENT
            )
        except BaseException as error:
            self._log(
                sink, f"PPMS: zeroing after the interrupted field scan failed: {error}"
            )
            self.state.field_ownership.mark_zero_failed()
            self.state.scan_field_note = PPMS_FIELD_NOT_ZEROED_TEXT
            return False
        self.state.field_ownership.mark_zeroing_requested()
        self.state.scan_field_zero_accepted = True
        self.state.scan_field_note = "field ramping to 0 Oe"
        return True

    def _field_error_after_zero(
        self, error, rate_oe_s: float, approach_code: int, sink: ScanEventSink | None
    ):
        if getattr(error, "ppms_field_zero_tried", False):
            return error
        if not self._zero_field_after_interrupted_scan(rate_oe_s, approach_code, sink):
            failure = PPMSFieldScanError(f"{error}; {PPMS_FIELD_NOT_ZEROED_TEXT}")
            failure.__cause__ = error
            error = failure
        error.ppms_field_zero_tried = True
        return error

    def _set_up_frequency(
        self,
        settings: dict[str, object],
        index: int,
        count: int,
        sink: ScanEventSink | None,
    ) -> None:
        stop = self.state.scan_stop_event
        frequency = float(settings["frequency_hz"])
        if stop.is_set() or self.state.closed:
            raise PPMSScanCancelled("Scan stopped; the next frequency was not set up")
        if sink is not None:
            self.post_ui(
                lambda: sink.on_status(
                    f"Frequency {index}/{count}: {frequency:g} Hz; 6221 off, setting up again…"
                )
            )
        source = self.state.ppms_instrument_controllers["6221"]
        with source.lock:
            previous_hz = self.query_numbers("6221", "SOUR:WAVE:FREQ?", 1)[0]
            source.safe_output_off()
            state = self.query_numbers("6221", "OUTP?", 1)[0]
        if state != 0:
            raise RuntimeError(
                f"6221 output still ON (OUTP?={state:g}) before setting up {frequency:g} Hz; scan stopped"
            )
        if sink is not None:
            self.post_ui(
                lambda: sink.on_transport_status(
                    f"Transport acquisition: 6221 OFF (read back); setting up {frequency:g} Hz"
                )
            )
        self.configure_transport_scan(settings, sink=sink)
        self.wait_zurich_reference(
            frequency,
            float(
                settings.get("reference_timeout_s", PPMS_TRANSPORT_REFERENCE_TIMEOUT_S)
            ),
            previous_hz,
            sink=sink,
        )

    def _frequency_scan_block(
        self,
        sequence,
        rate: float,
        stable: float,
        approach: int,
        settings: dict[str, object],
        sink: ScanEventSink | None,
    ) -> None:
        stop = self.state.scan_stop_event
        frequencies = tuple(float(value) for value in settings["frequencies"])
        currents = tuple(settings.get("currents", (settings["current_rms_ma"],)))
        sweep = settings.get("scan_mode") == "Frequency+Current"
        sweep_peak = max(currents) * math.sqrt(2.0) * 1e-3 if sweep else None
        for index, frequency in enumerate(frequencies, 1):
            for position, current in enumerate(currents):
                if stop.is_set() or self.state.closed:
                    return
                point_settings = dict(
                    settings,
                    current_rms_ma=current,
                    frequency_hz=frequency,
                    peak_a=math.sqrt(2.0) * current * 1e-3,
                    reference_timeout_s=NONLOCAL_IV6221_REFERENCE_WAIT_S,
                    frequency_readback_tol_hz=PPMS_FREQUENCY_READBACK_TOL_HZ,
                )
                if sweep:
                    point_settings["continuous_sweep_peak_a"] = sweep_peak
                if position == 0:
                    self._set_up_frequency(point_settings, index, len(frequencies), sink)
                    self.state.source_fresh = True
                    point_settings["frequency_settle_s"] = (
                        NONLOCAL_FSCAN_SETTLE_PERIODS / frequency
                    )
                else:
                    self.update_transport_current(point_settings)
                point_settings["keep_source_between_current_points"] = True
                self.field_scan_worker(
                    sequence, rate, stable, approach, point_settings, sink=sink
                )

    def field_scan_worker(
        self,
        sequence,
        rate_oe_s: float,
        stable_s: float,
        approach_code: int,
        transport_settings: dict[str, object],
        *,
        sink: ScanEventSink | None = None,
    ) -> None:
        failed = False
        preserve_range_output = False
        last_field = None
        command_field = transport_settings.get("scan_mode", "Field") in (
            "Field",
            "Field+Temperature",
        )
        check_field = (
            transport_settings.get("scan_mode", "Field") in PPMS_FIELD_COMMANDING_MODES
        )
        if self.state.last_readback is not None:
            try:
                last_field = float(self.state.last_readback["field_oe"])
            except (KeyError, TypeError, ValueError):
                last_field = None
        try:
            if not (
                transport_settings.get("keep_source_between_angles", False)
                or transport_settings.get("keep_source_between_current_points", False)
            ):
                self.configure_transport_scan(transport_settings, sink=sink)
                self.state.source_fresh = True
            for completed, (loop_index, point_index, points_per_loop, target) in enumerate(
                sequence, start=1
            ):
                if self.state.scan_stop_event.is_set():
                    break
                if command_field:
                    try:
                        self.state.field_ownership.record_target(float(target))
                        result = self.state.ppms_environment_controller.set_field(
                            target, rate_oe_s, approach_code, 1
                        )
                    except Exception as error:
                        raise PPMSFieldScanError(f"Field set failed: {error}") from error
                else:
                    result = self.read_live()
                distance = (
                    abs(target - last_field) if last_field is not None else abs(target)
                )
                timeout_s = distance / rate_oe_s + 180.0
                deadline = time.monotonic() + timeout_s
                if check_field and not command_field and not ppms_field_is_ready(
                    result, target, driven=command_field
                ):
                    raise PPMSFieldScanError(
                        f"Field is not stable at {target:+g} Oe; current {float(result['field_oe']):+.7g} Oe / {result['field_status']}"
                    )
                while check_field and not ppms_field_is_ready(
                    result, target, driven=command_field
                ):
                    if self.state.scan_stop_event.wait(PPMS_SCAN_POLL_S):
                        break
                    if time.monotonic() >= deadline:
                        raise PPMSFieldScanError(
                            f"PPMS timed out waiting for {target:+g} Oe to settle; current {float(result['field_oe']):+.7g} Oe / {result['field_status']}"
                        )
                    result = self.read_live()
                    if sink is not None:
                        snapshot = dict(result)
                        self.post_ui(
                            lambda d=snapshot: sink.on_environment_readback(d)
                        )
                if self.state.scan_stop_event.is_set():
                    break
                settle_s, slowest_tc_s = self._point_settle(
                    stable_s, tuple(transport_settings["active_lockins"]), sink
                )
                periods_s = float(transport_settings.get("frequency_settle_s", 0.0))
                if periods_s > settle_s:
                    settle_s = periods_s
                    periods_text = (
                        f"this frequency's first reading waits {ppms_settle_status_text(periods_s)} s: "
                        f"{NONLOCAL_FSCAN_SETTLE_PERIODS:g} periods of "
                        f"{float(transport_settings['frequency_hz']):g} Hz"
                    )
                    self._log(sink, f"PPMS scan: {periods_text}")
                    if sink is not None:
                        self.post_ui(
                            lambda t=periods_text: sink.on_status(
                                t[0].upper() + t[1:]
                            )
                        )
                if settle_s > 0 and self.state.scan_stop_event.wait(settle_s):
                    break
                result = self.read_live()
                if check_field and not ppms_field_is_ready(
                    result, target, driven=command_field
                ):
                    raise PPMSFieldScanError(
                        "Field drifted from the stable target before measurement; acquisition stopped"
                    )
                expected_t = self.state.scan_context.get("target_temperature_k", "")
                if expected_t != "" and abs(float(result["temperature_k"]) - expected_t) > 0.1:
                    raise RuntimeError(
                        "Temperature drifted more than 0.1 K from the target during the field scan; acquisition stopped"
                    )
                elapsed = time.monotonic() - self.state.scan_started_at
                row = {
                    **self.state.scan_context,
                    "elapsed_s": elapsed,
                    "loop": loop_index,
                    "point": point_index,
                    "points_per_loop": points_per_loop,
                    "harmonic_pass": transport_settings.get("harmonic_pass", 1),
                    "target_field_oe": target,
                    "measured_field_oe": float(result["field_oe"]),
                    "field_status": str(result["field_status"]),
                    "temperature_k": float(result["temperature_k"]),
                    "temperature_status": str(result["temperature_status"]),
                    "rate_oe_s": rate_oe_s,
                    "stable_s": stable_s,
                }
                acquisition_s = float(transport_settings["acquisition_s"])
                source_fresh = self.state.source_fresh
                self.state.source_fresh = False
                if completed == 1 and (command_field or source_fresh):
                    transport_sample, windows = self._acquire_first_point(
                        float(transport_settings["frequency_hz"]),
                        tuple(transport_settings["active_lockins"]),
                        acquisition_s,
                        sink,
                    )
                    row["warmup_s"] = acquisition_s * (windows - 1)
                    row["first_point_windows"] = windows
                else:
                    row["warmup_s"] = 0.0
                    row["first_point_windows"] = 1
                    transport_sample = self.average_transport_sample(
                        float(transport_settings["frequency_hz"]),
                        tuple(transport_settings["active_lockins"]),
                        acquisition_s,
                        sink=sink,
                    )
                result = self.read_live()
                if check_field and not ppms_field_is_ready(
                    result, target, driven=command_field
                ):
                    raise PPMSFieldScanError(
                        "Field drifted from the target at the end of acquisition; current point not saved"
                    )
                if expected_t != "" and abs(float(result["temperature_k"]) - expected_t) > 0.1:
                    raise RuntimeError(
                        "Temperature drifted from the target at the end of acquisition; current point not saved"
                    )
                if self.state.scan_stop_event.is_set() or self.state.closed:
                    raise PPMSScanCancelled(
                        "Acquisition stopped; current point not saved"
                    )
                elapsed = time.monotonic() - self.state.scan_started_at
                row.update(
                    elapsed_s=elapsed,
                    measured_field_oe=float(result["field_oe"]),
                    field_status=str(result["field_status"]),
                    temperature_k=float(result["temperature_k"]),
                    temperature_status=str(result["temperature_status"]),
                )
                row.update(
                    {
                        "6221_current_rms_ma": float(
                            transport_settings["current_rms_ma"]
                        ),
                        "6221_frequency_hz": float(
                            transport_settings["frequency_hz"]
                        ),
                        "6221_compliance_v": float(
                            transport_settings["compliance_v"]
                        ),
                        **transport_sample,
                    }
                )
                if (
                    getattr(self.state.ppms_environment_controller, "backend", "")
                    == PPMS_QDINSTRUMENT_BACKEND
                ):
                    try:
                        motor_data = PPMSMotorDebug(
                            self.state.ppms_environment_controller.active
                        ).read()
                    except Exception as error:
                        raise PPMSMotorScanError(
                            f"Angle readback failed: {error}; field kept, not zeroed"
                        ) from error
                    row["measured_angle_deg"] = motor_data["angle_deg"]
                    expected_a = row.get("target_angle_deg", "")
                    if expected_a != "" and (
                        motor_data["status"] not in ("AtTarget", "AtIndexSwitch")
                        or abs(motor_data["angle_deg"] - expected_a) > 0.06
                    ):
                        raise PPMSMotorScanError(
                            "Motor drifted from the target or did not stop during acquisition; acquisition stopped; field kept, not zeroed"
                        )
                    result["motor_display"] = (
                        f"{motor_data['angle_deg']:.4f}° / {motor_data['status']}"
                    )
                else:
                    row["measured_angle_deg"] = ""
                result["lockin_reference"] = {}
                for key in tuple(transport_settings["active_lockins"]):
                    address = ppms_sr830_address(
                        self.state.ppms_instrument_controllers[key].resource_name
                    )
                    harmonic_key = PPMS_SR830_HARMONIC_SETTING_KEYS[key]
                    row[f"sr830_{address}_harmonic"] = int(
                        transport_settings[harmonic_key]
                    )
                    result["lockin_reference"][key] = (
                        f"{transport_sample[f'sr830_{address}_frequency_hz']:.5g} Hz / "
                        + (
                            "LOCK reference locked"
                            if transport_sample[f"sr830_{address}_reference_valid"]
                            else "WARNING reference unlocked or frequency mismatch"
                        )
                    )
                verified_codes = self.state.sr830_time_constant_codes
                for key in tuple(transport_settings["active_lockins"]):
                    address = ppms_sr830_address(
                        self.state.ppms_instrument_controllers[key].resource_name
                    )
                    code = verified_codes.get(key)
                    row[f"sr830_{address}_time_constant_s"] = (
                        SR830_TIME_CONSTANTS_S[code] if code is not None else ""
                    )
                row["effective_settle_s"] = settle_s
                row["slowest_lockin_tc_s"] = slowest_tc_s
                if "outer_field_index" in transport_settings:
                    row["outer_field_index"] = transport_settings["outer_field_index"]
                if self.state.scan_rows:
                    row = dict.fromkeys(self.state.scan_rows[0], "") | row
                self._rec_append_row(row)
                self.state.scan_rows.append(row)
                # The point is in both CSVs; the log no longer repeats it
                # (user, 2026-12-12).
                self._rec_check()
                last_field = float(result["field_oe"])
                mean_point_s = elapsed / max(1, len(self.state.scan_rows))
                remaining_s = mean_point_s * max(
                    0, self.state.scan_total - len(self.state.scan_rows)
                )
                if sink is not None:
                    progress = len(self.state.scan_rows)
                    data_snap = dict(result)
                    sample_snap = dict(transport_sample)
                    self.post_ui(
                        lambda d=data_snap, p=progress, r=remaining_s, s=sample_snap: sink.on_point_recorded(
                            d, p, r, s
                        )
                    )
            if (
                check_field
                and self.state.scan_stop_event.is_set()
                and not self._preserve_stopped_scan()
            ):
                self._zero_field_after_interrupted_scan(rate_oe_s, approach_code, sink)
        except PPMSLockinRangeError:
            preserve_range_output = True
            raise
        except PPMSScanCancelled:
            raise
        except PPMSMotorScanError:
            failed = True
            raise
        except PPMSFieldScanError as error:
            failed = True
            raise self._field_error_after_zero(error, rate_oe_s, approach_code, sink)
        except BaseException:
            failed = True
            self._log(sink, "Non-field scan error: field setpoint kept, not zeroed")
            raise
        finally:
            try:
                if not preserve_range_output and (
                    failed
                    or self.state.closed
                    or (
                        self.state.scan_stop_event.is_set()
                        and not self._preserve_stopped_scan()
                    )
                ):
                    self._stop_transport_source(read_back=True, sink=sink)
            except BaseException as error:
                self._log(
                    sink,
                    f"PPMS: failed to turn the 6221 off at the end of the transport scan: {error}",
                )
                raise

    def nested_scan_worker(
        self,
        sequence,
        rate: float,
        stable: float,
        approach: int,
        settings: dict[str, object],
        *,
        sink: ScanEventSink | None = None,
    ) -> None:
        stop = self.state.scan_stop_event
        remote = self.state.ppms_environment_controller
        nested = settings.get("nested", {})

        def wait_until(
            predicate,
            timeout: float,
            label: str,
            cancelled: str = "Scan stopped; cancelling the motor wait does not mean the motor physically stopped",
        ):
            deadline = time.monotonic() + timeout
            good_since = None
            while not stop.is_set() and not self.state.closed:
                data = self.read_live()
                if sink is not None:
                    snap = dict(data)
                    self.post_ui(lambda d=snap: sink.on_environment_readback(d))
                if predicate(data):
                    good_since = good_since or time.monotonic()
                    if time.monotonic() - good_since >= max(1.0, stable):
                        return data
                else:
                    good_since = None
                if time.monotonic() >= deadline:
                    error_type = (
                        PPMSFieldScanError if label == "measured field" else TimeoutError
                    )
                    raise error_type(f"{label} settle timeout, last reading {data}")
                stop.wait(0.5)
            raise PPMSScanCancelled(cancelled)

        def prepare_temperature(temperature):
            if temperature is None:
                return
            if stop.is_set() or self.state.closed:
                raise PPMSScanCancelled("Scan stopped")
            accepted = {"near", "stable", "stableat target", "stableattarget"}
            current = float(self.read_live()["temperature_k"])
            previous = getattr(self, "_temperature_held_at", None)
            changed = (
                abs(current - temperature) > PPMS_TEMPERATURE_UNCHANGED_K
                if previous is None
                else temperature != previous
            )
            self._temperature_held_at = temperature
            typed_rate = float(settings["temperature_rate"])
            segments = ppms_scan_temperature_segments(current, temperature, typed_rate)
            for target, seg_rate in segments:
                restore_high_rate = (
                    seg_rate < typed_rate
                    and current <= PPMS_TEMPERATURE_LOW_BOUNDARY_K
                    and target > PPMS_TEMPERATURE_LOW_BOUNDARY_K
                )
                if stop.is_set() or self.state.closed:
                    raise PPMSScanCancelled("Scan stopped")
                self._log(
                    sink, f"Scan temperature segment: {target:g} K at {seg_rate:g} K/min"
                )
                try:
                    try:
                        remote.set_temperature(
                            target, seg_rate, settings["temperature_approach"]
                        )
                    except ValueError as error:
                        if (
                            seg_rate <= PPMS_TEMPERATURE_LOW_MAX_RATE_K_MIN
                            or f"must not exceed {PPMS_TEMPERATURE_LOW_MAX_RATE_K_MIN:g} K/min"
                            not in str(error)
                        ):
                            raise
                        if stop.is_set() or self.state.closed:
                            raise PPMSScanCancelled("Scan stopped")
                        seg_rate = PPMS_TEMPERATURE_LOW_MAX_RATE_K_MIN
                        restore_high_rate = target > PPMS_TEMPERATURE_LOW_BOUNDARY_K
                        self._log(
                            sink,
                            f"{PPMS_TEMPERATURE_LOW_BOUNDARY_K:g} K boundary rate limit: switched to {PPMS_TEMPERATURE_LOW_MAX_RATE_K_MIN:g} K/min automatically, continuing to {target:g} K",
                        )
                        remote.set_temperature(
                            target, seg_rate, settings["temperature_approach"]
                        )
                except RuntimeError as error:
                    if "SetTemperature" not in str(error) or "return code 1" not in str(
                        error
                    ):
                        raise
                    self._log(
                        sink,
                        f"Temperature command returned 1; waiting for the actual stable confirmation: {error}",
                    )

                def temperature_ready(data):
                    nonlocal restore_high_rate
                    measured = float(data["temperature_k"])
                    if restore_high_rate and measured > PPMS_TEMPERATURE_LOW_BOUNDARY_K:
                        if stop.is_set() or self.state.closed:
                            raise PPMSScanCancelled("Scan stopped")
                        try:
                            remote.set_temperature(
                                target, typed_rate, settings["temperature_approach"]
                            )
                        except ValueError as error:
                            if "must not exceed 1 K/min" not in str(error):
                                raise
                            return False
                        except RuntimeError as error:
                            if (
                                "SetTemperature" not in str(error)
                                or "return code 1" not in str(error)
                            ):
                                raise
                            self._log(
                                sink,
                                f"Rate-restore command reply uncertain; keeping the target and continuing readback: {error}",
                            )
                        restore_high_rate = False
                        self._log(
                            sink,
                            f"Temperature is above 9 K; target {target:g} K automatically restored to the typed {typed_rate:g} K/min (rate command sent)",
                        )
                        return False
                    return (
                        abs(measured - target) <= 0.1
                        and str(data["temperature_status"]).strip().lower() in accepted
                    )

                wait_until(temperature_ready, 14400, "temperature")

            delay = float(settings.get("temperature_delay_s", 0.0) or 0.0)
            if delay > 0 and not changed:
                self._log(
                    sink,
                    f"Temperature {temperature:g} K unchanged; no wait before the scan at it",
                )
            elif delay > 0:
                self._log(
                    sink,
                    f"Temperature {temperature:g} K reached; waiting {delay:g} s before the scan at it",
                )
                if sink is not None:
                    self.post_ui(
                        lambda: sink.on_status(
                            f"{temperature:g} K reached; waiting {delay:g} s"
                        )
                    )
                if stop.wait(delay) or self.state.closed:
                    raise PPMSScanCancelled(
                        "Scan stopped during the wait after the temperature"
                    )

        temperature_outer = settings.get("scan_mode") == "Angle+Temperature"
        continuous_current = settings.get("scan_mode") in (
            "Current",
            "Current+Temperature",
        )
        current_source_started = False
        sweep_peak = (
            max(settings.get("currents", (settings["current_rms_ma"],)))
            * math.sqrt(2.0)
            * 0.001
            if continuous_current
            else None
        )
        field_outer = settings.get("scan_mode") == "Angle+Field"
        last_field = [None]
        if field_outer:
            try:
                last_field[0] = float((self.state.last_readback or {})["field_oe"])
            except (KeyError, TypeError, ValueError):
                pass

        def set_outer_field(index: int, count: int, field: float) -> None:
            if stop.is_set() or self.state.closed:
                raise PPMSScanCancelled("Scan stopped; the next field was not set")
            self._rec_event(
                "field_step",
                index=index,
                count=count,
                target_field_oe=field,
                rate_oe_s=rate,
                approach_code=approach,
                mode=ppms_field_mode_label(PPMS_FIELD_END_MODE_PERSISTENT),
            )
            self._rec_check()
            if sink is not None:
                self.post_ui(
                    lambda: sink.on_status(
                        f"Field {index}/{count}: {field:g} Oe at {rate:g} Oe/s; waiting for it to settle…"
                    )
                )
                self.post_ui(
                    lambda: sink.on_persistent_follow_up_ended("The field scan")
                )
            try:
                self.state.field_ownership.record_target(float(field))
                remote.set_field(field, rate, approach, PPMS_FIELD_END_MODE_PERSISTENT)
            except Exception as error:
                raise PPMSFieldScanError(f"Field set failed: {error}") from error
            distance = (
                abs(field - last_field[0]) if last_field[0] is not None else abs(field)
            )
            data = wait_until(
                lambda d: ppms_field_is_ready(d, field, persistent=True),
                max(3600.0, distance / rate + 180.0),
                "measured field",
                cancelled="Scan stopped while the field settled",
            )
            last_field[0] = float(data["field_oe"])
            self.state.source_fresh = True

        def scan_blocks():
            angles = tuple(enumerate(nested.get("angle", (None,)), 1))
            temperatures = tuple(enumerate(nested.get("temperature", (None,)), 1))
            if temperature_outer:
                for ti, temperature in temperatures:
                    prepare_temperature(temperature)
                    for ai, angle in angles:
                        yield ai, angle, ((ti, temperature),), None
            elif field_outer:
                fields = tuple(enumerate(settings.get("outer_fields", ()), 1))
                for fi, field in fields:
                    set_outer_field(fi, len(fields), field)
                    for ai, angle in angles:
                        yield ai, angle, temperatures, (fi, field)
            else:
                for ai, angle in angles:
                    yield ai, angle, temperatures, None

        failed = False
        preserve_range_output = False
        try:
            if settings.get("scan_mode") in (
                "Angle",
                "Angle+Temperature",
                "Angle+Field",
            ):
                self.configure_transport_scan(settings, sink=sink)
                self.state.source_fresh = True
                settings = dict(settings, keep_source_between_angles=True)
            for ai, angle, temperatures, outer_field in scan_blocks():
                if stop.is_set() or self.state.closed:
                    break
                self._rec_check()
                if angle is not None:
                    try:
                        motor = PPMSMotorDebug(remote.active)
                        if sink is not None:
                            motor.on_read = lambda d: self.post_ui(
                                lambda data=dict(d): sink.on_motor_readback(data)
                            )
                        initial_motor = motor.read()
                        if initial_motor["status"] not in (
                            "AtTarget",
                            "AtIndexSwitch",
                        ):
                            raise RuntimeError(
                                f"Motor status unsafe before rotation: {initial_motor}"
                            )
                        current = initial_motor["angle_deg"]
                        for target in ppms_scan_axis(current, angle, 0.9)[1:]:
                            verified = motor.move_and_verify(
                                target,
                                settings["slowdown"],
                                cancelled=lambda: stop.is_set() or self.state.closed,
                                index_target=angle,
                            )
                            if (
                                verified is not None
                                and abs(verified["angle_deg"] - angle) <= 0.06
                            ):
                                break
                    except PPMSScanCancelled:
                        raise
                    except Exception as error:
                        raise PPMSMotorScanError(
                            f"{error}; field kept, not zeroed"
                        ) from error
                if settings.get("scan_mode") in ("Field", "Field+Temperature"):
                    if stop.is_set() or self.state.closed:
                        break
                    field_target = sequence[0][3]
                    if sink is not None:
                        self.post_ui(
                            lambda: sink.on_persistent_follow_up_ended("The field scan")
                        )
                    try:
                        self.state.field_ownership.record_target(float(field_target))
                        remote.set_field(field_target, rate, approach, 1)
                    except Exception as error:
                        raise PPMSFieldScanError(f"Field set failed: {error}") from error
                    wait_until(
                        lambda d: ppms_field_is_ready(d, field_target, driven=True),
                        3600,
                        "measured field",
                    )
                for ti, temperature in temperatures:
                    if stop.is_set() or self.state.closed:
                        break
                    currents = tuple(
                        settings.get("currents", (settings["current_rms_ma"],))
                    )
                    stepped_to_first = False
                    if continuous_current and current_source_started:
                        self.update_transport_current(
                            dict(
                                settings,
                                current_rms_ma=currents[0],
                                peak_a=math.sqrt(2.0) * currents[0] * 0.001,
                                continuous_sweep_peak_a=sweep_peak,
                            )
                        )
                        self.state.source_fresh = True
                        stepped_to_first = True
                    if not temperature_outer:
                        prepare_temperature(temperature)
                    self.state.scan_context = {
                        "angle_index": ai,
                        "temperature_index": ti,
                        "target_angle_deg": angle if angle is not None else "",
                        "target_temperature_k": (
                            temperature if temperature is not None else ""
                        ),
                    }
                    if settings.get("scan_mode") in PPMS_FREQUENCY_SCAN_MODES:
                        self._frequency_scan_block(
                            sequence, rate, stable, approach, settings, sink
                        )
                        continue
                    for position, current in enumerate(currents):
                        if stop.is_set() or self.state.closed:
                            break
                        point_settings = dict(
                            settings,
                            current_rms_ma=current,
                            peak_a=math.sqrt(2.0) * current * 0.001,
                        )
                        if continuous_current:
                            point_settings["continuous_sweep_peak_a"] = sweep_peak
                            if not current_source_started:
                                self.configure_transport_scan(point_settings, sink=sink)
                                self.state.source_fresh = True
                                current_source_started = True
                            elif not (position == 0 and stepped_to_first):
                                self.update_transport_current(point_settings)
                            point_settings["keep_source_between_current_points"] = True
                        block_sequence = sequence
                        if outer_field is not None:
                            block_sequence = ((1, 1, 1, outer_field[1]),)
                            point_settings["outer_field_index"] = outer_field[0]
                        self.field_scan_worker(
                            block_sequence,
                            rate,
                            stable,
                            approach,
                            point_settings,
                            sink=sink,
                        )
        except PPMSLockinRangeError:
            preserve_range_output = True
            raise
        except PPMSScanCancelled:
            raise
        except PPMSMotorScanError:
            failed = True
            raise
        except PPMSFieldScanError as error:
            failed = True
            raise self._field_error_after_zero(error, rate, approach, sink)
        except BaseException:
            failed = True
            self._log(sink, "Non-field scan error: field setpoint kept, not zeroed")
            raise
        finally:
            self.state.scan_context = {}
            if not preserve_range_output and (
                failed
                or self.state.closed
                or (stop.is_set() and not self._preserve_stopped_scan())
            ):
                if (
                    (stop.is_set() or self.state.closed)
                    and not failed
                    and settings.get("scan_mode") in PPMS_FIELD_COMMANDING_MODES
                ):
                    self._zero_field_after_interrupted_scan(rate, approach, sink)
                self._stop_transport_source(read_back=True, sink=sink)

    def run(self, request: ScanRequest, sink: ScanEventSink | None = None) -> None:
        """Execute a full scan under ScanCloseHandoff, with Tk-independent finalization."""
        self._active_request = request
        self._temperature_held_at = None
        self._zurich_configured = False
        self.state.field_ownership.reset_for_run("scan")
        self.state.zero_persist_completed = False
        self.state.scan_outputs = None
        self.state.close_handoff.begin()
        self.state.scan_field_zero_accepted = False
        error: BaseException | None = None
        try:
            try:
                settings = dict(request.transport_settings)
                passes = settings.get("harmonic_passes", ())
                recorder = self.state.run_recorder
                if recorder is not None and hasattr(recorder, "set_clean_layout"):
                    recorder.set_clean_layout(request.mode, len(passes))
                self._rec_event(
                    "scan_started",
                    mode=request.mode,
                    points=request.total_points,
                    harmonic_passes=len(passes),
                )
                self._rec_check()
                for index, pass_settings in enumerate(passes, 1):
                    if self.state.scan_stop_event.is_set() or self.state.closed:
                        break
                    self._rec_event(
                        "harmonic_pass",
                        harmonic_pass=pass_settings.get("harmonic_pass", index),
                        harmonics={
                            PPMS_SR830_LABELS.get(key, key): pass_settings.get(
                                PPMS_SR830_HARMONIC_SETTING_KEYS.get(key, "")
                            )
                            for key in pass_settings.get("active_lockins", ())
                        },
                    )
                    self._rec_check()
                    self.nested_scan_worker(
                        request.sequence,
                        request.rate_oe_s,
                        request.stable_s,
                        request.approach_code,
                        pass_settings,
                        sink=sink,
                    )
            finally:
                self.state.scan_outputs = self._zero_outputs_after_scan(sink=sink)

            if (
                not self.state.scan_stop_event.is_set()
                and not self.state.closed
                and self.state.zero_persist_pending
            ):
                outputs_ok = bool(self.state.scan_outputs) and all(
                    str(v) in ("zeroed", "not connected")
                    for v in self.state.scan_outputs.values()
                )
                if not outputs_ok:
                    raise RuntimeError(
                        "Scan data saved, but outputs were not confirmed off; "
                        "Zero field + 300 K not started (check 6221/2400)"
                    )
                if sink is not None:
                    self.post_ui(
                        lambda: sink.on_persistent_follow_up_ended("Zero + 300 K")
                    )
                remote = self.state.ppms_environment_controller

                def publish_status(text: str) -> None:
                    if sink is not None:
                        self.post_ui(lambda msg=text: sink.on_status(msg))

                def publish_readback(data: dict[str, object]) -> None:
                    if sink is not None:
                        snap = dict(data)
                        self.post_ui(lambda d=snap: sink.on_environment_readback(d))

                run_zero_field_and_300k_workflow(
                    remote,
                    stop_event=self.state.scan_stop_event,
                    is_closed=lambda: self.state.closed,
                    ownership=self.state.field_ownership,
                    on_status=publish_status,
                    on_readback=publish_readback,
                    logger=lambda msg: self._log(sink, msg),
                )
                self.state.zero_persist_completed = True
        except BaseException as caught:
            error = caught
        finally:
            stopped = self.state.scan_stop_event.is_set()
            self.state.zero_persist_pending = False
            if sink is not None and not self.state.closed:
                self.post_ui(sink.on_zero_persist_button_reset)

            if self.state.closed:
                if (
                    request.mode in PPMS_FIELD_COMMANDING_MODES
                    and not self.state.scan_field_zero_accepted
                    and getattr(self.state.ppms_environment_controller, "connected", False)
                ):
                    try:
                        self._zero_field_after_interrupted_scan(
                            request.rate_oe_s, request.approach_code, sink
                        )
                    except Exception as zero_error:
                        self._log(
                            sink,
                            f"PPMS: zeroing the field before close failed: {zero_error}",
                        )

            ownership = self.state.field_ownership
            already_finalized = (
                ownership.last_release_result is not None
                and ownership.last_release_result.confirmed
            ) or ownership.release_state == "zero_failed"
            if (
                not self.state.zero_persist_completed
                and not already_finalized
                and self.state.scan_field_note != PPMS_FIELD_NOT_ZEROED_TEXT
                and getattr(self.state.ppms_environment_controller, "connected", False)
            ):
                if self.state.scan_field_zero_accepted:
                    release_target = 0.0
                elif request.mode in PPMS_FIELD_COMMANDING_MODES:
                    release_target = ownership.last_target_oe
                else:
                    release_target = None

                def publish_release_readback(data: dict[str, object]) -> None:
                    if sink is not None and not self.state.closed:
                        snap = dict(data)
                        self.post_ui(lambda d=snap: sink.on_environment_readback(d))

                release_result = finalize_ppms_field_persistent(
                    self.state.ppms_environment_controller,
                    intended_target_oe=release_target,
                    rate_oe_s=PPMS_FIELD_PERSIST_RELEASE_RATE_OE_S,
                    approach_code=request.approach_code,
                    timeout_s=(
                        PPMS_PERSIST_CLOSE_TIMEOUT_S
                        if self.state.closed
                        else PPMS_PERSIST_RELEASE_TIMEOUT_S
                    ),
                    on_readback=publish_release_readback,
                    logger=lambda msg: self._log(sink, msg),
                    already_commanded=self.state.scan_field_zero_accepted,
                    wait_for_stable=not self.state.scan_field_zero_accepted,
                )
                ownership.record_release(release_result)
                if release_result.outcome == "confirmed_persistent":
                    if self.state.scan_field_zero_accepted:
                        self.state.scan_field_note = (
                            "field zeroed and confirmed Persistent"
                        )
                    else:
                        self.state.scan_field_note = release_result.message
                elif release_result.outcome not in (
                    "already_persistent",
                    "skipped_disconnected",
                ):
                    self._log(sink, release_result.message)
                    if (
                        self.state.scan_field_note
                        and self.state.scan_field_note != "field ramping to 0 Oe"
                    ):
                        self.state.scan_field_note = (
                            f"{self.state.scan_field_note}; {release_result.message}"
                        )
                    else:
                        self.state.scan_field_note = release_result.message
                    if error is None and not stopped and not self.state.closed:
                        error = RuntimeError(
                            f"Scan data saved, but Persistent release failed: {release_result.message}"
                        )
            if ownership.owner == "scan":
                ownership.release_owner()

            results = self.state.scan_outputs
            field_note = str(self.state.scan_field_note or "")
            stop_reason = str(self.state.scan_stop_button or "")
            if isinstance(error, PPMSScanCancelled):
                self._log(sink, f"PPMS {request.mode} scan cancelled normally: {error}")
                stop_reason = f"{stop_reason}: {error}" if stop_reason else str(error)
                error = None
                stopped = True
            outputs_confirmed = bool(results) and all(
                str(state) in ("zeroed", "not connected")
                for state in results.values()
            )
            field_mode = request.mode in PPMS_FIELD_COMMANDING_MODES
            if error is not None:
                outcome = "error"
                zero_tail = (
                    ""
                    if outputs_confirmed
                    else "; 6221 zero FAILED"
                    if results
                    else "; 6221 not confirmed zeroed"
                )
                text = short_status_error(error, 100 - len(zero_tail))
                status = f"Failed: {text.rstrip(';') if zero_tail else text}{zero_tail}"
                if field_note == PPMS_FIELD_NOT_ZEROED_TEXT:
                    status += f"; {PPMS_FIELD_NOT_ZEROED_TEXT}"
                elif field_note and field_note not in str(error):
                    status += f"; {field_note}"
            else:
                extras = []
                if self.state.closed:
                    outcome, prefix = "stopped", "Stopped; "
                    if not self.state.scan_stop_button:
                        stop_reason = "the program closing"
                    else:
                        stop_reason = stop_reason or "the program closing"
                    if (field_mode or field_note) and field_note:
                        extras.append(field_note)
                elif stopped:
                    outcome, prefix = "stopped", "Stopped; "
                    if field_mode or field_note:
                        extras.append(field_note or "field kept at its setpoint")
                else:
                    outcome, prefix = "completed", "Completed; "
                    if self.state.zero_persist_completed:
                        extras.append("field zeroed + Persistent, 300 K stable")
                    elif field_note:
                        extras.append(field_note)
                status = (
                    prefix
                    + scan_end_outputs_text(results, ("6221",), check=not extras)
                    + "".join(f"; {extra}" for extra in extras)
                )

            rows_count = len(self.state.scan_rows)
            if sink is not None and self.state.run_recorder is not None:
                try:
                    sink.capture_plot_snapshots(self.state.run_recorder, rows_count)
                except Exception:
                    pass

            # Deterministic Tk-independent recorder.close() on the worker thread
            problems = self.close_run(
                outcome,
                sink=sink,
                points_saved=rows_count,
                status=status,
                outputs=results,
                error=str(error) if error is not None else "",
                **({"stop_reason": stop_reason} if outcome == "stopped" else {}),
            )

            self.state.scan_running = False
            self._active_request = None
            if sink is not None:
                self.post_ui(
                    lambda: sink.on_scan_finished(
                        mode=request.mode,
                        outcome=outcome,
                        status=status,
                        results=results,
                        outputs_confirmed=outputs_confirmed,
                        field_note=field_note,
                        error=error,
                        problems=problems,
                    )
                )
            self.state.close_handoff.end()


__all__ = [
    "NONLOCAL_FSCAN_SETTLE_PERIODS",
    "NONLOCAL_FSCAN_START_HZ",
    "NONLOCAL_FSCAN_STOP_HZ",
    "NONLOCAL_IV6221_REFERENCE_WAIT_S",
    "PPMS_ACQUISITION_S",
    "PPMS_FIELD_RATE_DEFAULT_OE_S",
    "PPMS_FIRST_POINT_FLOOR_FRACTION",
    "PPMS_FIRST_POINT_MAX_WINDOWS",
    "PPMS_FIRST_POINT_TOLERANCE_FRACTION",
    "PPMS_PERSISTENT_CONFIRM_S",
    "PPMS_PERSISTENT_MARGIN_S",
    "PPMS_ROTATOR_MOVE_ALLOWANCE_S",
    "PPMS_SCAN_POLL_S",
    "PPMS_SET_UP_ALLOWANCE_S",
    "PPMS_SR830_CHANGE_SETTLE_MIN_S",
    "PPMS_SR830_CHANGE_SETTLE_TAUS",
    "PPMS_SR830_DEFAULT_TIME_CONSTANT",
    "PPMS_SR830_DOWNRANGE_FRACTION",
    "PPMS_SR830_DOWNRANGE_MAX_STEPS",
    "PPMS_SR830_DOWNRANGE_READINGS",
    "PPMS_SR830_FAILED_DOWNRANGES_TO_STOP",
    "PPMS_SR830_FLOOR_POINTS",
    "PPMS_SR830_RANGE_LIMIT_S",
    "PPMS_SR830_RANGE_LIMIT_STEPS",
    "PPMS_SR830_REFERENCE_SLOPE",
    "PPMS_TEMPERATURE_ACQUISITION_S",
    "PPMS_TEMPERATURE_DELAY_S",
    "PPMS_TEMPERATURE_UNCHANGED_K",
    "PPMS_TRANSPORT_COMPLIANCE_V",
    "PPMS_TRANSPORT_CURRENT_RMS_MA",
    "PPMS_TRANSPORT_FREQUENCY_HZ",
    "PPMS_TRANSPORT_HARMONIC",
    "PPMS_TRANSPORT_REFERENCE_TIMEOUT_S",
    "PPMS_ZURICH_LOCK_READS",
    "PPMS_ZURICH_TIME_CONSTANT_S",
    "PPMSScanRunner",
    "ScanEventSink",
    "SR830RangeState",
    "ScanRequest",
    "format_scan_duration",
    "format_sr830_full_scale",
    "format_voltage_range",
    "ppms_field_is_ready",
    "ppms_sr830_address",
    "sr830_change_settle_s",
    "sr830_downrange_target",
]

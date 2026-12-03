"""Single authoritative resource and lifecycle owner for the PPMS application."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor, wait as wait_futures
from typing import Callable

from transport.core.scan_lifecycle import ScanCloseHandoff
from transport.ppms.controllers.environment import PPMSRemoteReadbackController
from transport.ppms.controllers.visa import SafeVisaIdentityController
from transport.ppms.controllers.zurich import ZurichMFLIController
from transport.ppms.engine.field_lifecycle import (
    PPMS_PERSIST_CLOSE_TIMEOUT_S,
    PPMSFieldOwnershipState,
    finalize_ppms_field_persistent,
)
from transport.ppms.engine.planning import (
    PPMS_FIELD_COMMANDING_MODES,
    PPMS_SR830_KEYS,
    PPMS_SR830_LABELS,
)
from transport.ppms.protocol import (
    PPMS_FIELD_APPROACH_DEFAULT,
    PPMS_FIELD_END_MODE_PERSISTENT,
    PPMS_FIELD_SHUTDOWN_FALLBACK_RATE_OE_S,
    validate_ppms_field_command,
)

PPMS_DEFAULT_RESOURCES = {
    "6221": "GPIB0::30::INSTR",
    "830_a": "GPIB0::8::INSTR",
    "830_b": "GPIB0::9::INSTR",
    "830_c": "GPIB0::10::INSTR",
    "2400": "GPIB0::24::INSTR",
}


# How long safe_close waits between pending-shutdown warnings.
PPMS_CLOSE_DRAIN_TIMEOUT_S = 30.0
PPMS_CLOSE_GIVE_UP_S = 120.0


class PPMSAppState:
    """Focused resource and lifecycle registry (not a god object).

    Owns the single authoritative executors, stop events, ScanCloseHandoff,
    instrument controllers, environment controller, Zurich controller, and
    thread-safe live shared state.
    """

    def __init__(self, logger: Callable[[str], None] | None = None) -> None:
        if logger is None:
            logger = lambda _msg: None
        self.logger = logger
        self._lifecycle_lock = threading.RLock()
        self._close_done = threading.Event()
        self._window_may_close = threading.Event()
        self._ppms_futures: set = set()
        self._zurich_futures: set = set()
        self._protected_futures: set = set()
        self._scan_future = None
        self.ppms_executor = ThreadPoolExecutor(
            max_workers=5, thread_name_prefix="ppms"
        )
        self._raw_ppms_submit = self._wrap_executor(
            self.ppms_executor, self._ppms_futures
        )
        self.zurich_executor = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="ppms-zurich"
        )
        self._raw_zurich_submit = self._wrap_executor(
            self.zurich_executor, self._zurich_futures
        )
        self.scan_stop_event = threading.Event()
        self.macro_stop_event = threading.Event()
        self.close_handoff = ScanCloseHandoff()

        self.closed = False

        self.ppms_instrument_controllers: dict[str, SafeVisaIdentityController] = {
            "6221": SafeVisaIdentityController(
                logger,
                "Keithley 6221",
                "6221",
                safe_off_commands=("SOUR:WAVE:ABOR", "CURR 0", "OUTP OFF"),
                owner_scope="PPMS",
            ),
            "830_a": SafeVisaIdentityController(
                logger, "Stanford SR830", "SR830", owner_scope="PPMS"
            ),
            "830_b": SafeVisaIdentityController(
                logger, "Stanford SR830", "SR830", owner_scope="PPMS"
            ),
            "830_c": SafeVisaIdentityController(
                logger, "Stanford SR830", "SR830", owner_scope="PPMS"
            ),
            "2400": SafeVisaIdentityController(
                logger,
                "Keithley 2400",
                "2400",
                safe_off_commands=("OUTP OFF",),
                owner_scope="PPMS",
            ),
        }
        for key in PPMS_SR830_KEYS:
            self.ppms_instrument_controllers[key].label = PPMS_SR830_LABELS[key]

        self.ppms_environment_controller = PPMSRemoteReadbackController(logger)
        self.zurich_controller = ZurichMFLIController(logger)

        # Live shared state
        self.last_readback: dict[str, object] | None = None
        self.environment_busy = False
        self.scan_running = False
        self.field_ownership = PPMSFieldOwnershipState()
        self.forced_disconnect_authorized = False
        self.active_scan_mode = ""
        self.zurich_busy = False
        self.zurich_reading = False
        self.zurich_has_md = True
        self.zurich_expected_frequency = 317.3

        self.zero_persist_pending = False
        self.zero_persist_completed = False
        self.scan_preserve_on_stop = False
        self.scan_field_zero_accepted = False
        self.scan_outputs: dict[str, str] | None = None
        self.scan_field_note = ""
        self.scan_stop_button = ""
        self.scan_context: dict[str, object] = {}
        self.scan_rows: list[dict[str, object]] = []
        self.scan_total = 0
        self.scan_started_at = 0.0
        self.scan_settle_logged: float | None = None
        self.source_fresh = False

        self.run_recorder = None
        self.run_folder = None

        self.idle_autorange_enabled = False
        self.k6221_zero_output = False
        self.zurich_autorange_pending = False
        self.last_current_trip = False
        self.sr830_range_states: dict[str, object] = {}  # key -> runner SR830RangeState
        self.sr830_time_constant_codes: dict[str, int] = {}
        self.idle_range_ready_at: dict[str, float] = {}
        self.sr830_connecting: set[str] = set()
        self.persistent_watch: dict[str, object] | None = None
        self.sample_trace = None

    def _wrap_executor(self, executor, tracked: set):
        original = executor.submit

        def submit(fn, /, *args, **kwargs):
            with self._lifecycle_lock:
                if self.closed:
                    raise RuntimeError("PPMS application is closing")
                future = original(fn, *args, **kwargs)
                tracked.add(future)
            future.add_done_callback(lambda f: self._forget_future(tracked, f))
            return future

        executor.submit = submit
        return submit

    def _forget_future(self, tracked: set, future) -> None:
        with self._lifecycle_lock:
            tracked.discard(future)
            self._protected_futures.discard(future)
            if self._scan_future is future:
                self._scan_future = None

    def submit_output_off(self, fn, /, *args, **kwargs):
        """Submit a 6221/2400 output-off task that safe_close must not cancel."""
        with self._lifecycle_lock:
            if self.closed:
                raise RuntimeError("PPMS application is closing")
            future = self.ppms_executor.submit(fn, *args, **kwargs)
            if hasattr(future, "add_done_callback"):
                if not hasattr(future, "done") or not future.done():
                    self._protected_futures.add(future)
                future.add_done_callback(
                    lambda f: self._forget_future(self._ppms_futures, f)
                )
            return future

    def submit_scan(self, fn, /, *args, **kwargs):
        """Atomically mark scan handoff active and submit the scan to ppms_executor."""
        with self._lifecycle_lock:
            if self.closed:
                raise RuntimeError("PPMS application is closing")
            self.close_handoff.begin()
            try:
                future = self.ppms_executor.submit(fn, *args, **kwargs)
            except BaseException:
                self.close_handoff.end()
                raise
            if hasattr(future, "add_done_callback"):
                if not hasattr(future, "done") or not future.done():
                    self._scan_future = future
                future.add_done_callback(
                    lambda f: self._forget_future(self._ppms_futures, f)
                )
            return future

    def record_note(self, message: str) -> None:
        recorder = self.run_recorder
        if recorder is not None:
            try:
                recorder.event("note", text=str(message))
            except Exception:
                pass

    def zurich_needs_md_text(self, harmonic: str) -> str | None:
        """Why this Zurich cannot measure `harmonic`, or None when it can."""
        controller = self.zurich_controller
        if "+" not in str(harmonic) or self.zurich_has_md or not controller.mfli_connected:
            return None
        device = str(controller.mfli_device or "This Zurich").upper()
        return f"{device} has no MF-MD option: it reads one harmonic at a time. Choose Zurich harmonic 1, 2 or 3 (1+2 and 1+2+3 need MF-MD, as on DEV4414)"

    def close_persistent_failure_message(self) -> str | None:
        """Return an explicit warning when close-time Persistent release failed."""
        result = self.field_ownership.last_release_result
        if (
            result is not None
            and not result.confirmed
            and result.outcome != "skipped_disconnected"
        ):
            return result.message
        if self.field_ownership.release_state == "zero_failed":
            return "PPMS zeroing/Persistent before close failed; check MultiVu"
        return None

    def authorize_forced_disconnect(self) -> None:
        """Authorize the active shutdown worker to disconnect PPMS without Persistent."""
        self.forced_disconnect_authorized = True

    def force_disconnect_ppms_on_close(
        self, *, log_warning: Callable[[str], None] | None = None
    ) -> None:
        """Disconnect the PPMS environment controller after explicit user override."""
        try:
            self.ppms_environment_controller.disconnect()
        except BaseException as error:
            for sink in (log_warning, self.logger):
                if sink is not None:
                    try:
                        sink(f"PPMS safe-close warning: {error}")
                    except BaseException:
                        pass
                    return

    def wait_closed(self, timeout: float | None = None) -> bool:
        """Wait until hardware shutdown and lease release have completed."""
        return self._close_done.wait(timeout=timeout)

    def wait_window_may_close(self, timeout: float | None = None) -> bool:
        """Wait until the window need not stay: shutdown has completed, or,
        with no scan, it has not within PPMS_CLOSE_GIVE_UP_S.  Only
        wait_closed says that the hardware shutdown has completed."""
        return self._window_may_close.wait(timeout=timeout)

    def safe_close(
        self,
        *,
        log_warning: Callable[[str], None] | None = None,
        field_rate_fn: Callable[[], float] | None = None,
        field_approach_fn: Callable[[], int] | None = None,
        close_persist_timeout_s: float = PPMS_PERSIST_CLOSE_TIMEOUT_S,
        disconnect_on_unconfirmed_persistent: bool = True,
    ) -> None:
        """Close hardware and executors once with an atomic admission boundary."""
        with self._lifecycle_lock:
            if self.closed:
                return
            self.closed = True
            scan_was_running = self.scan_running
            self.scan_stop_event.set()
            self.macro_stop_event.set()

            recorder = self.run_recorder
            if recorder is not None:
                try:
                    recorder.event("stop_requested", button="the program closing")
                except Exception:
                    pass

            for future in list(self._zurich_futures):
                future.cancel()
            for future in list(self._ppms_futures):
                if (
                    future is not self._scan_future
                    and future not in self._protected_futures
                ):
                    future.cancel()

            pending = [
                future
                for future in (*self._ppms_futures, *self._zurich_futures)
                if not future.done()
            ]
            scan_active = self.close_handoff.active
            self.zurich_executor.shutdown(wait=False, cancel_futures=False)
            self.ppms_executor.shutdown(wait=False, cancel_futures=False)

        def report_warning(message: str) -> None:
            for sink in (log_warning, self.logger):
                if sink is not None:
                    try:
                        sink(message)
                    except BaseException:
                        pass
                    return

        def cleanup(after_worker: bool) -> None:
            errors: list[str] = []
            persistent_confirmed_or_na = True
            if (
                scan_was_running
                and not after_worker
                and self.active_scan_mode in PPMS_FIELD_COMMANDING_MODES
                and not self.scan_field_zero_accepted
                and getattr(self.ppms_environment_controller, "connected", False)
            ):
                try:
                    rate = (
                        field_rate_fn()
                        if field_rate_fn is not None
                        else PPMS_FIELD_SHUTDOWN_FALLBACK_RATE_OE_S
                    )
                    _target, rate = validate_ppms_field_command(0.0, rate)
                    approach = (
                        field_approach_fn()
                        if field_approach_fn is not None
                        else PPMS_FIELD_APPROACH_DEFAULT
                    )
                    self.ppms_environment_controller.set_field(
                        0.0, rate, approach, PPMS_FIELD_END_MODE_PERSISTENT
                    )
                    self.field_ownership.mark_zeroing_requested()
                    self.scan_field_zero_accepted = True
                    if hasattr(self.ppms_environment_controller, "read_environment"):
                        result = finalize_ppms_field_persistent(
                            self.ppms_environment_controller,
                            intended_target_oe=0.0,
                            rate_oe_s=rate,
                            approach_code=approach,
                            timeout_s=close_persist_timeout_s,
                            logger=report_warning,
                            already_commanded=True,
                        )
                        if not result.confirmed and result.outcome != "skipped_disconnected":
                            self.field_ownership.record_release(result)
                            persistent_confirmed_or_na = False
                            errors.append(result.message)
                        elif result.confirmed:
                            self.field_ownership.record_release(result)
                except BaseException as error:
                    self.field_ownership.mark_zero_failed()
                    persistent_confirmed_or_na = False
                    errors.append(
                        f"PPMS: zeroing/persisting the field before close failed: {error}"
                    )
            elif getattr(self.ppms_environment_controller, "connected", False):
                try:
                    result = finalize_ppms_field_persistent(
                        self.ppms_environment_controller,
                        intended_target_oe=None,
                        timeout_s=close_persist_timeout_s,
                        logger=report_warning,
                    )
                    self.field_ownership.record_release(result)
                    if not result.confirmed and result.outcome != "skipped_disconnected":
                        persistent_confirmed_or_na = False
                        errors.append(result.message)
                except BaseException as error:
                    persistent_confirmed_or_na = False
                    errors.append(
                        f"PPMS: confirming Persistent before close failed: {error}"
                    )

            for controller in self.ppms_instrument_controllers.values():
                try:
                    controller.disconnect()
                except BaseException as error:
                    errors.append(str(error))

            if (
                persistent_confirmed_or_na
                or disconnect_on_unconfirmed_persistent
                or self.forced_disconnect_authorized
            ):
                try:
                    self.ppms_environment_controller.disconnect()
                except BaseException as error:
                    errors.append(str(error))

            try:
                self.zurich_executor.shutdown(wait=True, cancel_futures=False)
            except BaseException as error:
                errors.append(str(error))

            try:
                self.zurich_controller.disconnect_mfli()
            except BaseException as error:
                errors.append(str(error))

            for error in errors:
                report_warning(f"PPMS safe-close warning: {error}")

        def emergency_outputs_off() -> None:
            for key in ("6221", "2400"):
                controller = self.ppms_instrument_controllers.get(key)
                if controller is None:
                    continue
                lock = getattr(controller, "lock", None)
                acquired = True
                if lock is not None:
                    acquired = lock.acquire(timeout=0.5)
                if not acquired:
                    report_warning(
                        f"PPMS safe-close warning: {key} lock busy while turning output off"
                    )
                    continue
                try:
                    controller.safe_output_off()
                except BaseException as error:
                    report_warning(f"PPMS safe-close warning: {key}: {error}")
                finally:
                    if lock is not None:
                        lock.release()

        scan_involved = scan_active or scan_was_running
        give_up: threading.Timer | None = None

        def stop_waiting_for_window() -> None:
            if not self._close_done.is_set():
                report_warning(
                    "PPMS safe-close warning: hardware shutdown has not finished; "
                    "the window may close. Check every instrument output and power supply"
                )
                self._window_may_close.set()

        def finished() -> None:
            self._close_done.set()
            self._window_may_close.set()
            if give_up is not None:
                give_up.cancel()

        def wait_and_cleanup() -> None:
            try:
                remaining = list(pending)
                outputs_forced_off = False
                if remaining and not scan_involved:
                    # No scan owns the sources: do not keep their outputs on
                    # while an unrelated task finishes.
                    emergency_outputs_off()
                while remaining:
                    _done, not_done = wait_futures(
                        remaining, timeout=PPMS_CLOSE_DRAIN_TIMEOUT_S
                    )
                    remaining = list(not_done)
                    if remaining:
                        report_warning(
                            f"PPMS safe-close pending: waiting for {len(remaining)} "
                            "in-flight hardware task(s) before disconnecting"
                        )
                        if not outputs_forced_off:
                            outputs_forced_off = True
                            emergency_outputs_off()
                try:
                    self.ppms_executor.shutdown(wait=True, cancel_futures=False)
                except BaseException:
                    pass
                try:
                    self.zurich_executor.shutdown(wait=True, cancel_futures=False)
                except BaseException:
                    pass
                cleanup(after_worker=bool(scan_active or pending))
            finally:
                finished()

        if scan_involved and not pending and not scan_active:
            # A scan's field must be seen to: no time limit, on this thread
            # (the field rate and approach are read from the page).
            try:
                cleanup(after_worker=False)
            finally:
                finished()
            return

        if not scan_involved:
            give_up = threading.Timer(PPMS_CLOSE_GIVE_UP_S, stop_waiting_for_window)
            give_up.daemon = True
            give_up.start()
        # Not a daemon: after the window has gone, the process stays until the
        # outputs are off and the instruments are released.
        threading.Thread(
            target=wait_and_cleanup, name="ppms-close-owner", daemon=False
        ).start()
        if not pending and not scan_active:
            self._window_may_close.wait()


__all__ = [
    "PPMSAppState",
    "PPMS_DEFAULT_RESOURCES",
]

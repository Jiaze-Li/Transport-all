"""Shared PPMS magnetic-field Persistent release and 300 K return orchestration."""

from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass, field
from typing import Callable

from transport.ppms.controllers.qdinstrument import (
    PPMS_FIELD_RELATIVE_TOLERANCE,
    PPMS_FIELD_TOLERANCE_OE,
)
from transport.ppms.engine.errors import PPMSScanCancelled
from transport.ppms.protocol import (
    PPMS_FIELD_END_MODE_PERSISTENT,
    PPMS_FIELD_PERSIST_RELEASE_APPROACH,
    PPMS_FIELD_PERSIST_RELEASE_RATE_OE_S,
    PPMS_FIELD_PERSIST_ZERO_APPROACH,
    PPMS_FIELD_PERSIST_ZERO_RATE_OE_S,
    PPMS_RETURN_ROOM_TEMPERATURE_K,
    PPMS_TEMPERATURE_APPROACH_DEFAULT,
    PPMS_TEMPERATURE_DEFAULT_RATE_K_MIN,
    PPMS_TEMPERATURE_LOW_BOUNDARY_K,
    PPMS_TEMPERATURE_LOW_MAX_RATE_K_MIN,
    ppms_scan_temperature_segments,
    validate_ppms_field_command,
)

PPMS_PERSIST_RELEASE_TIMEOUT_S = 1800.0
PPMS_PERSIST_CLOSE_TIMEOUT_S = 60.0
PPMS_RETURN_300K_TIMEOUT_S = 7200.0
PPMS_TEMPERATURE_STABILITY_TOLERANCE_K = 0.1

_PERSISTENT_STATUSES = frozenset({"persistent", "stablepersistent"})
_DRIVEN_STABLE_STATUSES = frozenset(
    {"stabledriven", "driven", "holding", "stable", "standby"}
)
_FAULT_STATUS_TOKENS = (
    "fault",
    "error",
    "quench",
    "fail",
    "unknown",
    "disabled",
    "magnetoff",
    "overtemp",
)


def normalize_ppms_status(status: object) -> str:
    """Normalize a PPMS temperature or field status string for comparison."""
    return str(status or "").strip().casefold().replace(" ", "")


def is_ppms_field_persistent(status: object) -> bool:
    """Return True when the PPMS field status confirms Persistent mode."""
    return normalize_ppms_status(status) in _PERSISTENT_STATUSES


def is_ppms_field_fault(status: object) -> bool:
    """Return True when the PPMS field status indicates an unsafe/fault state."""
    norm = normalize_ppms_status(status)
    return any(token in norm for token in _FAULT_STATUS_TOKENS)


def is_ppms_field_driven_stable(status: object) -> bool:
    """Return True when the PPMS field is in an explicit Driven-stable allowlist state."""
    norm = normalize_ppms_status(status)
    return norm in _DRIVEN_STABLE_STATUSES


def is_ppms_temperature_stable(status: object) -> bool:
    """Return True when the PPMS temperature status confirms stability at target."""
    return normalize_ppms_status(status) in ("stable", "stableattarget")


def ppms_field_within_tolerance(measured_oe: float, target_oe: float) -> bool:
    """Return True when measured_oe is within PPMS tolerance of target_oe."""
    tolerance = max(
        PPMS_FIELD_TOLERANCE_OE, abs(target_oe) * PPMS_FIELD_RELATIVE_TOLERANCE
    )
    return abs(float(measured_oe) - float(target_oe)) <= tolerance


@dataclass(frozen=True)
class PPMSFieldReleaseResult:
    """Outcome of a mandatory or explicit PPMS Persistent release attempt."""

    outcome: str
    confirmed: bool
    command_sent: bool
    target_oe: float | None
    measured_oe: float | None
    field_status: str
    message: str
    error: str = ""


@dataclass
class PPMSFieldOwnershipState:
    """Single source of truth for PPMS field ownership, target, and release state."""

    owner: str = "idle"
    last_target_oe: float | None = None
    release_state: str = "idle"
    last_release_result: PPMSFieldReleaseResult | None = None
    _lock: threading.RLock = field(
        default_factory=threading.RLock, repr=False, compare=False
    )

    def reset_for_run(self, owner: str) -> None:
        with self._lock:
            self.owner = owner
            if owner == "macro":
                self.last_target_oe = None
            elif owner == "scan":
                self.last_target_oe = None
            self.release_state = "idle"
            self.last_release_result = None

    def release_owner(self) -> None:
        with self._lock:
            self.owner = "idle"

    def record_target(self, target_oe: float | None) -> None:
        with self._lock:
            self.last_target_oe = float(target_oe) if target_oe is not None else None
            self.release_state = "idle"
            self.last_release_result = None

    def mark_zeroing_requested(self) -> None:
        with self._lock:
            self.last_target_oe = 0.0
            self.release_state = "zeroing_requested"

    def mark_zero_failed(self) -> None:
        with self._lock:
            self.release_state = "zero_failed"

    def record_release(self, result: PPMSFieldReleaseResult) -> None:
        with self._lock:
            self.last_release_result = result
            if result.confirmed:
                if result.target_oe is not None:
                    self.last_target_oe = float(result.target_oe)
                self.release_state = (
                    "zeroed_persistent"
                    if self.last_target_oe == 0.0
                    and self.release_state == "zeroing_requested"
                    else "persistent_confirmed"
                )
            elif result.outcome != "skipped_disconnected":
                self.release_state = "release_failed"


def _wait_step(abort_event: threading.Event | None, interval_s: float) -> bool:
    if abort_event is not None:
        return abort_event.wait(interval_s)
    time.sleep(interval_s)
    return False


def _extract_field_readback(data: dict[str, object]) -> tuple[float, str]:
    measured = float(data["field_oe"])
    if not math.isfinite(measured):
        raise ValueError(f"Non-finite PPMS field readback: {measured!r}")
    status = str(data.get("field_status", ""))
    return measured, status


def finalize_ppms_field_persistent(
    remote,
    *,
    intended_target_oe: float | None = None,
    rate_oe_s: float = PPMS_FIELD_PERSIST_RELEASE_RATE_OE_S,
    approach_code: int = PPMS_FIELD_PERSIST_RELEASE_APPROACH,
    timeout_s: float = PPMS_PERSIST_RELEASE_TIMEOUT_S,
    poll_interval_s: float = 1.0,
    abort_event: threading.Event | None = None,
    on_readback: Callable[[dict[str, object]], None] | None = None,
    logger: Callable[[str], None] | None = None,
    already_commanded: bool = False,
    wait_for_stable: bool = True,
) -> PPMSFieldReleaseResult:
    """Safely transition a connected PPMS magnet to confirmed Persistent mode.

    If already confirmed Persistent at the intended field (or any field when
    ``intended_target_oe is None``), no set_field command is sent. When
    ``intended_target_oe is None`` and the magnet is actively ramping, waits
    for a safe stable readback before selecting the target so a mid-ramp
    measured field is never sent as a new setpoint.
    """
    if (
        remote is None
        or not getattr(remote, "connected", False)
        or not hasattr(remote, "read_environment")
    ):
        return PPMSFieldReleaseResult(
            outcome="skipped_disconnected",
            confirmed=False,
            command_sent=False,
            target_oe=intended_target_oe,
            measured_oe=None,
            field_status="",
            message="PPMS not connected; field Persistent state not verified",
        )

    def log(msg: str) -> None:
        if logger is not None:
            try:
                logger(msg)
            except BaseException:
                pass

    def emit_readback(data: dict[str, object]) -> None:
        if on_readback is not None:
            try:
                on_readback(dict(data))
            except BaseException:
                pass

    try:
        _, rate_oe_s = validate_ppms_field_command(0.0, rate_oe_s)
        if intended_target_oe is not None:
            intended_target_oe, _ = validate_ppms_field_command(
                intended_target_oe, rate_oe_s
            )
    except Exception as error:
        return PPMSFieldReleaseResult(
            outcome="blocked",
            confirmed=False,
            command_sent=False,
            target_oe=intended_target_oe,
            measured_oe=None,
            field_status="",
            message=f"Invalid PPMS field release parameters: {error}; check MultiVu",
            error=str(error),
        )

    deadline = time.monotonic() + max(0.0, float(timeout_s))

    try:
        data = remote.read_environment()
        emit_readback(data)
        measured, status = _extract_field_readback(data)
    except Exception as error:
        return PPMSFieldReleaseResult(
            outcome="failed",
            confirmed=False,
            command_sent=False,
            target_oe=intended_target_oe,
            measured_oe=None,
            field_status="",
            message=f"Failed to read PPMS field state before Persistent release: {error}; check MultiVu",
            error=str(error),
        )

    if is_ppms_field_fault(status):
        return PPMSFieldReleaseResult(
            outcome="blocked",
            confirmed=False,
            command_sent=False,
            target_oe=intended_target_oe,
            measured_oe=measured,
            field_status=status,
            message=f"PPMS field status is {status!r} at {measured:+.7g} Oe; cannot safely enter Persistent—check MultiVu",
            error=f"Unsafe PPMS field status: {status}",
        )

    if is_ppms_field_persistent(status) and (
        intended_target_oe is None
        or ppms_field_within_tolerance(measured, intended_target_oe)
    ):
        return PPMSFieldReleaseResult(
            outcome="already_persistent",
            confirmed=True,
            command_sent=False,
            target_oe=intended_target_oe if intended_target_oe is not None else measured,
            measured_oe=measured,
            field_status=status,
            message=f"Field already Persistent at {measured:+.7g} Oe",
        )

    # Wait for safe stable readback before commanding Persistent when not
    # already commanded and not an immediate emergency zeroing path.
    while (
        not already_commanded
        and (wait_for_stable or intended_target_oe is None)
        and not is_ppms_field_driven_stable(status)
    ):
        if abort_event is not None and abort_event.is_set():
            return PPMSFieldReleaseResult(
                outcome="blocked",
                confirmed=False,
                command_sent=False,
                target_oe=None,
                measured_oe=measured,
                field_status=status,
                message=f"Persistent release cancelled while field was {status} at {measured:+.7g} Oe; check MultiVu",
                error="Cancelled",
            )
        if time.monotonic() >= deadline:
            return PPMSFieldReleaseResult(
                outcome="timed_out",
                confirmed=False,
                command_sent=False,
                target_oe=None,
                measured_oe=measured,
                field_status=status,
                message=f"Timed out waiting for field to stabilize from {status} ({measured:+.7g} Oe) before Persistent; check MultiVu",
                error="Timed out waiting for stable field",
            )
        if _wait_step(abort_event, poll_interval_s):
            return PPMSFieldReleaseResult(
                outcome="blocked",
                confirmed=False,
                command_sent=False,
                target_oe=None,
                measured_oe=measured,
                field_status=status,
                message=f"Persistent release cancelled while field was {status} at {measured:+.7g} Oe; check MultiVu",
                error="Cancelled",
            )
        try:
            data = remote.read_environment()
            emit_readback(data)
            measured, status = _extract_field_readback(data)
        except Exception as error:
            return PPMSFieldReleaseResult(
                outcome="failed",
                confirmed=False,
                command_sent=False,
                target_oe=None,
                measured_oe=measured,
                field_status=status,
                message=f"Failed reading PPMS field while waiting to stabilize (last {status} at {measured:+.7g} Oe): {error}; check MultiVu",
                error=str(error),
            )
        if is_ppms_field_fault(status):
            return PPMSFieldReleaseResult(
                outcome="blocked",
                confirmed=False,
                command_sent=False,
                target_oe=None,
                measured_oe=measured,
                field_status=status,
                message=f"PPMS field status became {status!r} at {measured:+.7g} Oe; check MultiVu",
                error=f"Unsafe PPMS field status: {status}",
            )
        if is_ppms_field_persistent(status) and (
            intended_target_oe is None
            or ppms_field_within_tolerance(measured, intended_target_oe)
        ):
            return PPMSFieldReleaseResult(
                outcome="already_persistent",
                confirmed=True,
                command_sent=False,
                target_oe=(
                    intended_target_oe if intended_target_oe is not None else measured
                ),
                measured_oe=measured,
                field_status=status,
                message=f"Field already Persistent at {measured:+.7g} Oe",
            )

    target_oe = intended_target_oe if intended_target_oe is not None else measured
    if not already_commanded:
        try:
            target_oe, rate_oe_s = validate_ppms_field_command(target_oe, rate_oe_s)
            log(
                f"PPMS field release: requesting Persistent at {target_oe:g} Oe "
                f"(rate {rate_oe_s:g} Oe/s, current {status} {measured:+.7g} Oe)"
            )
            initial = remote.set_field(
                target_oe, rate_oe_s, approach_code, PPMS_FIELD_END_MODE_PERSISTENT
            )
        except Exception as error:
            return PPMSFieldReleaseResult(
                outcome="failed",
                confirmed=False,
                command_sent=False,
                target_oe=target_oe,
                measured_oe=measured,
                field_status=status,
                message=f"Failed to command Persistent at {target_oe:g} Oe (last {status} at {measured:+.7g} Oe): {error}; check MultiVu",
                error=str(error),
            )

        if isinstance(initial, dict):
            emit_readback(initial)
            try:
                measured, status = _extract_field_readback(initial)
                if is_ppms_field_persistent(status) and ppms_field_within_tolerance(
                    measured, target_oe
                ):
                    return PPMSFieldReleaseResult(
                        outcome="confirmed_persistent",
                        confirmed=True,
                        command_sent=True,
                        target_oe=target_oe,
                        measured_oe=measured,
                        field_status=status,
                        message=f"Field {target_oe:+g} Oe confirmed Persistent ({measured:+.7g} Oe)",
                    )
            except Exception:
                pass

    while True:
        if abort_event is not None and abort_event.is_set():
            return PPMSFieldReleaseResult(
                outcome="blocked",
                confirmed=False,
                command_sent=True,
                target_oe=target_oe,
                measured_oe=measured,
                field_status=status,
                message=f"Persistent confirmation cancelled for {target_oe:g} Oe (last {status} at {measured:+.7g} Oe); check MultiVu",
                error="Cancelled",
            )
        if time.monotonic() >= deadline:
            return PPMSFieldReleaseResult(
                outcome="timed_out",
                confirmed=False,
                command_sent=True,
                target_oe=target_oe,
                measured_oe=measured,
                field_status=status,
                message=f"Timed out confirming Persistent at {target_oe:g} Oe (last {status} at {measured:+.7g} Oe); check MultiVu",
                error="Timed out confirming Persistent",
            )
        if _wait_step(abort_event, poll_interval_s):
            return PPMSFieldReleaseResult(
                outcome="blocked",
                confirmed=False,
                command_sent=True,
                target_oe=target_oe,
                measured_oe=measured,
                field_status=status,
                message=f"Persistent confirmation cancelled for {target_oe:g} Oe (last {status} at {measured:+.7g} Oe); check MultiVu",
                error="Cancelled",
            )
        try:
            data = remote.read_environment()
            emit_readback(data)
            measured, status = _extract_field_readback(data)
        except Exception as error:
            return PPMSFieldReleaseResult(
                outcome="failed",
                confirmed=False,
                command_sent=True,
                target_oe=target_oe,
                measured_oe=measured,
                field_status=status,
                message=f"Failed reading PPMS field while confirming Persistent at {target_oe:g} Oe (last {status} at {measured:+.7g} Oe): {error}; check MultiVu",
                error=str(error),
            )
        if is_ppms_field_fault(status):
            return PPMSFieldReleaseResult(
                outcome="blocked",
                confirmed=False,
                command_sent=True,
                target_oe=target_oe,
                measured_oe=measured,
                field_status=status,
                message=f"PPMS field status became {status!r} at {measured:+.7g} Oe while confirming Persistent; check MultiVu",
                error=f"Unsafe PPMS field status: {status}",
            )
        if is_ppms_field_persistent(status) and ppms_field_within_tolerance(
            measured, target_oe
        ):
            return PPMSFieldReleaseResult(
                outcome="confirmed_persistent",
                confirmed=True,
                command_sent=True,
                target_oe=target_oe,
                measured_oe=measured,
                field_status=status,
                message=f"Field {target_oe:+g} Oe confirmed Persistent ({measured:+.7g} Oe)",
            )


@dataclass(frozen=True)
class PPMSReturn300KResult:
    """Outcome of the optional Zero field + 300 K return workflow."""

    zero_persistent_confirmed: bool
    temperature_confirmed: bool
    field_result: PPMSFieldReleaseResult
    temperature_k: float | None = None
    temperature_status: str = ""
    error: str = ""


def run_zero_field_and_300k_workflow(
    remote,
    *,
    stop_event: threading.Event,
    is_closed: Callable[[], bool],
    ownership: PPMSFieldOwnershipState | None = None,
    on_status: Callable[[str], None] | None = None,
    on_readback: Callable[[dict[str, object]], None] | None = None,
    logger: Callable[[str], None] | None = None,
    field_timeout_s: float = PPMS_PERSIST_RELEASE_TIMEOUT_S,
    temperature_timeout_s: float = PPMS_RETURN_300K_TIMEOUT_S,
    poll_interval_s: float = 1.0,
) -> PPMSReturn300KResult:
    """Execute: zero field -> confirmed Persistent -> safe 300 K ramp -> stable.

    On Stop/close cancellation before or during 300 K, stops warming immediately
    and ensures Persistent release is still attempted when safe.
    """
    def log(msg: str) -> None:
        if logger is not None:
            try:
                logger(msg)
            except BaseException:
                pass

    def status(msg: str) -> None:
        if on_status is not None:
            try:
                on_status(msg)
            except BaseException:
                pass

    status("CSV saved; zeroing field and confirming Persistent…")
    if ownership is not None:
        ownership.mark_zeroing_requested()
    field_result = finalize_ppms_field_persistent(
        remote,
        intended_target_oe=0.0,
        rate_oe_s=PPMS_FIELD_PERSIST_ZERO_RATE_OE_S,
        approach_code=PPMS_FIELD_PERSIST_ZERO_APPROACH,
        timeout_s=field_timeout_s,
        poll_interval_s=poll_interval_s,
        abort_event=stop_event,
        on_readback=on_readback,
        logger=log,
        wait_for_stable=False,
    )
    if ownership is not None:
        ownership.record_release(field_result)
    if not field_result.confirmed:
        if stop_event.is_set() or is_closed():
            # Late stop/close during zeroing: still try bounded Persistent
            # release without abort_event so the magnet is not left Driven.
            fallback = finalize_ppms_field_persistent(
                remote,
                intended_target_oe=0.0,
                rate_oe_s=PPMS_FIELD_PERSIST_ZERO_RATE_OE_S,
                approach_code=PPMS_FIELD_PERSIST_ZERO_APPROACH,
                timeout_s=PPMS_PERSIST_CLOSE_TIMEOUT_S,
                poll_interval_s=poll_interval_s,
                abort_event=None,
                on_readback=on_readback,
                logger=log,
            )
            raise PPMSScanCancelled(
                f"Zero field + 300 K cancelled; {fallback.message}"
            )
        raise RuntimeError(f"Zero field / Persistent failed: {field_result.message}")

    if stop_event.is_set() or is_closed():
        raise PPMSScanCancelled(
            "Zero field + 300 K cancelled after zero field / Persistent; 300 K warm-up not started"
        )

    status("Field 0 Oe Persistent confirmed; warming safely to 300 K…")
    live = remote.read_environment()
    if on_readback is not None:
        on_readback(dict(live))
    current_k = float(live["temperature_k"])
    target_k = PPMS_RETURN_ROOM_TEMPERATURE_K
    default_rate = PPMS_TEMPERATURE_DEFAULT_RATE_K_MIN
    segments = ppms_scan_temperature_segments(current_k, target_k, default_rate)

    last_temp_k = current_k
    last_temp_status = str(live.get("temperature_status", ""))
    deadline = time.monotonic() + max(0.0, float(temperature_timeout_s))

    for seg_target, seg_rate in segments:
        if stop_event.is_set() or is_closed():
            raise PPMSScanCancelled(
                "Zero field + 300 K cancelled; field is 0 Oe Persistent, 300 K warm-up stopped"
            )
        restore_high_rate = (
            seg_rate < default_rate
            and current_k <= PPMS_TEMPERATURE_LOW_BOUNDARY_K
            and seg_target > PPMS_TEMPERATURE_LOW_BOUNDARY_K
        )
        log(f"PPMS return 300 K segment: {seg_target:g} K at {seg_rate:g} K/min")
        try:
            try:
                remote.set_temperature(
                    seg_target, seg_rate, PPMS_TEMPERATURE_APPROACH_DEFAULT
                )
            except ValueError as error:
                if (
                    seg_rate <= PPMS_TEMPERATURE_LOW_MAX_RATE_K_MIN
                    or f"must not exceed {PPMS_TEMPERATURE_LOW_MAX_RATE_K_MIN:g} K/min"
                    not in str(error)
                ):
                    raise
                seg_rate = PPMS_TEMPERATURE_LOW_MAX_RATE_K_MIN
                restore_high_rate = seg_target > PPMS_TEMPERATURE_LOW_BOUNDARY_K
                log(
                    f"{PPMS_TEMPERATURE_LOW_BOUNDARY_K:g} K boundary rate limit: "
                    f"using {seg_rate:g} K/min to {seg_target:g} K"
                )
                remote.set_temperature(
                    seg_target, seg_rate, PPMS_TEMPERATURE_APPROACH_DEFAULT
                )
        except RuntimeError as error:
            if "SetTemperature" not in str(error) or "return code 1" not in str(error):
                raise
            log(
                f"300 K temperature command returned 1; waiting for actual readback: {error}"
            )

        while True:
            if stop_event.is_set() or is_closed():
                raise PPMSScanCancelled(
                    "Zero field + 300 K cancelled; field is 0 Oe Persistent, 300 K warm-up stopped"
                )
            data = remote.read_environment()
            if on_readback is not None:
                on_readback(dict(data))
            last_temp_k = float(data["temperature_k"])
            last_temp_status = str(data.get("temperature_status", ""))
            if restore_high_rate and last_temp_k > PPMS_TEMPERATURE_LOW_BOUNDARY_K:
                try:
                    remote.set_temperature(
                        seg_target, default_rate, PPMS_TEMPERATURE_APPROACH_DEFAULT
                    )
                    restore_high_rate = False
                    log(
                        f"Above {PPMS_TEMPERATURE_LOW_BOUNDARY_K:g} K: restored {default_rate:g} K/min to {seg_target:g} K"
                    )
                except ValueError as error:
                    if "must not exceed 1 K/min" not in str(error):
                        raise
                except RuntimeError as error:
                    if "SetTemperature" not in str(error) or "return code 1" not in str(
                        error
                    ):
                        raise
                    restore_high_rate = False
            if (
                not restore_high_rate
                and is_ppms_temperature_stable(last_temp_status)
                and abs(last_temp_k - seg_target) <= PPMS_TEMPERATURE_STABILITY_TOLERANCE_K
            ):
                break
            if time.monotonic() >= deadline:
                raise RuntimeError(
                    f"Field is 0 Oe Persistent, but timed out confirming {seg_target:g} K "
                    f"(last {last_temp_status} at {last_temp_k:g} K); check MultiVu"
                )
            stop_event.wait(poll_interval_s)

    return PPMSReturn300KResult(
        zero_persistent_confirmed=True,
        temperature_confirmed=True,
        field_result=field_result,
        temperature_k=last_temp_k,
        temperature_status=last_temp_status,
    )


__all__ = [
    "PPMS_PERSIST_CLOSE_TIMEOUT_S",
    "PPMS_PERSIST_RELEASE_TIMEOUT_S",
    "PPMS_RETURN_300K_TIMEOUT_S",
    "PPMS_TEMPERATURE_STABILITY_TOLERANCE_K",
    "PPMSFieldOwnershipState",
    "PPMSFieldReleaseResult",
    "PPMSReturn300KResult",
    "finalize_ppms_field_persistent",
    "is_ppms_field_driven_stable",
    "is_ppms_field_fault",
    "is_ppms_field_persistent",
    "is_ppms_temperature_stable",
    "normalize_ppms_status",
    "ppms_field_within_tolerance",
    "run_zero_field_and_300k_workflow",
]

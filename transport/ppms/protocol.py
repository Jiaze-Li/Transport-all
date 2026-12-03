"""Hardware-independent PPMS command validation and planning utilities."""

from __future__ import annotations

import math
import numbers

PPMS_TEMPERATURE_MIN_K = 5.0
PPMS_TEMPERATURE_MAX_K = 380.0
PPMS_TEMPERATURE_LOW_BOUNDARY_K = 9.0
PPMS_TEMPERATURE_DEFAULT_RATE_K_MIN = 10.0
PPMS_TEMPERATURE_MAX_RATE_K_MIN = 20.0  # software-request limit above 9 K
PPMS_TEMPERATURE_LOW_MAX_RATE_K_MIN = 1.0

PPMS_TEMPERATURE_APPROACH_FAST_SETTLE = 0
PPMS_TEMPERATURE_APPROACH_NO_OVERSHOOT = 1
PPMS_TEMPERATURE_APPROACH_DEFAULT = PPMS_TEMPERATURE_APPROACH_FAST_SETTLE
PPMS_TEMPERATURE_APPROACH_LABELS: dict[int, str] = {
    PPMS_TEMPERATURE_APPROACH_FAST_SETTLE: "Fast settle",
    PPMS_TEMPERATURE_APPROACH_NO_OVERSHOOT: "No overshoot",
}
PPMS_TEMPERATURE_APPROACH_CODES: dict[str, int] = {
    label: code for code, label in PPMS_TEMPERATURE_APPROACH_LABELS.items()
}
PPMS_TEMPERATURE_APPROACH_DEFAULT_LABEL = PPMS_TEMPERATURE_APPROACH_LABELS[
    PPMS_TEMPERATURE_APPROACH_DEFAULT
]

PPMS_FIELD_LIMIT_OE = 89_900.0
PPMS_FIELD_RATE_DEFAULT_OE_S = 100.0
PPMS_FIELD_RATE_LIMIT_OE_S = 150.0  # strictly below 150 Oe/s
PPMS_FIELD_STOP_ZERO_RATE_OE_S = 100.0
PPMS_FIELD_PERSIST_ZERO_RATE_OE_S = 100.0
PPMS_FIELD_PERSIST_RELEASE_RATE_OE_S = 100.0
PPMS_FIELD_SHUTDOWN_FALLBACK_RATE_OE_S = 100.0
PPMS_RETURN_ROOM_TEMPERATURE_K = 300.0

PPMS_FIELD_APPROACH_LINEAR = 0
PPMS_FIELD_APPROACH_NO_OVERSHOOT = 1
PPMS_FIELD_APPROACH_OSCILLATE = 2
PPMS_FIELD_APPROACH_DEFAULT = PPMS_FIELD_APPROACH_LINEAR
PPMS_FIELD_APPROACH_LABELS: dict[int, str] = {
    PPMS_FIELD_APPROACH_LINEAR: "Linear",
    PPMS_FIELD_APPROACH_NO_OVERSHOOT: "No overshoot",
    PPMS_FIELD_APPROACH_OSCILLATE: "Oscillate",
}
PPMS_FIELD_APPROACH_CODES: dict[str, int] = {
    label: code for code, label in PPMS_FIELD_APPROACH_LABELS.items()
}
PPMS_FIELD_APPROACH_DEFAULT_LABEL = PPMS_FIELD_APPROACH_LABELS[
    PPMS_FIELD_APPROACH_DEFAULT
]

PPMS_FIELD_END_MODE_PERSISTENT = 0
PPMS_FIELD_END_MODE_DRIVEN = 1
PPMS_FIELD_END_MODE_LABELS: dict[int, str] = {
    PPMS_FIELD_END_MODE_PERSISTENT: "Persistent",
    PPMS_FIELD_END_MODE_DRIVEN: "Driven",
}
PPMS_FIELD_END_MODE_CODES: dict[str, int] = {
    label: code for code, label in PPMS_FIELD_END_MODE_LABELS.items()
}
PPMS_FIELD_MANUAL_END_MODE_DEFAULT = PPMS_FIELD_END_MODE_PERSISTENT
PPMS_FIELD_MANUAL_END_MODE_DEFAULT_LABEL = PPMS_FIELD_END_MODE_LABELS[
    PPMS_FIELD_MANUAL_END_MODE_DEFAULT
]
PPMS_FIELD_SCAN_END_MODE = PPMS_FIELD_END_MODE_DRIVEN
PPMS_FIELD_MACRO_DEFAULT_END_MODE = PPMS_FIELD_END_MODE_DRIVEN
PPMS_FIELD_PERSIST_ZERO_APPROACH = PPMS_FIELD_APPROACH_LINEAR
PPMS_FIELD_PERSIST_RELEASE_APPROACH = PPMS_FIELD_APPROACH_LINEAR


def _normalize_integral_code(
    value: object,
    valid_codes: dict[int, str],
    error_message: str,
) -> int:
    """Validate and normalize an integral PPMS command code, rejecting bools/non-finite floats."""
    if isinstance(value, bool):
        raise ValueError(error_message)
    if isinstance(value, numbers.Integral):
        code = int(value)
    elif isinstance(value, numbers.Real):
        numeric = float(value)
        if not math.isfinite(numeric) or not numeric.is_integer():
            raise ValueError(error_message)
        code = int(numeric)
    else:
        raise ValueError(error_message)
    if code not in valid_codes:
        raise ValueError(error_message)
    return code


def validate_ppms_temperature_approach(
    approach_code: object = PPMS_TEMPERATURE_APPROACH_DEFAULT,
) -> int:
    """Validate and return canonical PPMS temperature approach code (0=Fast settle, 1=No overshoot)."""
    return _normalize_integral_code(
        approach_code,
        PPMS_TEMPERATURE_APPROACH_LABELS,
        "PPMS temperature approach parameter is invalid",
    )


def validate_ppms_field_approach(
    approach_code: object = PPMS_FIELD_APPROACH_DEFAULT,
) -> int:
    """Validate and return canonical PPMS field approach code (0=Linear, 1=No overshoot, 2=Oscillate)."""
    return _normalize_integral_code(
        approach_code,
        PPMS_FIELD_APPROACH_LABELS,
        "PPMS field approach parameter is invalid",
    )


def validate_ppms_field_mode(
    mode_code: object = PPMS_FIELD_END_MODE_DRIVEN,
) -> int:
    """Validate and return canonical PPMS field end mode code (0=Persistent, 1=Driven)."""
    return _normalize_integral_code(
        mode_code,
        PPMS_FIELD_END_MODE_LABELS,
        "PPMS field end mode parameter is invalid",
    )


def ppms_temperature_approach_code(label: str) -> int:
    """Resolve a PPMS temperature approach UI label to its canonical code."""
    try:
        return PPMS_TEMPERATURE_APPROACH_CODES[str(label)]
    except KeyError as error:
        raise ValueError("Please select a valid PPMS temperature approach") from error


def ppms_temperature_approach_label(approach_code: object) -> str:
    """Resolve a canonical PPMS temperature approach code to its operator label."""
    return PPMS_TEMPERATURE_APPROACH_LABELS[
        validate_ppms_temperature_approach(approach_code)
    ]


def ppms_field_approach_code(label: str) -> int:
    """Resolve a PPMS field approach UI label to its canonical code."""
    try:
        return PPMS_FIELD_APPROACH_CODES[str(label)]
    except KeyError as error:
        raise ValueError("Please select a valid PPMS field approach") from error


def ppms_field_approach_label(approach_code: object) -> str:
    """Resolve a canonical PPMS field approach code to its operator label."""
    return PPMS_FIELD_APPROACH_LABELS[validate_ppms_field_approach(approach_code)]


def ppms_field_mode_code(label: str) -> int:
    """Resolve a PPMS field end mode UI label to its canonical code."""
    try:
        return PPMS_FIELD_END_MODE_CODES[str(label)]
    except KeyError as error:
        raise ValueError("Please select a valid PPMS field end mode") from error


def ppms_field_mode_label(mode_code: object) -> str:
    """Resolve a canonical PPMS field end mode code to its operator label."""
    return PPMS_FIELD_END_MODE_LABELS[validate_ppms_field_mode(mode_code)]


def validate_ppms_temperature_command(
    target_k: float,
    rate_k_min: float,
    current_k: float | None = None,
) -> tuple[float, float]:
    """Validate PPMS temperature and return (target K, rate K/min).

    Any command whose path enters the 5–9 K interval (inclusive) is limited to
    1 K/min. Commands wholly above 9 K may use up to 20 K/min (software-request
    limit; confirm hardware capability before lab use).
    This conservative whole-ramp limit avoids changing rate mid-ramp.
    """
    target_k = float(target_k)
    rate_k_min = float(rate_k_min)
    if not math.isfinite(target_k) or not math.isfinite(rate_k_min):
        raise ValueError("PPMS target temperature and ramp rate must be finite values")
    if not PPMS_TEMPERATURE_MIN_K <= target_k <= PPMS_TEMPERATURE_MAX_K:
        raise ValueError(
            f"PPMS target temperature must be within {PPMS_TEMPERATURE_MIN_K:g}–"
            f"{PPMS_TEMPERATURE_MAX_K:g} K"
        )
    if rate_k_min <= 0:
        raise ValueError("PPMS temperature ramp rate must be greater than 0 K/min")
    current_valid = current_k is not None and math.isfinite(float(current_k))
    enters_low_range = target_k <= PPMS_TEMPERATURE_LOW_BOUNDARY_K
    if current_valid:
        enters_low_range = enters_low_range or (
            float(current_k) <= PPMS_TEMPERATURE_LOW_BOUNDARY_K
        )
    maximum = (
        PPMS_TEMPERATURE_LOW_MAX_RATE_K_MIN
        if enters_low_range
        else PPMS_TEMPERATURE_MAX_RATE_K_MIN
    )
    if rate_k_min > maximum + 1e-12:
        region = "within the 5–9 K range" if enters_low_range else "above 9 K"
        raise ValueError(
            f"PPMS temperature ramp rate {region} must not exceed {maximum:g} K/min"
        )
    return target_k, rate_k_min


def normalize_ppms_temperature_command(
    target_k: float,
    rate_k_min: float,
    approach_code: object = PPMS_TEMPERATURE_APPROACH_DEFAULT,
    current_k: float | None = None,
) -> tuple[float, float, int]:
    """Validate and normalize a PPMS temperature command to (target K, rate K/min, approach code)."""
    normalized_approach = validate_ppms_temperature_approach(approach_code)
    normalized_target, normalized_rate = validate_ppms_temperature_command(
        target_k, rate_k_min, current_k
    )
    return normalized_target, normalized_rate, normalized_approach


def validate_ppms_field_command(
    target_oe: float,
    rate_oe_s: float,
) -> tuple[float, float]:
    """Validate the PPMS field guardrails used by all field commands."""
    target_oe = float(target_oe)
    rate_oe_s = float(rate_oe_s)
    if not math.isfinite(target_oe) or not math.isfinite(rate_oe_s):
        raise ValueError("PPMS target field and field ramp rate must be finite values")
    if abs(target_oe) > PPMS_FIELD_LIMIT_OE:
        raise ValueError(
            f"PPMS target field must be within ±{PPMS_FIELD_LIMIT_OE:g} Oe"
        )
    if rate_oe_s <= 0 or rate_oe_s >= PPMS_FIELD_RATE_LIMIT_OE_S:
        raise ValueError(
            f"PPMS field ramp rate must be greater than 0 and below "
            f"{PPMS_FIELD_RATE_LIMIT_OE_S:g} Oe/s"
        )
    return target_oe, rate_oe_s


def normalize_ppms_field_command(
    target_oe: float,
    rate_oe_s: float,
    approach_code: object = PPMS_FIELD_APPROACH_DEFAULT,
    mode_code: object = PPMS_FIELD_END_MODE_DRIVEN,
) -> tuple[float, float, int, int]:
    """Validate and normalize a PPMS field command to (target Oe, rate Oe/s, approach, mode)."""
    normalized_approach = validate_ppms_field_approach(approach_code)
    normalized_mode = validate_ppms_field_mode(mode_code)
    normalized_target, normalized_rate = validate_ppms_field_command(
        target_oe, rate_oe_s
    )
    return normalized_target, normalized_rate, normalized_approach, normalized_mode


def ppms_scan_temperature_segments(
    current_k: float,
    target_k: float,
    rate_k_min: float,
) -> list[tuple[float, float]]:
    """A scan's temperature change as [(target K, rate K/min)].  The typed
    rate is kept; a segment at or below 9 K is lowered to 1 K/min, never
    raised to it: min(rate, 1) (review, 2026-10-18: a typed 0.5 K/min went
    up to exactly 1.0 there, against the README's "a typed temperature rate
    is kept").  A warm-up from at or below 9 K returns to the typed rate
    during live polling, in the scan worker."""
    current_k, target_k, rate_k_min = float(current_k), float(target_k), float(rate_k_min)
    validate_ppms_temperature_command(target_k, PPMS_TEMPERATURE_LOW_MAX_RATE_K_MIN)
    validate_ppms_temperature_command(10.0, rate_k_min, 10.0)
    if not math.isfinite(current_k):
        raise ValueError("Current temperature readback is invalid; cannot plan the temperature change")
    boundary = PPMS_TEMPERATURE_LOW_BOUNDARY_K
    low_rate = min(rate_k_min, PPMS_TEMPERATURE_LOW_MAX_RATE_K_MIN)
    # Stage slightly above the inclusive low-temperature boundary, so the
    # high-rate command does not itself request a low-temperature target.
    if target_k <= boundary and current_k > boundary + 0.1:
        return [(boundary + 0.1, rate_k_min), (target_k, low_rate)]
    return [(target_k, low_rate if min(current_k, target_k) <= boundary else rate_k_min)]

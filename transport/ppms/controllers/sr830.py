"""Stanford Research SR830 connection controller, constants and display helpers."""

from __future__ import annotations

from typing import Callable

from transport.ppms.controllers.visa import SafeVisaIdentityController

LOCKIN_DOWNRANGE_FRACTION = 0.01
LOCKIN_DOWNRANGE_READINGS = 3
LOCKIN_UPRANGE_FRACTION = 0.85

STFMR_LOCKIN_SR830_TIME_CONSTANTS = {
    "1 ms": 4,
    "3 ms": 5,
    "10 ms": 6,
    "30 ms": 7,
    "100 ms": 8,
    "300 ms": 9,
    "1 s": 10,
    "3 s": 11,
    "10 s": 12,
}

NONLOCAL_SR830_FULL_SCALE_V = (
    2e-9, 5e-9, 10e-9, 20e-9, 50e-9, 100e-9, 200e-9, 500e-9,
    1e-6, 2e-6, 5e-6, 10e-6, 20e-6, 50e-6, 100e-6, 200e-6,
    500e-6, 1e-3, 2e-3, 5e-3, 10e-3, 20e-3, 50e-3, 100e-3,
    200e-3, 500e-3, 1.0,
)
NONLOCAL_LOCKIN_TIME_CONSTANT_S = 1.0
NONLOCAL_LOCKIN_FILTER_ORDER = 2
SR830_TIME_CONSTANTS_S = (
    1e-05, 3e-05, 0.0001, 0.0003, 0.001, 0.003, 0.01, 0.03,
    0.1, 0.3, 1.0, 3.0, 10.0, 30.0, 100.0, 300.0, 1000.0, 3000.0, 10000.0, 30000.0,
)

SR830_DISPLAY_XY_COMMANDS = ("DDEF 1,0,0", "DDEF 2,0,0")


def show_sr830_x_and_y(instrument, logger=None, label: str = "SR830") -> bool:
    """Configure SR830 front-panel displays to show X and Y."""
    try:
        for command in SR830_DISPLAY_XY_COMMANDS:
            instrument.write(command)
        return True
    except Exception as error:
        if logger is not None:
            logger(f"{label}: the display was not set to X and Y: {error}")
        return False


class SR830Controller(SafeVisaIdentityController):
    """PPMS SR830 connection: identity check, lease and the X/Y front-panel display.

    The PPMS set-up, range rule and readings live in the panel's initialization
    and the scan runner; this class owns only the VISA connection.
    """

    def __init__(self, logger: Callable[[str], None]) -> None:
        super().__init__(logger, "Stanford SR830", "SR830", owner_scope="PPMS")

    def connect(self, resource_name: str) -> str:
        identity = super().connect(resource_name)
        with self.lock:
            if self.instrument is not None:
                show_sr830_x_and_y(self.instrument, self.logger, self.label)
        return identity


__all__ = [
    "LOCKIN_DOWNRANGE_FRACTION",
    "LOCKIN_DOWNRANGE_READINGS",
    "LOCKIN_UPRANGE_FRACTION",
    "NONLOCAL_LOCKIN_FILTER_ORDER",
    "NONLOCAL_LOCKIN_TIME_CONSTANT_S",
    "NONLOCAL_SR830_FULL_SCALE_V",
    "SR830Controller",
    "SR830_DISPLAY_XY_COMMANDS",
    "SR830_TIME_CONSTANTS_S",
    "STFMR_LOCKIN_SR830_TIME_CONSTANTS",
    "show_sr830_x_and_y",
]

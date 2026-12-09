"""Shared codec types."""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum


class Mode(IntEnum):
    """Modulation mode, stored in the low nibble of the VERMODE byte."""

    SPECTRUM_ROM = 0
    SPECTRUM_TURBO = 1
    SPECTRUM_HYPER = 2
    AFSK = 3
    ULTRASONIC = 4


@dataclass(frozen=True)
class Frame:
    mode: Mode
    payload: bytes

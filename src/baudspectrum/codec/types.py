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
    ACOUSTIC_FAST = 5
    ACOUSTIC_BALANCED = 6
    ACOUSTIC_ROBUST = 7
    ACOUSTIC_ULTRA_FAST = 8
    ACOUSTIC_ULTRA_ROBUST = 9


class PayloadType(IntEnum):
    """Payload type, carried in the TYPE byte of a v2 frame. v1 frames are always URL."""

    URL = 0
    TEXT = 1
    WIFI = 2
    VCARD = 3


@dataclass(frozen=True)
class Frame:
    mode: Mode
    payload: bytes
    ptype: int = 0  # PayloadType value; v1 frames carry no type and report URL (0)

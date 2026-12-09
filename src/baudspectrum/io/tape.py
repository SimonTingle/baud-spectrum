"""Tape file export: TAP, TZX and CDT.

* TAP: one data block, ``len(2, LE) | flag 0xFF | data | XOR checksum``.
* TZX / CDT: ``"ZXTape!\\x1a"`` + version 1.20 + one Turbo Speed Data block (ID 0x11).
  CDT (Amstrad CPC) uses the same container as TZX, so the bytes are identical.

Turbo timings are the protocol's Z80 T-state values divided by the speed factor
(rom=1, turbo=2, hyper=3), so the pilot duration stays fixed at 0.5 s.
"""

from __future__ import annotations

import struct
from functools import reduce
from pathlib import Path
from typing import Literal

TZX_SIGNATURE = b"ZXTape!\x1a"
TZX_VERSION = (1, 20)
TURBO_BLOCK_ID = 0x11

Z80_CLOCK_HZ = 3_500_000
PILOT_SECONDS = 0.5
PAUSE_MS = 100
PILOT_T = 2168
SYNC1_T = 667
SYNC2_T = 735
ZERO_T = 855
ONE_T = 1710
FLAG_DATA = 0xFF

SPEED_FACTORS: dict[str, int] = {"rom": 1, "turbo": 2, "hyper": 3}

_MAX_TAP_DATA = 0xFFFF - 2  # length field counts flag + data + checksum
_MAX_TZX_DATA = 0xFFFFFF  # 3-byte data length


def tap_block(data: bytes) -> bytes:
    """Encode one TAP data block (flag 0xFF, XOR checksum over flag and data)."""
    if len(data) > _MAX_TAP_DATA:
        raise ValueError(f"TAP block data too long: {len(data)} bytes")
    body = bytes([FLAG_DATA]) + data
    checksum = reduce(lambda a, b: a ^ b, body, 0)
    return struct.pack("<H", len(body) + 1) + body + bytes([checksum])


def turbo_block(data: bytes, speed: Literal["rom", "turbo", "hyper"] = "turbo") -> bytes:
    """Encode one TZX Turbo Speed Data block (ID 0x11) for ``data``."""
    if speed not in SPEED_FACTORS:
        raise ValueError(f"unknown speed: {speed!r}")
    if len(data) > _MAX_TZX_DATA:
        raise ValueError(f"TZX block data too long: {len(data)} bytes")
    factor = SPEED_FACTORS[speed]
    pilot = round(PILOT_T / factor)
    pilot_count = round(PILOT_SECONDS * Z80_CLOCK_HZ / pilot)
    header = struct.pack(
        "<HHHHHHBH",
        pilot,
        round(SYNC1_T / factor),
        round(SYNC2_T / factor),
        round(ZERO_T / factor),
        round(ONE_T / factor),
        pilot_count,
        8,  # used bits in last byte: every byte is full
        PAUSE_MS,
    )
    return bytes([TURBO_BLOCK_ID]) + header + len(data).to_bytes(3, "little") + data


def tzx_file(data: bytes, speed: Literal["rom", "turbo", "hyper"] = "turbo") -> bytes:
    """Return a complete TZX file containing one turbo data block."""
    return TZX_SIGNATURE + bytes(TZX_VERSION) + turbo_block(data, speed)


def export(
    frame: bytes,
    fmt: Literal["tap", "tzx", "cdt"],
    path: str | Path,
    speed: Literal["rom", "turbo", "hyper"] = "turbo",
) -> None:
    """Write ``frame`` (as produced by ``framing.build``) to a tape file."""
    if fmt == "tap":
        blob = tap_block(frame)
    elif fmt in ("tzx", "cdt"):
        blob = tzx_file(frame, speed)
    else:
        raise ValueError(f"unknown tape format: {fmt!r}")
    Path(path).write_bytes(blob)

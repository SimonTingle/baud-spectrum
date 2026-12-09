"""Frame layout, wrapped in Reed-Solomon FEC.

v2 (emitted by :func:`build`)::

    MAGIC "BS" | VERMODE | TYPE(1) | LEN(2, BE) | PAYLOAD | CRC16(2, BE)

v1 (still accepted by :func:`parse`)::

    MAGIC "BS" | VERMODE | LEN(1) | PAYLOAD | CRC16(2, BE)

VERMODE is ``version << 4 | mode``. The CRC covers VERMODE through PAYLOAD.
v1 frames carry no type and parse as URL payloads.
"""

from __future__ import annotations

from baudspectrum.codec import fec
from baudspectrum.codec.types import Frame, Mode, PayloadType

MAGIC = b"BS"
VERSION = 2  # version emitted by build()
_V1 = 1
_V2 = 2
_MAX_URL = 256
_MAX_OTHER = 1024
_HEADER_V1 = len(MAGIC) + 1 + 1  # magic + vermode + len(1)
_HEADER_V2 = len(MAGIC) + 1 + 1 + 2  # magic + vermode + type + len(2)
_CRC_LEN = 2


def crc16(b: bytes) -> int:
    """CRC-16/CCITT-FALSE: poly 0x1021, init 0xFFFF, no reflection, no final XOR."""
    crc = 0xFFFF
    for byte in b:
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


def max_payload(ptype: int) -> int:
    """Largest payload allowed for a payload type (URLs are capped at 256 bytes)."""
    return _MAX_URL if ptype == PayloadType.URL else _MAX_OTHER


def build(payload: bytes, mode: Mode, ptype: int = 0) -> bytes:
    """Build a v2 frame around ``payload`` and return it Reed-Solomon protected."""
    kind = PayloadType(ptype)  # raises ValueError for unknown types
    limit = max_payload(kind)
    if len(payload) > limit:
        raise ValueError(f"payload too long: {len(payload)} > {limit} for {kind.name}")
    body = (
        bytes([(VERSION << 4) | int(mode), int(kind)]) + len(payload).to_bytes(2, "big") + payload
    )
    core = MAGIC + body + crc16(body).to_bytes(_CRC_LEN, "big")
    return fec.protect(core)


def parse(data: bytes) -> Frame | None:
    """Recover, validate and unpack a v1 or v2 frame. Returns ``None`` on any failure."""
    core = fec.recover(data)
    if core is None or len(core) < _HEADER_V1 + _CRC_LEN or core[: len(MAGIC)] != MAGIC:
        return None

    vermode = core[2]
    version = vermode >> 4
    try:
        mode = Mode(vermode & 0x0F)
    except ValueError:
        return None

    if version == _V1:
        ptype = 0
        length = core[3]
        header = _HEADER_V1
    elif version == _V2:
        if len(core) < _HEADER_V2 + _CRC_LEN:
            return None
        ptype = core[3]
        try:
            PayloadType(ptype)
        except ValueError:
            return None
        length = int.from_bytes(core[4:6], "big")
        header = _HEADER_V2
    else:
        return None

    if len(core) != header + length + _CRC_LEN:
        return None
    body = core[2:-_CRC_LEN]
    if crc16(body) != int.from_bytes(core[-_CRC_LEN:], "big"):
        return None
    return Frame(mode=mode, payload=core[header:-_CRC_LEN], ptype=ptype)

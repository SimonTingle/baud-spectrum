"""Frame layout: MAGIC | VERMODE | LEN | PAYLOAD | CRC16, wrapped in Reed-Solomon FEC."""

from __future__ import annotations

from baudspectrum.codec import fec
from baudspectrum.codec.types import Frame, Mode

MAGIC = b"BS"
VERSION = 1
_MAX_PAYLOAD = 255
_OVERHEAD = len(MAGIC) + 1 + 1 + 2  # magic + vermode + len + crc16


def crc16(b: bytes) -> int:
    """CRC-16/CCITT-FALSE: poly 0x1021, init 0xFFFF, no reflection, no final XOR."""
    crc = 0xFFFF
    for byte in b:
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return crc


def build(payload: bytes, mode: Mode) -> bytes:
    """Build a frame around ``payload`` and return it Reed-Solomon protected."""
    if len(payload) > _MAX_PAYLOAD:
        raise ValueError(f"payload too long: {len(payload)} > {_MAX_PAYLOAD}")
    vermode = bytes([(VERSION << 4) | int(mode)])
    body = vermode + bytes([len(payload)]) + payload
    core = MAGIC + body + crc16(body).to_bytes(2, "big")
    return fec.protect(core)


def parse(data: bytes) -> Frame | None:
    """Recover, validate and unpack a frame. Returns ``None`` on any failure."""
    core = fec.recover(data)
    if core is None or len(core) < _OVERHEAD or core[: len(MAGIC)] != MAGIC:
        return None

    vermode = core[2]
    if vermode >> 4 != VERSION:
        return None
    try:
        mode = Mode(vermode & 0x0F)
    except ValueError:
        return None

    length = core[3]
    if len(core) != _OVERHEAD + length:
        return None

    body = core[2:-2]
    if crc16(body) != int.from_bytes(core[-2:], "big"):
        return None
    return Frame(mode=mode, payload=core[4:-2])

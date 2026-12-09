"""Reed-Solomon forward error correction (RS(255, 223), 32 parity bytes per chunk)."""

from __future__ import annotations

import reedsolo

NSYM = 32


def protect(b: bytes) -> bytes:
    """Append Reed-Solomon parity. Input longer than 223 bytes is chunked by reedsolo."""
    return bytes(reedsolo.RSCodec(NSYM).encode(b))


def recover(b: bytes) -> bytes | None:
    """Correct errors and return the original bytes, or ``None`` if uncorrectable."""
    try:
        msg, _msgecc, _errata = reedsolo.RSCodec(NSYM).decode(b)
    except reedsolo.ReedSolomonError:
        return None
    return bytes(msg)

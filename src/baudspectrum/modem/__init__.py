"""Top-level modem API: URL payload -> burst audio, and audio -> decoded frame.

Every transmission is the same frame sent twice (each copy with its own pilot) with
0.2 s of silence in between. :func:`receive` works offline on a full recording.
"""

from __future__ import annotations

from typing import Literal, Protocol

import numpy as np
from numpy.typing import NDArray

from baudspectrum.codec import framing, prefix
from baudspectrum.codec.types import Frame, Mode
from baudspectrum.modem import afsk, detect, spectrum, ultrasonic
from baudspectrum.rx import security

SAMPLE_RATE = 44100
GAP_S = 0.2
_BLOCK = 2048
_MAX_PAYLOAD = 255

_SPEED: dict[Mode, Literal["rom", "turbo", "hyper"]] = {
    Mode.SPECTRUM_ROM: "rom",
    Mode.SPECTRUM_TURBO: "turbo",
    Mode.SPECTRUM_HYPER: "hyper",
}


class _Demod(Protocol):
    def feed(self, chunk: NDArray[np.float32]) -> list[bytes]: ...

    def flush(self) -> list[bytes]: ...


def mode_from(cfg_mode: str, speed: str) -> Mode:
    """Map the configured mode name and spectrum speed to a :class:`Mode`.

    ``cfg_mode`` is ``afsk``, ``ultrasonic`` or anything else (``spectrum``/``auto``),
    which selects the Spectrum modem at ``speed`` (``rom``, ``turbo`` or ``hyper``).
    """
    name = cfg_mode.lower()
    if name == "afsk":
        return Mode.AFSK
    if name == "ultrasonic":
        return Mode.ULTRASONIC
    by_speed = {
        "rom": Mode.SPECTRUM_ROM,
        "turbo": Mode.SPECTRUM_TURBO,
        "hyper": Mode.SPECTRUM_HYPER,
    }
    try:
        return by_speed[speed.lower()]
    except KeyError as exc:
        raise ValueError(f"unknown speed: {speed!r}") from exc


def _modulate(frame: bytes, mode: Mode, sr: int) -> NDArray[np.float32]:
    if mode in _SPEED:
        return spectrum.modulate(frame, _SPEED[mode], sr)
    if mode is Mode.AFSK:
        return afsk.modulate(frame, sr)
    return ultrasonic.modulate(frame, sr)


def _make_demod(mode: Mode, sr: int) -> _Demod:
    if mode in _SPEED:
        return spectrum.Demod(sr)
    if mode is Mode.AFSK:
        return afsk.Demod(sr)
    return ultrasonic.Demod(sr)


def transmit(url_payload: bytes, mode: Mode) -> NDArray[np.float32]:
    """Frame ``url_payload`` for ``mode`` and return the burst, sent twice, as float32."""
    if len(url_payload) > _MAX_PAYLOAD:
        raise ValueError(f"payload too long: {len(url_payload)} > {_MAX_PAYLOAD} bytes")
    frame = framing.build(url_payload, mode)
    burst = _modulate(frame, mode, SAMPLE_RATE)
    gap = np.zeros(round(GAP_S * SAMPLE_RATE), dtype=np.float32)
    return np.concatenate([burst, gap, burst]).astype(np.float32)


def receive(x: NDArray[np.float32], sr: int = SAMPLE_RATE) -> Frame | None:
    """Decode the first valid frame in a recording, or ``None``.

    The detector's guess (if any) is tried first; every other mode is then tried in
    turn, so a missed or wrong pilot detection does not lose the frame.
    """
    samples = np.asarray(x, dtype=np.float32).ravel()
    detected = _detect(samples, sr)
    order = [detected] if detected is not None else []
    order += [m for m in Mode if m != detected]
    for mode in order:
        for raw in _demodulate(mode, samples, sr):
            frame = framing.parse(raw)
            if frame is not None:
                return frame
    return None


def _detect(x: NDArray[np.float32], sr: int) -> Mode | None:
    det = detect.Detector(sr)
    for i in range(0, x.size, _BLOCK):
        mode = det.feed(x[i : i + _BLOCK])
        if mode is not None:
            return mode
    return None


def _demodulate(mode: Mode, x: NDArray[np.float32], sr: int) -> list[bytes]:
    demod = _make_demod(mode, sr)
    out: list[bytes] = []
    for i in range(0, x.size, _BLOCK):
        out.extend(demod.feed(x[i : i + _BLOCK]))
    out.extend(demod.flush())
    return out


def url_payload(url: str) -> bytes:
    """Validate ``url`` and prefix-encode it into frame payload bytes."""
    payload = prefix.encode(security.validate(url))
    if len(payload) > _MAX_PAYLOAD:
        raise security.InvalidURL(f"URL too long after encoding ({len(payload)} bytes)")
    return payload


def encode_url(url: str, mode: Mode) -> NDArray[np.float32]:
    """Validate, prefix-encode and modulate ``url`` for ``mode``."""
    return transmit(url_payload(url), mode)

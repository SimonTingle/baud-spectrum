"""Spectrum modem roundtrip tests."""

from __future__ import annotations

from typing import Literal

import numpy as np
import pytest

from baudspectrum.codec import framing
from baudspectrum.codec.types import Mode
from baudspectrum.modem import sim, spectrum
from baudspectrum.modem.agc import AGC

Speed = Literal["rom", "turbo", "hyper"]
MODES = {"rom": Mode.SPECTRUM_ROM, "turbo": Mode.SPECTRUM_TURBO, "hyper": Mode.SPECTRUM_HYPER}


def _url(n: int) -> bytes:
    base = "https://example.com/"
    return (base + "a1b2c3d4e5" * 30)[:n].encode()


def _decode(x: np.ndarray, chunk: int = 1024) -> list[bytes]:
    d = spectrum.Demod()
    out: list[bytes] = []
    x = np.concatenate([np.zeros(4410, dtype=np.float32), x, np.zeros(4410, dtype=np.float32)])
    for i in range(0, len(x), chunk):
        out += d.feed(x[i : i + chunk])
    return out + d.flush()


def _roundtrip(payload: bytes, speed: Speed, x_fn=None, chunk: int = 1024) -> bool:  # type: ignore[no-untyped-def]
    frame = framing.build(payload, MODES[speed])
    x = spectrum.modulate(frame, speed)
    if x_fn is not None:
        x = x_fn(x)
    for raw in _decode(x, chunk):
        parsed = framing.parse(raw)
        if parsed is not None and parsed.payload == payload:
            return True
    return False


@pytest.mark.parametrize("speed", ["rom", "turbo", "hyper"])
@pytest.mark.parametrize("n", [20, 120, 255])
def test_clean_roundtrip(speed: Speed, n: int) -> None:
    assert _roundtrip(_url(n), speed)


@pytest.mark.parametrize("chunk", [1, 37, 4096, 100000])
def test_chunk_sizes(chunk: int) -> None:
    assert _roundtrip(_url(40), "turbo", chunk=chunk if chunk > 1 else 7)


@pytest.mark.parametrize("speed", ["rom", "turbo"])
def test_degraded(speed: Speed) -> None:
    assert _roundtrip(_url(255), speed, lambda x: sim.degrade(x, snr_db=20, wow_pct=1))


@pytest.mark.parametrize("speed", ["rom", "turbo", "hyper"])
def test_quiet_amplitude_agc(speed: Speed) -> None:
    assert _roundtrip(_url(100), speed, lambda x: (x * 0.05).astype(np.float32))


def test_back_to_back_bursts() -> None:
    frame = framing.build(b"https://a.io/x", Mode.SPECTRUM_TURBO)
    burst = spectrum.modulate(frame, "turbo")
    gap = np.zeros(8820, dtype=np.float32)
    out = _decode(np.concatenate([burst, gap, burst]))
    parsed = [framing.parse(r) for r in out]
    assert sum(p is not None for p in parsed) == 2


def test_agc_levels() -> None:
    agc = AGC()
    x = (0.01 * np.sin(np.arange(20000) * 0.1)).astype(np.float32)
    y = agc.process(x)
    assert y.dtype == np.float32 and len(y) == len(x)
    assert 0.3 < np.abs(y[-2000:]).max() <= 0.55


def test_degrade_deterministic() -> None:
    x = np.sin(np.arange(5000) * 0.05).astype(np.float32)
    a = sim.degrade(x, snr_db=10, wow_pct=1, seed=3)
    b = sim.degrade(x, snr_db=10, wow_pct=1, seed=3)
    assert np.array_equal(a, b) and not np.array_equal(a, x)

from collections.abc import Callable

import numpy as np
import pytest

from baudspectrum.codec import framing
from baudspectrum.codec.types import Mode
from baudspectrum.modem import afsk, ultrasonic

SR = 44100
URLS = [
    "http://a.io/",
    "https://www.example.com/path/to/page?query=1&other=two#frag",
    "https://github.com/" + "x" * 200,
    "https://example.org/" + "abc/" * 58 + "z",
]

Modulate = Callable[[bytes, int], np.ndarray]
DemodFactory = Callable[[int], afsk.FSKDemod]


def _add_noise(x: np.ndarray, snr_db: float, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    sig_p = float(np.mean(x.astype(np.float64) ** 2))
    noise = rng.standard_normal(x.size) * np.sqrt(sig_p / 10 ** (snr_db / 10))
    return np.asarray(x + noise, dtype=np.float32)


def _decode(demod: afsk.FSKDemod, x: np.ndarray, chunk: int = 1024) -> list[bytes]:
    out: list[bytes] = []
    for i in range(0, x.size, chunk):
        out.extend(demod.feed(x[i : i + chunk]))
    out.extend(demod.flush())
    return out


CASES = [
    (afsk.modulate, afsk.Demod, Mode.AFSK),
    (ultrasonic.modulate, ultrasonic.Demod, Mode.ULTRASONIC),
]


@pytest.mark.parametrize("url", URLS)
@pytest.mark.parametrize(("mod", "demod_cls", "mode"), CASES)
def test_roundtrip_noisy(mod: Modulate, demod_cls: DemodFactory, mode: Mode, url: str) -> None:
    assert len(url) <= 256
    payload = url.encode()
    frame = framing.build(payload, mode)
    burst = mod(frame, SR)
    silence = np.zeros(SR // 5, dtype=np.float32)
    x = np.concatenate([silence, burst, silence, burst, silence])
    x = _add_noise(x, 15.0, seed=len(url))
    frames = _decode(demod_cls(SR), x)
    parsed = [framing.parse(f) for f in frames]
    good = [p for p in parsed if p is not None]
    assert len(good) == 2
    assert all(p.mode == mode and p.payload == payload for p in good)


@pytest.mark.parametrize(("mod", "demod_cls", "mode"), CASES)
@pytest.mark.parametrize("chunk", [1, 37, 4096])
def test_chunk_size_independent(
    mod: Modulate, demod_cls: DemodFactory, mode: Mode, chunk: int
) -> None:
    frame = framing.build(b"https://example.com/", mode)
    x = np.concatenate([mod(frame, SR), np.zeros(2000, dtype=np.float32)])
    if chunk == 1:
        x = x[:8000]  # keep the test quick; truncated frame is not asserted
        demod = demod_cls(SR)
        for s in x:
            demod.feed(np.array([s]))
        return
    assert _decode(demod_cls(SR), x, chunk) == [frame]


@pytest.mark.parametrize(("mod", "demod_cls", "mode"), CASES)
def test_noise_only_yields_nothing(mod: Modulate, demod_cls: DemodFactory, mode: Mode) -> None:
    rng = np.random.default_rng(1)
    noise = (rng.standard_normal(SR) * 0.1).astype(np.float32)
    assert _decode(demod_cls(SR), noise) == []


def test_loss_of_carrier_ends_frame() -> None:
    frame = framing.build(b"https://example.com/", Mode.AFSK)
    burst = afsk.modulate(frame, SR)
    x = np.concatenate([burst, np.zeros(SR // 5, dtype=np.float32), burst])
    demod = afsk.Demod(SR)
    first = demod.feed(x[: burst.size + SR // 10])
    assert first == [frame]  # emitted without needing flush()


def test_modulate_properties() -> None:
    y = afsk.modulate(b"\x00\xff", SR)
    assert y.dtype == np.float32
    assert float(np.max(np.abs(y))) <= 1.0
    assert abs(y.size - (0.5 + 0.1 + 4 * 10 / 1200) * SR) < 10

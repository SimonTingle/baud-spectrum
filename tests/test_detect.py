import numpy as np
import pytest

from baudspectrum.codec import framing
from baudspectrum.codec.types import Mode
from baudspectrum.modem import afsk, ultrasonic
from baudspectrum.modem.detect import Detector, pilot_hz

SR = 44100
PAYLOAD = b"https://example.com/"


def _square_pilot(factor: int, seconds: float = 0.3) -> np.ndarray:
    half = 2168 * SR / 3.5e6 / factor
    n = int(seconds * SR)
    k = np.floor(np.arange(n) / half).astype(np.int64)
    return (0.8 * np.where(k % 2 == 0, 1.0, -1.0)).astype(np.float32)


def _run(x: np.ndarray, chunk: int = 1024) -> Mode | None:
    det = Detector(SR)
    for i in range(0, x.size, chunk):
        m = det.feed(x[i : i + chunk])
        if m is not None:
            return m
    return None


def test_pilot_frequencies() -> None:
    assert [round(pilot_hz(f)) for f in (1, 2, 3)] == [807, 1614, 2422]


@pytest.mark.parametrize(
    ("factor", "mode"),
    [(1, Mode.SPECTRUM_ROM), (2, Mode.SPECTRUM_TURBO), (3, Mode.SPECTRUM_HYPER)],
)
def test_spectrum_pilots(factor: int, mode: Mode) -> None:
    assert _run(_square_pilot(factor)) == mode


@pytest.mark.parametrize("factor", [1, 2, 3])
def test_spectrum_pilot_with_noise(factor: int) -> None:
    rng = np.random.default_rng(factor)
    x = _square_pilot(factor) + rng.standard_normal(int(0.3 * SR)).astype(np.float32) * 0.1
    assert _run(x) == [Mode.SPECTRUM_ROM, Mode.SPECTRUM_TURBO, Mode.SPECTRUM_HYPER][factor - 1]


def test_afsk_and_ultrasonic() -> None:
    frame = framing.build(PAYLOAD, Mode.AFSK)
    assert _run(afsk.modulate(frame, SR)[: int(0.3 * SR)]) == Mode.AFSK
    assert _run(ultrasonic.modulate(frame, SR)[: int(0.3 * SR)]) == Mode.ULTRASONIC


def test_silence_and_noise_give_none_and_reset() -> None:
    assert _run(np.zeros(SR, dtype=np.float32)) is None
    rng = np.random.default_rng(0)
    assert _run((rng.standard_normal(SR) * 0.1).astype(np.float32)) is None
    det = Detector(SR)
    x = _square_pilot(2, 0.5)
    got = [det.feed(x[i : i + 1024]) for i in range(0, x.size, 1024)]
    assert Mode.SPECTRUM_TURBO in got
    assert got.count(Mode.SPECTRUM_TURBO) == 1
    det.reset()
    assert _run(x) == Mode.SPECTRUM_TURBO

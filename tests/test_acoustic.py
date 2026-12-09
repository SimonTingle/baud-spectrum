"""Acoustic (echo-proof) modem: room-simulator matrix, clock/rate/level robustness, streaming."""

from __future__ import annotations

import importlib.util
import random
import string
import time
from pathlib import Path
from typing import Any, cast

import numpy as np
import pytest
from scipy.signal import resample_poly

from baudspectrum import cli
from baudspectrum.codec import framing
from baudspectrum.codec import payload as payload_codec
from baudspectrum.codec.payload import Payload
from baudspectrum.codec.types import Mode, PayloadType
from baudspectrum.modem import acoustic, mode_from, receive, transmit

_spec = importlib.util.spec_from_file_location(
    "room_sim", Path(__file__).resolve().parents[1] / "tools" / "room_sim.py"
)
assert _spec is not None and _spec.loader is not None
_room_sim = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_room_sim)
room: Any = _room_sim.room

MODES = {
    "fast": Mode.ACOUSTIC_FAST,
    "balanced": Mode.ACOUSTIC_BALANCED,
    "robust": Mode.ACOUSTIC_ROBUST,
}
ROOMS = [(0.15, 15.0), (0.2, 10.0), (0.3, 6.0), (0.4, 3.0)]
RANGE = {"fast": 2, "balanced": 3, "robust": 4}  # how many ROOMS each speed must pass
SEEDS = range(5)


def _text(seed: int) -> str:
    rng = random.Random(seed)
    return "".join(rng.choice(string.ascii_letters + " ") for _ in range(260))


def _frame(speed: str, seed: int) -> tuple[bytes, bytes]:
    body = payload_codec.encode(Payload(PayloadType.TEXT, _text(seed)))
    return body, framing.build(body, MODES[speed], PayloadType.TEXT)


def _channel(
    speed: str,
    seed: int,
    rt60: float,
    drr: float,
    snr: float = 40.0,
    ppm: float = 0.0,
    sr_out: int = 44100,
    scale: float = 1.0,
) -> tuple[np.ndarray, bytes, int]:
    body, frame = _frame(speed, seed)
    x = acoustic.modulate(frame, cast(Any, speed))
    x = np.concatenate([np.zeros(8000), x, np.zeros(8000)]).astype(np.float32)
    y = room(x, rt60, drr, snr_db=snr, seed=seed, clock_ppm=ppm)
    if sr_out != 44100:
        y = resample_poly(y, sr_out, 44100).astype(np.float32)
    return (y * scale).astype(np.float32), body, sr_out


def _decodes(y: np.ndarray, body: bytes, sr: int, chunk: int = 2048) -> bool:
    demod = acoustic.Demod(sr)
    out: list[bytes] = []
    for i in range(0, y.size, chunk):
        out.extend(demod.feed(y[i : i + chunk]))
    out.extend(demod.flush())
    return any((f := framing.parse(o)) is not None and f.payload == body for o in out)


_CASES = [
    pytest.param(sp, rt, drr, id=f"{sp}-rt{rt}-drr{drr:g}")
    for sp, n in RANGE.items()
    for rt, drr in ROOMS[:n]
]


@pytest.mark.parametrize(("speed", "rt60", "drr"), _CASES)
def test_room_matrix(speed: str, rt60: float, drr: float) -> None:
    for seed in SEEDS:
        y, body, sr = _channel(speed, seed, rt60, drr)
        assert _decodes(y, body, sr), f"seed {seed}"


def _hardest(speed: str) -> tuple[float, float]:
    return ROOMS[RANGE[speed] - 1]


@pytest.mark.parametrize("speed", list(MODES))
def test_snr_15_db(speed: str) -> None:
    rt60, drr = _hardest(speed)
    for seed in SEEDS:
        y, body, sr = _channel(speed, seed, rt60, drr, snr=15.0)
        assert _decodes(y, body, sr), f"seed {seed}"


@pytest.mark.parametrize("ppm", [-1000.0, 1000.0])
@pytest.mark.parametrize("speed", list(MODES))
def test_clock_offset(speed: str, ppm: float) -> None:
    rt60, drr = _hardest(speed)
    for seed in range(3):
        y, body, sr = _channel(speed, seed, rt60, drr, ppm=ppm)
        assert _decodes(y, body, sr), f"seed {seed}"


@pytest.mark.parametrize("speed", list(MODES))
def test_48k_capture_and_low_level(speed: str) -> None:
    rt60, drr = _hardest(speed)
    for seed in range(3):
        y, body, sr = _channel(speed, seed, rt60, drr, sr_out=48000, scale=0.05)
        assert _decodes(y, body, sr), f"seed {seed}"


@pytest.mark.parametrize("chunk", [7, 333, 4096, 10**7])
def test_any_chunking(chunk: int) -> None:
    body, frame = _frame("fast", 1)
    y = np.concatenate([np.zeros(5000), acoustic.modulate(frame, "fast"), np.zeros(5000)])
    y = y.astype(np.float32)
    assert _decodes(y, body, 44100, chunk=chunk)


def test_two_bursts_back_to_back() -> None:
    b1, f1 = _frame("fast", 1)
    b2, f2 = _frame("balanced", 2)
    gap = np.zeros(20000, dtype=np.float32)
    y = np.concatenate(
        [gap, acoustic.modulate(f1, "fast"), gap, acoustic.modulate(f2, "balanced"), gap]
    )
    demod = acoustic.Demod(44100)
    out: list[bytes] = []
    for i in range(0, y.size, 2048):
        out.extend(demod.feed(y[i : i + 2048]))
    out.extend(demod.flush())
    parsed = [framing.parse(o) for o in out]
    assert [f.payload for f in parsed if f] == [b1, b2]
    assert [f.mode for f in parsed if f] == [Mode.ACOUSTIC_FAST, Mode.ACOUSTIC_BALANCED]


def test_noise_only_yields_nothing() -> None:
    rng = np.random.default_rng(0)
    noise = (rng.standard_normal(44100 * 5) * 0.1).astype(np.float32)
    demod = acoustic.Demod(44100)
    out: list[bytes] = []
    for i in range(0, noise.size, 2048):
        out.extend(demod.feed(noise[i : i + 2048]))
    out.extend(demod.flush())
    assert out == []


def test_erasures_recover_lost_symbols() -> None:
    """Silencing several whole data symbols is within erasure+error capacity."""
    body, frame = _frame("balanced", 4)
    x = acoustic.modulate(frame, "balanced").copy()
    p = acoustic.PARAMS["balanced"]
    sr = 44100
    period, t_train, _ = acoustic._timeline(p)
    pre = len(acoustic._arpeggio(sr)) + round(acoustic.PRE_SILENCE_S * sr)
    first = pre + round((t_train + (acoustic.N_TRAIN + acoustic.N_HEADER) * period) * sr)
    for k in (3, 20, 41, 60, 77, 90, 110, 130):
        a = first + round(k * period * sr)
        x[a : a + round(p.ts * sr)] = 0.0
    assert _decodes(x, body, sr)


def test_robust_cpu_budget() -> None:
    y, body, sr = _channel("robust", 0, 0.3, 6.0)
    assert y.size / sr > 15.0
    t0 = time.process_time()
    assert _decodes(y, body, sr)
    assert time.process_time() - t0 < 2.0


def test_modes_ids_and_mapping() -> None:
    assert [int(m) for m in MODES.values()] == [5, 6, 7]
    assert mode_from("acoustic", "fast") is Mode.ACOUSTIC_FAST
    assert mode_from("acoustic", "robust") is Mode.ACOUSTIC_ROBUST
    assert mode_from("acoustic", "turbo") is Mode.ACOUSTIC_BALANCED


def test_gray_and_interleave_tables() -> None:
    gray = [acoustic._GRAY[v] for v in range(16)]
    assert sorted(gray) == list(range(16))
    assert all(bin(gray[i] ^ gray[i + 1]).count("1") == 1 for i in range(15))
    for m in (4, 8, 336, 664, 1000):
        idx = acoustic._slot_nibble_index(m)
        assert sorted(idx.tolist()) == list(range(m))


@pytest.mark.parametrize("speed", list(MODES))
def test_transmit_receive_single_burst(speed: str) -> None:
    mode = MODES[speed]
    body = payload_codec.encode(Payload(PayloadType.TEXT, "hello acoustic"))
    x = transmit(body, mode, PayloadType.TEXT)
    assert x.dtype == np.float32
    assert np.abs(x).max() <= 0.8 + 1e-6
    frame = receive(np.concatenate([np.zeros(4000, dtype=np.float32), x]))
    assert frame is not None
    assert frame.mode is mode and frame.payload == body


def test_cli_encode_acoustic(tmp_path: Path) -> None:
    from click.testing import CliRunner

    from baudspectrum.io import wav

    out = tmp_path / "a.wav"
    res = CliRunner().invoke(
        cli.main,
        ["encode", "hi there", "--type", "text", "--mode", "acoustic", "--speed", "fast",
         "--out", str(out), "--no-theme"],
    )  # fmt: skip
    assert res.exit_code == 0, res.output
    x, sr = wav.read(out)
    frame = receive(x, sr)
    assert frame is not None and frame.mode is Mode.ACOUSTIC_FAST


def test_listener_auto_routes_acoustic() -> None:
    import asyncio

    from baudspectrum.modem import agc, detect
    from baudspectrum.rx.listener import Event, _Listener

    class _Opener:
        def maybe_open(self, url: str) -> bool:
            return False

    body, frame = _frame("fast", 3)
    x = acoustic.modulate(frame, "fast")
    y = np.concatenate([np.zeros(20000), x, np.zeros(60000)]).astype(np.float32)
    events: list[Event] = []
    listener = _Listener(
        events.append,
        cast(Any, _Opener()),
        agc.AGC(sr=44100),
        detect.Detector(sr=44100),
        lambda mode: acoustic.Demod(44100),
        acoustic=acoustic.Demod(44100),
    )

    async def go() -> None:
        for i in range(0, y.size, 2048):
            await listener.process(y[i : i + 2048])
        await listener.finish()

    asyncio.run(go())
    texts = [e.data for e in events if e.kind == "text"]
    assert texts == [(PayloadType.TEXT, _text(3))]
    assert Event("mode", Mode.ACOUSTIC_FAST) in events

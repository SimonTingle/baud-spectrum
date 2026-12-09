"""Near-ultrasonic acoustic modes (18.5-21 kHz): hf room simulation, spectrum, clock, 48 kHz."""

from __future__ import annotations

import importlib.util
import random
import string
from pathlib import Path
from typing import Any, cast

import numpy as np
import pytest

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

MODES = {"ultra-fast": Mode.ACOUSTIC_ULTRA_FAST, "ultra-robust": Mode.ACOUSTIC_ULTRA_ROBUST}
ROOMS = {
    "ultra-fast": [(0.15, 15.0), (0.2, 10.0)],
    "ultra-robust": [(0.15, 15.0), (0.2, 10.0), (0.3, 6.0)],
}
SEEDS = range(5)
KINDS = ("text", "url")


def _payload(kind: str, seed: int) -> Payload:
    rng = random.Random(seed)
    if kind == "text":
        return Payload(
            PayloadType.TEXT, "".join(rng.choice(string.ascii_letters + " ") for _ in range(120))
        )
    tail = "".join(rng.choice(string.ascii_lowercase + string.digits) for _ in range(18))
    return Payload(PayloadType.URL, "https://example.com/p/" + tail)  # 40 characters


def _channel(
    speed: str,
    kind: str,
    seed: int,
    rt60: float,
    drr: float,
    snr: float = 20.0,
    ppm: float = 0.0,
    sr: int = 44100,
) -> tuple[np.ndarray, bytes]:
    pl = _payload(kind, seed)
    body = payload_codec.encode(pl)
    frame = framing.build(body, MODES[speed], pl.type)
    x = acoustic.modulate(frame, cast(Any, speed), sr)
    x = np.concatenate([np.zeros(8000), x, np.zeros(8000)]).astype(np.float32)
    y = room(x, rt60, drr, sr=sr, snr_db=snr, seed=seed, clock_ppm=ppm, hf=True)
    return y, body


def _decodes(y: np.ndarray, body: bytes, sr: int = 44100, chunk: int = 2048) -> bool:
    demod = acoustic.Demod(sr)
    out: list[bytes] = []
    for i in range(0, y.size, chunk):
        out.extend(demod.feed(y[i : i + chunk]))
    out.extend(demod.flush())
    return any((f := framing.parse(o)) is not None and f.payload == body for o in out)


_CASES = [
    pytest.param(sp, rt, drr, id=f"{sp}-rt{rt}-drr{drr:g}")
    for sp, cells in ROOMS.items()
    for rt, drr in cells
]


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize(("speed", "rt60", "drr"), _CASES)
def test_room_matrix_hf(speed: str, rt60: float, drr: float, kind: str) -> None:
    for seed in SEEDS:
        y, body = _channel(speed, kind, seed, rt60, drr)
        assert _decodes(y, body), f"seed {seed}"


@pytest.mark.parametrize("ppm", [-1000.0, 1000.0])
@pytest.mark.parametrize("speed", list(MODES))
def test_clock_offset(speed: str, ppm: float) -> None:
    rt60, drr = ROOMS[speed][-1]
    for seed in SEEDS:
        y, body = _channel(speed, "text" if seed % 2 else "url", seed, rt60, drr, ppm=ppm)
        assert _decodes(y, body), f"seed {seed}"


@pytest.mark.parametrize("speed", list(MODES))
def test_48k_native(speed: str) -> None:
    rt60, drr = ROOMS[speed][-1]
    for seed in SEEDS:
        y, body = _channel(speed, "text" if seed % 2 else "url", seed, rt60, drr, sr=48000)
        assert _decodes(y, body, 48000), f"seed {seed}"


@pytest.mark.parametrize("sr", [44100, 48000])
@pytest.mark.parametrize("speed", list(MODES))
def test_spectrum_stays_in_band(speed: str, sr: int) -> None:
    frame = framing.build(payload_codec.encode(_payload("text", 1)), MODES[speed], PayloadType.TEXT)
    x = acoustic.modulate(frame, cast(Any, speed), sr).astype(np.float64)
    power = np.abs(np.fft.rfft(x)) ** 2
    f = np.fft.rfftfreq(x.size, 1 / sr)
    inband = power[(f >= 18300) & (f <= 21200)].sum()
    below = power[f < 17000].sum()
    above = power[f > 21200].sum()
    assert 10 * np.log10(below / inband) < -40  # no audible clicks or preamble
    assert 10 * np.log10(above / inband) < -30  # anti-aliasing margin below Nyquist
    assert np.abs(x[: round(0.04 * sr)]).max() == 0.0  # no arpeggio
    assert np.abs(x).max() <= 0.8 + 1e-6


def test_params_fit_band() -> None:
    for speed in MODES:
        p = acoustic.PARAMS[speed]
        tones = acoustic.tone_freq(p)
        assert tones[0] >= 18500 and tones[-1] <= 21100
        assert p.df * p.win == pytest.approx(round(p.df * p.win))  # orthogonal over the window
        assert not p.arpeggio and p.ratio_search


def test_mode_ids_and_mapping() -> None:
    assert [int(m) for m in MODES.values()] == [8, 9]
    assert mode_from("acoustic", "ultra-fast") is Mode.ACOUSTIC_ULTRA_FAST
    assert mode_from("acoustic", "ultra-robust") is Mode.ACOUSTIC_ULTRA_ROBUST
    assert acoustic.speed_of(Mode.ACOUSTIC_ULTRA_ROBUST) == "ultra-robust"
    kinds = [p.chirp for p in acoustic.PARAMS.values()]
    assert len(set(kinds)) == len(kinds)  # every mode has its own sync chirp


def test_audible_and_ultra_never_confused() -> None:
    speeds = list(acoustic.PARAMS)
    for speed in speeds:
        mode = acoustic.PARAMS[speed].mode
        body = payload_codec.encode(Payload(PayloadType.TEXT, "who am i " + speed))
        frame = framing.build(body, mode, PayloadType.TEXT)
        x = acoustic.modulate(frame, cast(Any, speed))
        y = np.concatenate([np.zeros(6000), x, np.zeros(6000)]).astype(np.float32)
        demod = acoustic.Demod(44100)
        seen: list[Mode | None] = []
        out: list[bytes] = []
        for i in range(0, y.size, 2048):
            out.extend(demod.feed(y[i : i + 2048]))
            seen.append(demod.mode)
        out.extend(demod.flush())
        assert {m for m in seen if m is not None} == {mode}
        assert [framing.parse(o).mode for o in out if framing.parse(o)] == [mode]  # type: ignore[union-attr]


def test_hf_room_model() -> None:
    sr = 44100
    freqs = (1000, 18000, 20000, 21000)
    t = np.arange(sr) / sr
    x = sum(np.sin(2 * np.pi * f * t) for f in freqs).astype(np.float32)

    def levels(y: np.ndarray) -> dict[int, float]:
        spec = np.abs(np.fft.rfft(y[4000:40000] * np.hanning(36000)))
        bins = np.fft.rfftfreq(36000, 1 / sr)
        return {f: 20 * np.log10(spec[np.argmin(np.abs(bins - f))] + 1e-12) for f in freqs}

    a = levels(room(x, 0.01, 40.0, snr_db=90.0, hf=True))
    b = levels(room(x, 0.01, 40.0, snr_db=90.0))
    assert a[20000] - a[1000] == pytest.approx(-6.0, abs=1.5)
    assert a[21000] - a[1000] == pytest.approx(-12.0, abs=1.5)
    assert b[20000] - b[1000] < -30  # default model keeps its 9 kHz cutoff


@pytest.mark.parametrize("speed", list(MODES))
def test_transmit_receive_single_burst(speed: str) -> None:
    mode = MODES[speed]
    body = payload_codec.encode(Payload(PayloadType.TEXT, "hello ultrasonic"))
    x = transmit(body, mode, PayloadType.TEXT)
    frame = receive(np.concatenate([np.zeros(4000, dtype=np.float32), x]))
    assert frame is not None and frame.mode is mode and frame.payload == body


def test_cli_encode_ultra(tmp_path: Path) -> None:
    from click.testing import CliRunner

    from baudspectrum.io import wav

    out = tmp_path / "u.wav"
    res = CliRunner().invoke(
        cli.main,
        ["encode", "hi there", "--type", "text", "--mode", "acoustic", "--speed", "ultra-robust",
         "--out", str(out), "--no-theme"],
    )  # fmt: skip
    assert res.exit_code == 0, res.output
    x, sr = wav.read(out)
    frame = receive(x, sr)
    assert frame is not None and frame.mode is Mode.ACOUSTIC_ULTRA_ROBUST


@pytest.mark.parametrize("speed", list(MODES))
def test_listener_auto_routes_ultra(speed: str) -> None:
    import asyncio

    from baudspectrum.modem import agc, detect, ultrasonic
    from baudspectrum.rx.listener import Event, _Listener

    class _Opener:
        def maybe_open(self, url: str) -> bool:
            return False

    pl = _payload("text", 3)
    body = payload_codec.encode(pl)
    x = acoustic.modulate(framing.build(body, MODES[speed], pl.type), cast(Any, speed))
    y = np.concatenate([np.zeros(20000), x, np.zeros(60000)]).astype(np.float32)
    events: list[Event] = []
    listener = _Listener(
        events.append,
        cast(Any, _Opener()),
        agc.AGC(sr=44100),
        detect.Detector(sr=44100),
        lambda mode: ultrasonic.Demod(44100),  # what the real listener builds for the pilot guess
        acoustic=acoustic.Demod(44100),
    )

    async def go() -> None:
        for i in range(0, y.size, 2048):
            await listener.process(y[i : i + 2048])
        await listener.finish()

    asyncio.run(go())
    assert [e.data for e in events if e.kind == "text"] == [(PayloadType.TEXT, pl.text)]
    assert Event("mode", MODES[speed]) in events

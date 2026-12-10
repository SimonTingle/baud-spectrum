"""Microphone listener pipeline.

audio.stream -> AGC -> Detector (auto mode) -> Demod -> framing.parse ->
payload.decode -> (URL: Opener | other types: logged and emitted as 'text').

Modem and audio modules are imported inside :func:`run` so this module stays
importable without audio hardware or the modem package being complete.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, Protocol

import numpy as np

from baudspectrum.codec import blocks as block_codec
from baudspectrum.codec import fec, framing
from baudspectrum.codec import payload as payload_codec
from baudspectrum.codec.types import Mode, PayloadType
from baudspectrum.config import Config
from baudspectrum.rx.opener import Opener

if TYPE_CHECKING:
    from baudspectrum.modem.agc import AGC
    from baudspectrum.modem.detect import Detector

log = logging.getLogger("baudspectrum.rx.listener")

SR = 44100
BLOCKSIZE = 2048
LEVEL_BINS = 64
BURST_PAIR_WINDOW_S = 2.0  # second copy of a burst arrives this soon after the first
IDLE_SILENCE_S = 1.0  # auto mode returns to detection after this much silence
SILENCE_RMS = 1e-3
REPLAY_CHUNKS = 32  # ~1.5 s of audio replayed into a demodulator once detected

_SPECTRUM_MODES = (Mode.SPECTRUM_ROM, Mode.SPECTRUM_TURBO, Mode.SPECTRUM_HYPER)
_SPECTRUM_BY_SPEED = {
    "rom": Mode.SPECTRUM_ROM,
    "turbo": Mode.SPECTRUM_TURBO,
    "hyper": Mode.SPECTRUM_HYPER,
}
_ACOUSTIC_BY_SPEED = {
    "fast": Mode.ACOUSTIC_FAST,
    "balanced": Mode.ACOUSTIC_BALANCED,
    "robust": Mode.ACOUSTIC_ROBUST,
    "ultra-fast": Mode.ACOUSTIC_ULTRA_FAST,
    "ultra-robust": Mode.ACOUSTIC_ULTRA_ROBUST,
}
_ACOUSTIC_MODES = tuple(_ACOUSTIC_BY_SPEED.values())


@dataclass
class Event:
    kind: Literal["level", "mode", "bytes", "url", "text", "error"]
    # 'level' carries a LEVEL_BINS-length float32 log spectrum;
    # 'text' carries (PayloadType, str) for non-URL payloads, which are never opened.
    data: object


class _Demod(Protocol):
    def feed(self, chunk: np.ndarray) -> list[bytes]: ...

    def flush(self) -> list[bytes]: ...


class _ChirpDemod(_Demod, Protocol):
    @property
    def active(self) -> bool: ...

    @property
    def mode(self) -> Mode | None: ...


def _fixed_mode(cfg: Config) -> Mode | None:
    """Return the mode forced by ``cfg.mode``, or None for auto detection."""
    if cfg.mode == "auto":
        return None
    if cfg.mode == "spectrum":
        try:
            return _SPECTRUM_BY_SPEED[cfg.speed]
        except KeyError as exc:
            raise ValueError(f"unknown speed: {cfg.speed!r}") from exc
    if cfg.mode == "afsk":
        return Mode.AFSK
    if cfg.mode == "ultrasonic":
        return Mode.ULTRASONIC
    if cfg.mode == "acoustic":
        return _ACOUSTIC_BY_SPEED.get(cfg.speed, Mode.ACOUSTIC_BALANCED)
    raise ValueError(f"unknown listen mode: {cfg.mode!r}")


def _level(raw: np.ndarray) -> np.ndarray:
    """Log magnitude spectrum of one chunk, averaged into LEVEL_BINS bands (dB)."""
    n = raw.size
    if n == 0:
        return np.full(LEVEL_BINS, -200.0, dtype=np.float32)
    mag = np.abs(np.fft.rfft(raw * np.hanning(n)))
    bands = np.array_split(mag, LEVEL_BINS)
    means = np.array([b.mean() if b.size else 0.0 for b in bands], dtype=np.float64)
    return (20.0 * np.log10(means + 1e-10)).astype(np.float32)


def _rms(raw: np.ndarray) -> float:
    if raw.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(raw.astype(np.float64) ** 2)))


def _log_rejected(data: bytes) -> None:
    """Explain why a demodulated frame was discarded (for the log only)."""
    core = fec.recover(data)
    if core is None:
        log.warning("frame discarded: FEC could not recover it")
    elif len(core) >= 5 and core[:2] == b"BS":
        if framing.crc16(core[2:-2]) != int.from_bytes(core[-2:], "big"):
            log.warning("frame discarded: bad CRC")
        else:
            log.warning("frame discarded: unsupported frame")
    else:
        log.warning("frame discarded: bad magic")


class _Listener:
    def __init__(
        self,
        on_event: Callable[[Event], None],
        opener: Opener,
        gain: AGC,
        detector: Detector,
        make_demod: Callable[[Mode], _Demod],
        clock: Callable[[], float] = time.monotonic,
        acoustic: _ChirpDemod | None = None,
        budget: float | None = None,
        pass_seconds: block_codec.PassAirtime | None = None,
    ) -> None:
        self._emit = on_event
        self._opener = opener
        self._agc = gain
        self._detector = detector
        self._make_demod = make_demod
        self._clock = clock
        self._acoustic = acoustic  # chirp-sync acoustic demod running alongside the Detector
        self._acoustic_live = False
        self._demod: _Demod | None = None
        self._mode: Mode | None = None
        self._fixed = False
        self._replay: deque[np.ndarray] = deque(maxlen=REPLAY_CHUNKS)
        self._last_active = clock()
        self._last_msg: tuple[PayloadType, str] | None = None
        self._last_msg_t: float | None = None
        self._assembler = block_codec.Assembler(
            budget=budget, clock=clock, pass_seconds=pass_seconds
        )

    def start(self, mode: Mode, fixed: bool) -> None:
        self._demod = self._make_demod(mode)
        self._mode = mode
        self._fixed = fixed
        self._emit(Event("mode", mode))

    async def process(self, raw: np.ndarray) -> None:
        self._emit(Event("level", _level(raw)))
        now = self._clock()
        for ev in self._assembler.flush(now):
            await self._on_assembled(ev)
        if _rms(raw) > SILENCE_RMS:
            self._last_active = now
        x = self._agc.process(raw)

        frames: list[bytes] = []
        ac = self._acoustic
        if ac is not None and self._acoustic_searching():
            # Auto mode: the acoustic chirp search runs on every block; while a burst is
            # being received the pilot Detector is held off (its tones would false-trigger).
            frames = ac.feed(x)
            live = ac.active
            if live and not self._acoustic_live:
                self._emit(Event("mode", ac.mode))
            self._acoustic_live = live
            if live or frames:
                # The near-ultrasonic acoustic modes look like an 18-19.5 kHz pilot to the
                # Detector: a tentative ULTRASONIC guess gives way to the chirp-confirmed burst.
                self._demod = None
                self._detector.reset()
                self._replay.clear()
                for data in frames:
                    await self._handle(data)
                return
        if self._demod is None:
            self._replay.append(x)
            mode = self._detector.feed(x)
            if mode is None:
                return
            self.start(mode, fixed=False)
            self._detector.reset()
            assert self._demod is not None
            for chunk in self._replay:
                frames.extend(self._demod.feed(chunk))
            self._replay.clear()
        else:
            frames = self._demod.feed(x)

        for data in frames:
            await self._handle(data)

        if not self._fixed and self._demod is not None and now - self._last_active > IDLE_SILENCE_S:
            await self.finish()

    def _acoustic_searching(self) -> bool:
        """Acoustic search runs while idle or while only an ULTRASONIC guess is active."""
        return self._demod is None or (not self._fixed and self._mode is Mode.ULTRASONIC)

    async def finish(self) -> None:
        """Flush the demodulator and, in auto mode, return to detection."""
        if self._acoustic is not None and self._acoustic_searching():
            for data in self._acoustic.flush():
                await self._handle(data)
            self._acoustic_live = False
            if self._demod is None:
                return
        if self._demod is None:
            return
        frames = self._demod.flush()
        if not self._fixed:
            self._demod = None
            self._detector.reset()
            self._replay.clear()
        for data in frames:
            await self._handle(data)

    async def _handle(self, data: bytes) -> None:
        self._emit(Event("bytes", data))
        blk = block_codec.parse_block(data)
        if blk is not None:
            for ev in self._assembler.feed(blk):
                await self._on_assembled(ev)
            return
        frame = framing.parse(data)
        if frame is None:
            _log_rejected(data)
            return
        try:
            message = payload_codec.decode(frame.ptype, frame.payload)
        except ValueError as exc:
            log.warning("frame rejected: %s", exc)
            return

        # First copy of a burst pair wins; the identical second copy is ignored.
        now = self._clock()
        key = (message.type, message.text)
        if (
            key == self._last_msg
            and self._last_msg_t is not None
            and now - self._last_msg_t < BURST_PAIR_WINDOW_S
        ):
            log.debug("duplicate burst copy ignored")
            return
        self._last_msg, self._last_msg_t = key, now
        await self._deliver(message)

    async def _on_assembled(self, ev: block_codec.Event) -> None:
        """Handle an Assembler event: progress is logged; a complete message is delivered."""
        if ev.kind == "progress":
            if ev.complete:
                log.info("COMPLETE (CRC ok) · pass %d/%d", ev.pass_seen, ev.repeats)
            else:
                log.info(
                    "pass %d/%d · %d/%d bytes · %s",
                    ev.pass_seen,
                    ev.repeats,
                    ev.bytes_held,
                    ev.total,
                    ev.text,
                )
            return
        try:
            message = payload_codec.decode(ev.ptype, ev.payload)
        except ValueError as exc:
            log.warning("message rejected: %s", exc)
            return
        await self._deliver(message)

    async def _deliver(self, message: payload_codec.Payload) -> None:
        if message.type is not PayloadType.URL:
            # Never opened or acted on: only shown and logged.
            log.info("decoded %s payload (not opened): %s", message.type.name, message.text)
            self._emit(Event("text", (message.type, message.text)))
            return

        self._emit(Event("url", message.text))
        # Opener may block on the confirm dialog; keep the audio loop responsive.
        await asyncio.to_thread(self._opener.maybe_open, message.text)


async def run(
    cfg: Config,
    on_event: Callable[[Event], None],
    confirm: Callable[[str], bool],
) -> None:
    """Listen on the configured input device until the stream ends or is cancelled."""
    from baudspectrum.io import audio
    from baudspectrum.modem import acoustic, afsk, agc, detect, pass_airtime, spectrum, ultrasonic

    def make_demod(mode: Mode) -> _Demod:
        if mode in _SPECTRUM_MODES:
            return spectrum.Demod(SR)
        if mode in _ACOUSTIC_MODES:
            return acoustic.Demod(SR)
        if mode is Mode.AFSK:
            return afsk.Demod(SR)
        return ultrasonic.Demod(SR)

    fixed = _fixed_mode(cfg)
    listener = _Listener(
        on_event,
        Opener(cfg, confirm),
        agc.AGC(sr=SR),
        detect.Detector(sr=SR),
        make_demod,
        acoustic=acoustic.Demod(SR) if fixed is None else None,
        budget=cfg.budget_s,
        pass_seconds=pass_airtime,
    )
    try:
        if fixed is not None:
            listener.start(fixed, fixed=True)
        async for raw in audio.stream(device=cfg.device, sr=SR, blocksize=BLOCKSIZE):
            await listener.process(raw)
        await listener.finish()
    except Exception as exc:
        log.exception("listener failed")
        on_event(Event("error", str(exc)))
        raise

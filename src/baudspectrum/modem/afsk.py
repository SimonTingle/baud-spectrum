"""Bell 202 style AFSK modem plus the generic FSK engine shared with ``ultrasonic``."""

from __future__ import annotations

import numpy as np
from numpy.typing import NDArray

_AMPLITUDE = 0.8
_PILOT_S = 0.5
_TAIL_S = 0.1
_LOSS_S = 0.010  # loss of carrier longer than this ends the frame
_CARRIER_REL = 0.1  # carrier present while tone energy > this fraction of recent peak
_REF_TAU_S = 1.0  # decay time constant of the peak-energy reference
_PILOT_BITS_MIN = 16  # mark bits required before a start bit is trusted while hunting sync
SYNC = b"\x2d\xd4"

_WAIT, _BITS = 0, 1


def _uart_bits(data: bytes) -> list[int]:
    bits: list[int] = []
    for byte in data:
        bits.append(0)
        bits.extend((byte >> i) & 1 for i in range(8))
        bits.append(1)
    return bits


def fsk_modulate(
    frame: bytes,
    sr: int,
    mark: float,
    space: float,
    baud: float,
    sync: bytes = SYNC,
    pilot_s: float = _PILOT_S,
    tail_s: float = _TAIL_S,
) -> NDArray[np.float32]:
    """Phase-continuous FSK burst: mark pilot, sync bytes, frame bytes, mark tail."""
    bits = _uart_bits(sync + frame)
    sps = sr / baud
    edges = np.rint(np.arange(len(bits) + 1) * sps).astype(np.int64)
    counts = np.diff(edges)
    freqs = np.where(np.asarray(bits) == 1, mark, space).astype(np.float64)
    per_sample = np.concatenate(
        [
            np.full(round(pilot_s * sr), mark, dtype=np.float64),
            np.repeat(freqs, counts),
            np.full(round(tail_s * sr), mark, dtype=np.float64),
        ]
    )
    phase = 2.0 * np.pi * np.cumsum(per_sample) / sr
    return (_AMPLITUDE * np.sin(phase)).astype(np.float32)


class FSKDemod:
    """Streaming FSK/UART demodulator (quadrature tone correlators + start-edge clocking).

    Each tone is correlated over a one-bit sliding window; the sign of the energy
    difference gives soft symbols.  A start-bit transition (re)synchronises the bit
    clock for every byte.  A frame is the byte run after the sync bytes; it ends on
    loss of carrier (>= 10 ms), a framing error, or ``flush``.
    """

    def __init__(
        self,
        sr: int,
        mark: float,
        space: float,
        baud: float,
        sync: bytes = SYNC,
        clock_gain: float = 0.0,
    ) -> None:
        self.sr = sr
        self._clock_gain = clock_gain  # > 0: nudge the bit clock on in-byte transitions
        self._prev_mark = True
        self._sps = sr / baud
        self._win = max(2, round(self._sps))
        self._mark = mark
        self._space = space
        self._sync = sync
        self._loss_n = max(1, round(_LOSS_S * sr))
        self._decay = float(np.exp(-1.0 / (_REF_TAU_S * sr)))
        self._need_mark = _PILOT_BITS_MIN * self._sps
        self._n = 0  # global index of next sample
        self._tail_m = np.zeros(self._win - 1, dtype=np.complex128)
        self._tail_s = np.zeros(self._win - 1, dtype=np.complex128)
        self._ones = np.ones(self._win)
        self._ref = 0.0
        self._nocar = 0
        self._reset_frame()

    def _reset_frame(self) -> None:
        self._state = _WAIT
        self._mark_run = 0.0
        self._sync_pos = 0
        self._in_frame = False
        self._buf = bytearray()
        self._bit = 0
        self._acc = 0
        self._next_t = 0.0

    def _end(self, out: list[bytes]) -> None:
        if self._in_frame and self._buf:
            out.append(bytes(self._buf))
        self._reset_frame()

    def _correlate(
        self, x: NDArray[np.float64], f: float, tail: NDArray[np.complex128]
    ) -> tuple[NDArray[np.float64], NDArray[np.complex128]]:
        idx = self._n + np.arange(len(x), dtype=np.int64)
        cycles = (idx * (f / self.sr)) % 1.0
        mixed: NDArray[np.complex128] = (x * np.exp(-2j * np.pi * cycles)).astype(np.complex128)
        full: NDArray[np.complex128] = np.concatenate([tail, mixed])
        sums = np.convolve(full, self._ones, mode="valid")
        energy = (sums.real**2 + sums.imag**2).astype(np.float64)
        return energy, full[len(full) - (self._win - 1) :]

    def _metrics(self, x: NDArray[np.float64]) -> tuple[list[float], list[float]]:
        """Per-sample soft decision (``> 0`` is mark) and carrier energy for ``x``."""
        em, self._tail_m = self._correlate(x, self._mark, self._tail_m)
        es, self._tail_s = self._correlate(x, self._space, self._tail_s)
        return (em - es).tolist(), np.maximum(em, es).tolist()

    def feed(self, chunk: np.ndarray) -> list[bytes]:
        x = np.asarray(chunk, dtype=np.float64).ravel()
        out: list[bytes] = []
        if x.size == 0:
            return out
        d_list, e_list = self._metrics(x)
        self._n += x.size
        n = self._n - x.size
        sps = self._sps
        for d, e in zip(d_list, e_list, strict=True):
            ref = e if e > self._ref * self._decay else self._ref * self._decay
            self._ref = ref
            car = e > _CARRIER_REL * ref
            is_mark = d > 0.0
            if car:
                self._nocar = 0
            else:
                self._nocar += 1
                if self._nocar == self._loss_n:
                    self._end(out)
            if self._clock_gain and is_mark != self._prev_mark and self._state == _BITS:
                # A bit edge is expected half a bit before the next sample instant.
                err = n - (self._next_t - sps / 2.0)
                if -sps / 2.0 < err < sps / 2.0:
                    self._next_t += self._clock_gain * err
            self._prev_mark = is_mark
            if self._state == _WAIT:
                if not car:
                    self._mark_run = 0.0
                elif is_mark:
                    self._mark_run += 1.0
                else:
                    if self._sync_pos or self._in_frame or self._mark_run >= self._need_mark:
                        self._state = _BITS
                        self._bit = 0
                        self._acc = 0
                        self._next_t = n + sps / 2.0 - 1.0
                    self._mark_run = 0.0
            elif n >= self._next_t:
                self._next_t += sps
                ok = car
                if ok:
                    if self._bit == 0:
                        ok = not is_mark
                    elif self._bit <= 8:
                        self._acc |= int(is_mark) << (self._bit - 1)
                    else:
                        ok = is_mark
                if not ok:
                    self._end(out)
                elif self._bit < 9:
                    self._bit += 1
                else:
                    self._byte_done(self._acc)
            n += 1
        return out

    def _byte_done(self, byte: int) -> None:
        self._state = _WAIT
        self._mark_run = 0.0
        if self._in_frame:
            self._buf.append(byte)
        elif byte == self._sync[self._sync_pos]:
            self._sync_pos += 1
            if self._sync_pos == len(self._sync):
                self._in_frame = True
        else:
            self._sync_pos = 0

    def flush(self) -> list[bytes]:
        out: list[bytes] = []
        self._end(out)
        return out


AFSK_MARK = 1200.0
AFSK_SPACE = 2200.0
AFSK_BAUD = 1200.0


def modulate(frame: bytes, sr: int = 44100) -> NDArray[np.float32]:
    """Modulate ``frame`` as one AFSK (Bell 202) burst including pilot and tail."""
    return fsk_modulate(frame, sr, AFSK_MARK, AFSK_SPACE, AFSK_BAUD)


class Demod(FSKDemod):
    """Streaming AFSK demodulator."""

    def __init__(self, sr: int = 44100) -> None:
        super().__init__(sr, AFSK_MARK, AFSK_SPACE, AFSK_BAUD)

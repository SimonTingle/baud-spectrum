"""ZX Spectrum style pulse-width tape modem."""

from __future__ import annotations

from typing import Literal

import numpy as np
from scipy import signal

from baudspectrum.modem.agc import AGC

_TCLK = 3.5e6
_PILOT_T = 2168
_SYNC1_T = 667
_SYNC2_T = 735
_BIT0_T = 855
_BIT1_T = 1710
_END_T = 945
_PILOT_SECONDS = 0.5
_TAIL_SECONDS = 0.1
_AMP = 0.8
_SPEED = {"rom": 1, "turbo": 2, "hyper": 3}

_LOW_HZ = 100.0  # spec says 300; lower corner avoids droop-induced false crossings
_WIDE_HZ = 16000.0
_BAND_HZ = (4000.0, 8000.0, 12000.0)  # matched upper corners for rom/turbo/hyper
_HYST = 0.05
_SILENCE_S = 0.005
_MIN_PILOT = 200
_BAND_PULSES = 60


def modulate(
    frame: bytes,
    speed: Literal["rom", "turbo", "hyper"] = "turbo",
    sr: int = 44100,
) -> np.ndarray:
    """Return one burst (pilot, sync, data, end pulse, silence) as float32."""
    k = sr / _TCLK / _SPEED[speed]
    pilot = _PILOT_T * k
    n_pilot = max(1, round(_PILOT_SECONDS * sr / pilot))
    bits = np.unpackbits(np.frombuffer(frame, dtype=np.uint8))
    bit_len = np.where(bits == 1, _BIT1_T, _BIT0_T) * k
    halves = np.concatenate(
        [
            np.full(n_pilot, pilot),
            [_SYNC1_T * k, _SYNC2_T * k],
            np.repeat(bit_len, 2),
            [_END_T * k],
        ]
    )
    edges = np.cumsum(halves)
    idx = np.arange(int(np.ceil(edges[-1])))
    level = np.where(np.searchsorted(edges, idx, side="right") % 2 == 0, _AMP, -_AMP)
    wave = np.concatenate([level, np.zeros(round(_TAIL_SECONDS * sr))])
    sos = signal.butter(2, min(12000.0, 0.45 * sr), btype="low", fs=sr, output="sos")
    return np.asarray(signal.sosfilt(sos, wave), dtype=np.float32)


class Demod:
    """Streaming pulse-width demodulator emitting raw frame bytes."""

    def __init__(self, sr: int = 44100) -> None:
        self.sr = sr
        # Filter bank run in parallel so the matched band can be picked once the pilot
        # period reveals the speed (wide band until then).
        self._sos: list[np.ndarray] = []
        for hi in (_WIDE_HZ, *_BAND_HZ):
            hi = min(hi, 0.45 * sr)
            sos = signal.butter(4, [_LOW_HZ, hi], btype="bandpass", fs=sr, output="sos")
            self._sos.append(np.asarray(sos))
        self._zi = [np.zeros((s.shape[0], 2)) for s in self._sos]
        self._band = 0  # index into the bank; 0 = wide
        self._agc = AGC(sr=sr)
        self._sil = _SILENCE_S * sr
        self._prev = 0.0  # previous filtered sample
        self._hstate = 0  # hysteresis state (+1/-1/0)
        self._lastzc = 0.0
        self._pos = 0  # samples consumed
        self._last_t: float | None = None
        self._reset_pilot()

    def _reset_pilot(self) -> None:
        self._state = 0  # 0 pilot, 1 sync, 2 data
        self._count = 0
        self._mean = 0.0
        self._pend: float | None = None
        self._bits: list[int] = []
        self._ref0 = 0.0
        self._band = 0

    def _finish(self, out: list[bytes]) -> None:
        n = len(self._bits) // 8 * 8
        if n >= 32:
            out.append(np.packbits(np.array(self._bits[:n], dtype=np.uint8)).tobytes())
        self._reset_pilot()

    def _crossings(self, y: np.ndarray) -> np.ndarray:
        ext = np.concatenate([[self._prev], y])
        base = self._pos - 1
        s = np.where(ext > _HYST, 1, np.where(ext < -_HYST, -1, 0))
        s[0] = self._hstate
        pos = np.where(s != 0, np.arange(len(s)), -1)
        pos = np.maximum.accumulate(pos)
        filled = np.where(pos >= 0, s[np.maximum(pos, 0)], 0)
        trans = (
            np.nonzero((filled[1:] != filled[:-1]) & (filled[1:] != 0) & (filled[:-1] != 0))[0] + 1
        )
        # raw zero crossings with sub-sample interpolation
        a, b = ext[:-1], ext[1:]
        zc = np.nonzero((a > 0) != (b > 0))[0] + 1
        zt = base + zc - 1 + a[zc - 1] / (a[zc - 1] - b[zc - 1] + 1e-30)
        self._prev = float(ext[-1])
        self._hstate = int(filled[-1])
        if len(trans) == 0:
            if len(zt):
                self._lastzc = float(zt[-1])
            return np.empty(0)
        k = np.searchsorted(zc, trans, side="right") - 1
        times = np.where(k >= 0, zt[np.maximum(k, 0)] if len(zt) else 0.0, self._lastzc)
        if len(zt):
            self._lastzc = float(zt[-1])
        return np.asarray(times, dtype=np.float64)

    def feed(self, chunk: np.ndarray) -> list[bytes]:
        out: list[bytes] = []
        x = np.asarray(chunk, dtype=np.float64)
        if len(x) == 0:
            return out
        ys = []
        for i, sos in enumerate(self._sos):
            yi, self._zi[i] = signal.sosfilt(sos, x, zi=self._zi[i])
            ys.append(yi)
        y = ys[self._band]
        y = self._agc.process(y).astype(np.float64)
        times = self._crossings(y)
        self._pos += len(y)
        for t in times:
            self._pulse(float(t), out)
        if self._band == 0 and self._state == 0 and self._count >= _BAND_PULSES:
            self._select_band()
        if self._state == 2 and self._last_t is not None and self._pos - self._last_t > self._sil:
            self._finish(out)
        return out

    def _select_band(self) -> None:
        """Pick the matched filter from the measured pilot half-period."""
        speed = _PILOT_T / _TCLK * self.sr / self._mean  # 1, 2 or 3 for rom/turbo/hyper
        self._band = int(np.clip(np.round(speed), 1, 3))

    def _pulse(self, t: float, out: list[bytes]) -> None:
        last = self._last_t
        self._last_t = t
        if last is None:
            return
        d = t - last
        if d > self._sil:
            if self._state == 2:
                self._finish(out)
            self._reset_pilot()
            return
        if self._state == 0:
            if self._count == 0:
                self._mean, self._count = d, 1
            elif abs(d - self._mean) < 0.25 * self._mean:
                self._count += 1
                self._mean += (d - self._mean) / min(self._count, 64)
            elif self._count >= _MIN_PILOT and d < 0.55 * self._mean:
                self._state = 1
            else:
                self._mean, self._count = d, 1
        elif self._state == 1:
            self._state = 2
            self._ref0 = self._mean * _BIT0_T / _PILOT_T
        else:
            r = self._ref0
            if not 0.45 * r <= d <= 2.7 * r:
                self._finish(out)
                return
            if self._pend is None:
                self._pend = d
                return
            s = self._pend + d
            self._pend = None
            bit = 1 if s > 3.0 * r else 0
            self._bits.append(bit)
            self._ref0 = r + 0.05 * (s / (4.0 if bit else 2.0) - r)

    def flush(self) -> list[bytes]:
        out: list[bytes] = []
        if self._state == 2:
            self._finish(out)
        self._reset_pilot()
        self._last_t = None
        return out

"""Near-ultrasonic FSK modem (18 kHz mark / 19.5 kHz space, 600 baud).

The receiver is a frequency discriminator rather than fixed-frequency correlators:
tape wow moves 18 kHz by hundreds of Hz, far outside a one-bit correlator's bandwidth.
"""

from __future__ import annotations

import numpy as np
from numpy.typing import NDArray

from baudspectrum.modem.afsk import _CARRIER_REL, _REF_TAU_S, FSKDemod, fsk_modulate

MARK = 18000.0
SPACE = 19500.0
BAUD = 600.0

_BAND_HZ = 2200.0  # half-width of the baseband low-pass around the tone-pair centre
_TAPS = 41
_CLOCK_GAIN = 0.2  # fraction of each edge timing error fed back into the bit clock
_TRACK_REL = 0.5  # scale tracking only while energy exceeds this fraction of the peak
_SCALE_MIN, _SCALE_MAX = 0.96, 1.04  # keeps the tracker from locking onto the wrong tone
_TRACK_TAU_S = 0.015  # time constant of the speed-scale tracker


def modulate(frame: bytes, sr: int = 44100) -> NDArray[np.float32]:
    """Modulate ``frame`` as one ultrasonic burst including pilot and tail."""
    return fsk_modulate(frame, sr, MARK, SPACE, BAUD)


class Demod(FSKDemod):
    """Streaming ultrasonic demodulator.

    The band is mixed down around the tone-pair centre and low-passed; the
    instantaneous frequency (phase advance of the one-bit-averaged analytic signal) is
    sliced against the midpoint of the tone pair, scaled by a tracked speed factor so
    wow and tape speed error move the slicer with the tones.
    """

    def __init__(self, sr: int = 44100) -> None:
        super().__init__(sr, MARK, SPACE, BAUD, clock_gain=_CLOCK_GAIN)
        self._centre = 0.5 * (MARK + SPACE)
        k = np.arange(_TAPS) - (_TAPS - 1) / 2.0
        taps = np.sinc(2.0 * _BAND_HZ / sr * k) * np.hamming(_TAPS)
        self._lp = taps / taps.sum()
        self._zt = np.zeros(_TAPS - 1, dtype=np.complex128)
        self._pt = np.zeros(self._win, dtype=np.complex128)  # lag-product history
        self._et = np.zeros(self._win - 1)  # |z|^2 history
        self._last = 0j
        self._scale = 1.0
        self._peak = 0.0
        self._alpha = 1.0 / (_TRACK_TAU_S * sr)
        self._pdecay = float(np.exp(-1.0 / (_REF_TAU_S * sr)))

    def _metrics(self, x: NDArray[np.float64]) -> tuple[list[float], list[float]]:
        idx = self._n + np.arange(x.size, dtype=np.int64)
        cycles = (idx * (self._centre / self.sr)) % 1.0
        mixed = x * np.exp(-2j * np.pi * cycles)
        full = np.concatenate([self._zt, mixed])
        z = np.convolve(full, self._lp, mode="valid")
        self._zt = full[full.size - (_TAPS - 1) :]
        zz = np.concatenate([[self._last], z])
        self._last = z[-1]
        prod = zz[1:] * np.conj(zz[:-1])
        pfull = np.concatenate([self._pt, prod])
        sums = np.convolve(pfull, self._ones, mode="valid")[1:]
        self._pt = pfull[pfull.size - self._win :]
        freq = (np.angle(sums) * (self.sr / (2.0 * np.pi))).tolist()
        efull = np.concatenate([self._et, np.abs(z) ** 2])
        self._et = efull[efull.size - (self._win - 1) :]
        energy = np.convolve(efull, self._ones, mode="valid").tolist()
        d_out: list[float] = []
        a = self._scale
        peak = self._peak
        base = self._centre
        for f, e in zip(freq, energy, strict=True):
            peak = e if e > peak * self._pdecay else peak * self._pdecay
            f_abs = base + f
            mid = base * a
            d_out.append(mid - f_abs)
            if e > _TRACK_REL * peak:
                est = f_abs / (MARK if f_abs < mid else SPACE)
                a += self._alpha * (est - a)
                a = _SCALE_MIN if a < _SCALE_MIN else _SCALE_MAX if a > _SCALE_MAX else a
            elif e <= _CARRIER_REL * peak:
                a += self._alpha * (1.0 - a)  # no carrier: relax to nominal speed
        self._scale = a
        self._peak = peak
        return d_out, energy

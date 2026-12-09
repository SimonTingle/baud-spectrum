"""Pilot-tone based auto-detection of the transmission mode."""

from __future__ import annotations

import numpy as np

from baudspectrum.codec.types import Mode

_WINDOW_S = 0.3
_HOP_S = 0.05
_TOL = 0.04  # relative frequency tolerance (tape speed error / wow)
_MIN_RMS = 1e-3
_MIN_PEAK_FRACTION = 0.3  # share of spectral power within the peak region

_T_STATES_HZ = 3.5e6
_PILOT_HALF_T = 2168


def pilot_hz(factor: int) -> float:
    """Square-wave fundamental of the Spectrum pilot for speed ``factor`` (1, 2 or 3)."""
    return _T_STATES_HZ * factor / (2 * _PILOT_HALF_T)


_CANDIDATES: tuple[tuple[float, Mode], ...] = (
    (pilot_hz(1), Mode.SPECTRUM_ROM),
    (pilot_hz(2), Mode.SPECTRUM_TURBO),
    (pilot_hz(3), Mode.SPECTRUM_HYPER),
    (1200.0, Mode.AFSK),
    (18000.0, Mode.ULTRASONIC),
    (19500.0, Mode.ULTRASONIC),
)


class Detector:
    """Watches the incoming audio and reports the mode once a pilot tone is recognised."""

    def __init__(self, sr: int = 44100) -> None:
        self.sr = sr
        self._win = round(_WINDOW_S * sr)
        self._hop = round(_HOP_S * sr)
        self._hann = np.hanning(self._win)
        self._freqs = np.fft.rfftfreq(self._win, 1.0 / sr)
        self.reset()

    def reset(self) -> None:
        self._buf = np.zeros(0, dtype=np.float64)
        self._since = 0
        self._done = False

    def feed(self, chunk: np.ndarray) -> Mode | None:
        """Feed audio; returns the detected Mode once (then ``None`` until ``reset``)."""
        if self._done:
            return None
        x = np.asarray(chunk, dtype=np.float64).ravel()
        self._buf = np.concatenate([self._buf, x])[-self._win :]
        self._since += x.size
        if self._buf.size < self._win or self._since < self._hop:
            return None
        self._since = 0
        mode = self._classify(self._buf)
        if mode is not None:
            self._done = True
        return mode

    def _classify(self, x: np.ndarray) -> Mode | None:
        x = x - x.mean()
        if float(np.sqrt(np.mean(x * x))) < _MIN_RMS:
            return None
        power = np.abs(np.fft.rfft(x * self._hann)) ** 2
        power[self._freqs < 300.0] = 0.0
        peak = int(np.argmax(power))
        f = float(self._freqs[peak])
        total = float(power.sum())
        if total <= 0.0:
            return None
        near = np.abs(self._freqs - f) <= 0.04 * f
        if float(power[near].sum()) / total < _MIN_PEAK_FRACTION:
            return None
        for centre, mode in _CANDIDATES:
            if abs(f - centre) <= _TOL * centre:
                return mode
        return None

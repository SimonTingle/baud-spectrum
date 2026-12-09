"""Channel simulation: tape wow/flutter and white noise."""

from __future__ import annotations

import numpy as np

_HALF = 8  # half-width (taps) of the windowed-sinc interpolator


def _resample(y: np.ndarray, pos: np.ndarray) -> np.ndarray:
    """Band-limited interpolation of ``y`` at fractional sample positions ``pos``.

    Linear interpolation would attenuate near-Nyquist tones (18-20 kHz at 44.1 kHz)
    by up to 15 dB depending on the fractional offset, which is not a tape effect.
    """
    n = len(y)
    padded = np.concatenate([np.zeros(_HALF), y, np.zeros(_HALF + 1)])
    base = np.floor(pos).astype(np.int64)
    out = np.zeros(len(pos))
    for k in range(-_HALF + 1, _HALF + 1):
        j = base + k
        x = pos - j
        w = 0.5 + 0.5 * np.cos(np.pi * x / _HALF)
        out += padded[np.clip(j + _HALF, 0, n + 2 * _HALF)] * np.sinc(x) * w
    return out


def degrade(
    x: np.ndarray,
    snr_db: float = 40,
    wow_pct: float = 0,
    flutter_hz: float = 0.5,
    sr: int = 44100,
    seed: int = 0,
) -> np.ndarray:
    """Apply sinusoidal speed variation then add white noise at ``snr_db``.

    Playback speed is ``1 + wow_pct/100 * sin(2*pi*flutter_hz*t)`` (peak deviation
    ``wow_pct`` percent). SNR is measured against the mean power of the whole clip.
    Deterministic for a given ``seed``.
    """
    y = np.asarray(x, dtype=np.float64)
    n = len(y)
    if wow_pct and n:
        t = np.arange(n) / sr
        w = 2.0 * np.pi * flutter_hz
        tau = t + (wow_pct / 100.0) / w * (1.0 - np.cos(w * t))
        y = _resample(y, tau * sr)
    if np.isfinite(snr_db) and n:
        power = float(np.mean(y**2))
        sigma = np.sqrt(power / 10.0 ** (snr_db / 10.0))
        rng = np.random.default_rng(seed)
        y = y + rng.normal(0.0, sigma, n)
    return y.astype(np.float32)

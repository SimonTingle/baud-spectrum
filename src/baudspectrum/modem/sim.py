"""Channel simulation: tape wow/flutter and white noise."""

from __future__ import annotations

import numpy as np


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
        y = np.interp(tau * sr, np.arange(n), y)
    if np.isfinite(snr_db) and n:
        power = float(np.mean(y**2))
        sigma = np.sqrt(power / 10.0 ** (snr_db / 10.0))
        rng = np.random.default_rng(seed)
        y = y + rng.normal(0.0, sigma, n)
    return y.astype(np.float32)

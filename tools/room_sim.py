"""Speaker -> room -> microphone channel simulator for robustness testing."""

from __future__ import annotations

import numpy as np
from scipy import signal


def room(
    x: np.ndarray,
    rt60: float,
    drr_db: float,
    sr: int = 44100,
    snr_db: float = 40.0,
    seed: int = 0,
    clock_ppm: float = 0.0,
) -> np.ndarray:
    """Band-limit like a laptop speaker, convolve with an exponential-decay room IR, add noise."""
    rng = np.random.default_rng(seed)
    b, a = signal.butter(2, [250, 9000], btype="band", fs=sr)
    y = signal.lfilter(b, a, x)
    n = max(1, int(rt60 * sr))
    t = np.arange(n) / sr
    ir = rng.standard_normal(n) * np.exp(-6.9 * t / rt60)
    ir /= np.sqrt((ir**2).sum())
    ir *= 10 ** (-drr_db / 20)
    ir[0] += 1.0
    y = signal.fftconvolve(y, ir)[: len(x) + n // 4]
    if clock_ppm:
        y = signal.resample(y, int(len(y) * (1 + clock_ppm * 1e-6)))
    y = y / (np.abs(y).max() + 1e-12) * 0.5
    p = np.mean(y**2)
    y = y + rng.standard_normal(len(y)) * np.sqrt(p / 10 ** (snr_db / 10))
    return y.astype(np.float32)

"""Speaker -> room -> microphone channel simulator for robustness testing."""

from __future__ import annotations

import numpy as np
from scipy import signal

_HF_HZ = [0, 12000, 16000, 18000, 20000, 21000, 22050, 24000]
_HF_DB = [0, 0, -1.5, -3, -6, -12, -18, -30]


def _hf_rolloff(sr: int) -> np.ndarray:
    """Linear-phase FIR with the high-frequency speaker/mic roll-off."""
    freqs = [f for f in _HF_HZ if f < sr / 2] + [sr / 2]
    gain_db = list(np.interp(freqs, _HF_HZ, _HF_DB))
    h = signal.firwin2(255, freqs, 10 ** (np.array(gain_db) / 20), fs=sr)
    return np.asarray(h)


def room(
    x: np.ndarray,
    rt60: float,
    drr_db: float,
    sr: int = 44100,
    snr_db: float = 40.0,
    seed: int = 0,
    clock_ppm: float = 0.0,
    hf: bool = False,
) -> np.ndarray:
    """Band-limit like a laptop speaker, convolve with an exponential-decay room IR, add noise.

    ``hf=True`` models a speaker/mic that reaches the near-ultrasonic band instead of the
    9 kHz cutoff: 250 Hz high-pass, then a gentle roll-off of about -3 dB at 18 kHz, -6 dB
    at 20 kHz and -12 dB at 21 kHz.
    """
    rng = np.random.default_rng(seed)
    if hf:
        b, a = signal.butter(2, 250, btype="high", fs=sr)
        y = signal.lfilter(b, a, x)
        y = signal.lfilter(_hf_rolloff(sr), 1.0, y)
    else:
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

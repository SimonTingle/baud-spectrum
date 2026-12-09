"""WAV file I/O via soundfile.

Audio in this package is mono float32 at 44.1 kHz. ``write`` stores 16-bit PCM;
``read`` accepts any rate or channel count and returns mono 44.1 kHz float32.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import numpy.typing as npt
import soundfile as sf
from scipy.signal import resample_poly

SAMPLE_RATE = 44100


def write(path: str | Path, x: npt.NDArray[np.float32], sr: int = SAMPLE_RATE) -> None:
    """Write mono float32 samples in [-1, 1] as 16-bit PCM WAV (out-of-range is clipped)."""
    data = np.clip(np.asarray(x, dtype=np.float32), -1.0, 1.0)
    sf.write(str(path), data, sr, subtype="PCM_16")


def read(path: str | Path) -> tuple[npt.NDArray[np.float32], int]:
    """Read a WAV file as mono float32 resampled to 44.1 kHz. Returns (samples, 44100)."""
    data, sr = sf.read(str(path), dtype="float32", always_2d=True)
    mono = np.asarray(data.mean(axis=1, dtype=np.float32), dtype=np.float32)
    return resample(mono, sr, SAMPLE_RATE), SAMPLE_RATE


def resample(
    x: npt.NDArray[np.float32], sr_in: int, sr_out: int = SAMPLE_RATE
) -> npt.NDArray[np.float32]:
    """Polyphase-resample a mono signal from ``sr_in`` to ``sr_out``."""
    samples = np.asarray(x, dtype=np.float32)
    if sr_in == sr_out:
        return samples
    g = math.gcd(sr_in, sr_out)
    out = resample_poly(samples.astype(np.float64), sr_out // g, sr_in // g)
    return np.asarray(out, dtype=np.float32)

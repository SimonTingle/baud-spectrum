"""Short audible cue (880 Hz, 80 ms) played when a link is opened."""

from __future__ import annotations

import numpy as np

SAMPLE_RATE = 44100
FREQ_HZ = 880.0
DURATION_S = 0.080
AMPLITUDE = 0.3


def _tone() -> np.ndarray:
    t = np.arange(int(SAMPLE_RATE * DURATION_S), dtype=np.float64) / SAMPLE_RATE
    return (AMPLITUDE * np.sin(2.0 * np.pi * FREQ_HZ * t)).astype(np.float32)


def beep() -> None:
    """Play the cue; silently do nothing if audio output is unavailable."""
    try:
        from baudspectrum.io import audio  # lazy: sounddevice needs PortAudio

        audio.play(_tone(), sr=SAMPLE_RATE)
    except Exception:
        return

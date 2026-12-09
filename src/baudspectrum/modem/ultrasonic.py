"""Near-ultrasonic FSK modem (18 kHz mark / 19.5 kHz space, 600 baud)."""

from __future__ import annotations

import numpy as np
from numpy.typing import NDArray

from baudspectrum.modem.afsk import FSKDemod, fsk_modulate

MARK = 18000.0
SPACE = 19500.0
BAUD = 600.0


def modulate(frame: bytes, sr: int = 44100) -> NDArray[np.float32]:
    """Modulate ``frame`` as one ultrasonic burst including pilot and tail."""
    return fsk_modulate(frame, sr, MARK, SPACE, BAUD)


class Demod(FSKDemod):
    """Streaming ultrasonic demodulator."""

    def __init__(self, sr: int = 44100) -> None:
        super().__init__(sr, MARK, SPACE, BAUD)

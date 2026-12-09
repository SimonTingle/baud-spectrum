"""Block-wise automatic gain control."""

from __future__ import annotations

import math

import numpy as np

_BLOCK = 32
_FLOOR = 1e-3


class AGC:
    """Peak-following AGC with separate attack and release time constants (seconds).

    The gain never lets a block exceed ``target`` peak: the envelope used for the
    gain is ``max(smoothed_envelope, block_peak)``.
    """

    def __init__(
        self,
        target: float = 0.5,
        attack: float = 0.01,
        release: float = 0.5,
        sr: int = 44100,
    ) -> None:
        self.target = target
        self.attack = attack
        self.release = release
        self.sr = sr
        self._env = 0.0

    def reset(self) -> None:
        self._env = 0.0

    def process(self, chunk: np.ndarray) -> np.ndarray:
        x = np.asarray(chunk, dtype=np.float64)
        n = len(x)
        if n == 0:
            return x.astype(np.float32)
        nb = -(-n // _BLOCK)
        pad = nb * _BLOCK - n
        peaks = np.abs(np.pad(x, (0, pad))).reshape(nb, _BLOCK).max(axis=1)
        gains = np.empty(nb)
        env = self._env
        a_att = 1.0 - math.exp(-_BLOCK / (max(self.attack, 1e-6) * self.sr))
        a_rel = 1.0 - math.exp(-_BLOCK / (max(self.release, 1e-6) * self.sr))
        target = self.target
        for i in range(nb):
            p = float(peaks[i])
            env += (p - env) * (a_att if p > env else a_rel)
            eff = max(env, p, _FLOOR)
            gains[i] = target / eff
        self._env = env
        return (x * np.repeat(gains, _BLOCK)[:n]).astype(np.float32)

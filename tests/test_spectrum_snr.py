"""Spectrum ROM/TURBO/HYPER must decode reliably at 12 dB SNR, with and without wow."""

from __future__ import annotations

import pytest

from baudspectrum.codec import prefix
from baudspectrum.codec.types import Mode
from baudspectrum.modem import encode_url, receive
from baudspectrum.modem import sim as channel

URL = "https://www.example.com/some/path/to/a/long/article-on-tape-modems.html?id=1234567890&ref=newsletter"
MODES = [Mode.SPECTRUM_ROM, Mode.SPECTRUM_TURBO, Mode.SPECTRUM_HYPER]


@pytest.mark.parametrize("mode", MODES, ids=lambda m: m.name)
@pytest.mark.parametrize("wow", [0, 1])
def test_decodes_at_12db(mode: Mode, wow: int) -> None:
    x = encode_url(URL, mode)
    failed = []
    for seed in range(10):
        frame = receive(channel.degrade(x, snr_db=12, wow_pct=wow, seed=seed))
        if frame is None or frame.mode != mode or prefix.decode(frame.payload) != URL:
            failed.append(seed)
    assert not failed, f"seeds failed: {failed}"

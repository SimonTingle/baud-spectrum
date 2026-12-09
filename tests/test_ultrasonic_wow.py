"""Ultrasonic mode must decode through tape wow at moderate SNR."""

from __future__ import annotations

import pytest

from baudspectrum.codec.types import Mode
from baudspectrum.modem import encode_url, receive
from baudspectrum.modem import sim as channel

URL = "https://example.com/some/path?id=1234"


@pytest.mark.parametrize(("snr", "wow"), [(40, 0.1), (20, 0.1), (20, 1.0)])
def test_ultrasonic_decodes_under_wow(snr: int, wow: float) -> None:
    x = encode_url(URL, Mode.ULTRASONIC)
    for seed in range(5):
        assert receive(channel.degrade(x, snr_db=snr, wow_pct=wow, seed=seed)) is not None

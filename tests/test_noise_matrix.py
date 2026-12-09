"""Round trip through a noisy, wow-affected tape channel for every modulation mode."""

from __future__ import annotations

import pytest

from baudspectrum.codec import prefix
from baudspectrum.codec.types import Mode
from baudspectrum.modem import encode_url, receive
from baudspectrum.modem import sim as channel

URL = "https://www.example.com/some/path/to/a/long/article-on-tape-modems.html?id=1234567890&ref=newsletter"

MODES = [
    Mode.SPECTRUM_ROM,
    Mode.SPECTRUM_TURBO,
    Mode.SPECTRUM_HYPER,
    Mode.AFSK,
    Mode.ULTRASONIC,
]
SNRS = [30, 20, 14]
WOWS = [0, 1, 3]

# Combinations known not to decode with the current demodulators (filled in after a run).
KNOWN_FAILURES: set[tuple[Mode, int, int]] = set()


def _cases() -> list[object]:
    cases: list[object] = []
    for mode in MODES:
        for snr in SNRS:
            for wow in WOWS:
                marks = []
                if (mode, snr, wow) in KNOWN_FAILURES:
                    marks.append(
                        pytest.mark.xfail(strict=False, reason="demod limit at this SNR/wow")
                    )
                cases.append(
                    pytest.param(mode, snr, wow, id=f"{mode.name}-snr{snr}-wow{wow}", marks=marks)
                )
    return cases


def test_url_is_about_100_chars() -> None:
    assert 90 <= len(URL) <= 110
    assert len(prefix.encode(URL)) <= 255


@pytest.mark.parametrize(("mode", "snr", "wow"), _cases())
def test_encode_degrade_receive(mode: Mode, snr: int, wow: int) -> None:
    x = encode_url(URL, mode)
    noisy = channel.degrade(x, snr_db=snr, wow_pct=wow, seed=snr * 10 + wow)
    frame = receive(noisy)
    assert frame is not None, "no frame decoded"
    assert frame.mode == mode
    assert prefix.decode(frame.payload) == URL

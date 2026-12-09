import random
import string

import pytest

from baudspectrum.codec import prefix


def test_greedy_longest_match_prefers_youtube_over_https() -> None:
    data = prefix.encode("https://www.youtube.com/watch?v=abc")
    assert data == bytes([0x80, 0x8E]) + b"abc"


def test_dot_com_slash_beats_dot_com() -> None:
    assert prefix.encode("http://example.com/") == bytes([0x83]) + b"example" + bytes([0x84])
    assert prefix.encode("http://example.com") == bytes([0x83]) + b"example" + bytes([0x85])


def test_co_uk_and_utm_codes() -> None:
    assert prefix.encode("https://a.co.uk/x?utm_source=") == (
        bytes([0x81]) + b"a" + bytes([0x8A]) + b"x" + bytes([0x91])
    )


def test_printable_ascii_kept_verbatim() -> None:
    text = "hello world!"
    assert prefix.encode(text) == text.encode()


def test_round_trip_random_printable() -> None:
    rng = random.Random(1234)
    alphabet = string.printable.replace("\t\n\r\x0b\x0c", "") + "https://www." + ".com/"
    for _ in range(200):
        text = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 120)))
        assert prefix.decode(prefix.encode(text)) == text


def test_round_trip_max_length_url() -> None:
    url = "https://example.com/" + "a" * (256 - len("https://example.com/"))
    assert len(url) == 256
    assert prefix.decode(prefix.encode(url)) == url


def test_decode_unknown_high_byte_raises() -> None:
    with pytest.raises(ValueError):
        prefix.decode(bytes([0x92]))


def test_encode_rejects_non_ascii() -> None:
    with pytest.raises(ValueError):
        prefix.encode("https://例.com")

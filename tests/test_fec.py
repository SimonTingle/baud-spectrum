import random

from baudspectrum.codec import fec


def _corrupt(data: bytes, positions: list[int], rng: random.Random) -> bytes:
    out = bytearray(data)
    for pos in positions:
        out[pos] ^= rng.randint(1, 255)
    return bytes(out)


def test_round_trip_clean() -> None:
    msg = bytes(range(40))
    assert fec.recover(fec.protect(msg)) == msg


def test_round_trip_multi_chunk() -> None:
    msg = bytes(random.Random(0).randrange(256) for _ in range(600))
    assert fec.recover(fec.protect(msg)) == msg


def test_recovers_up_to_16_corrupted_bytes() -> None:
    rng = random.Random(42)
    msg = bytes(rng.randrange(256) for _ in range(60))
    coded = fec.protect(msg)
    for trial in range(100):
        count = rng.randint(1, 16)
        positions = rng.sample(range(len(coded)), count)
        assert fec.recover(_corrupt(coded, positions, rng)) == msg, trial


def test_recovers_16_errors_in_each_chunk() -> None:
    rng = random.Random(7)
    msg = bytes(rng.randrange(256) for _ in range(400))
    coded = fec.protect(msg)
    # Two RS codewords: the first 255 bytes and the remainder.
    positions = rng.sample(range(0, 255), 16) + rng.sample(range(255, len(coded)), 16)
    assert fec.recover(_corrupt(coded, positions, rng)) == msg


def test_uncorrectable_returns_none_or_not_original() -> None:
    rng = random.Random(3)
    msg = bytes(rng.randrange(256) for _ in range(40))
    coded = fec.protect(msg)
    # 40 errors in a 72-byte codeword exceed the 16-error correction capacity.
    result = fec.recover(_corrupt(coded, rng.sample(range(len(coded)), 40), rng))
    assert result is None or result != msg

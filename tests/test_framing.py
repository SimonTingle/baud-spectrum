import pytest

from baudspectrum.codec import fec, framing
from baudspectrum.codec.types import Frame, Mode

PAYLOAD = b"https://example.com/"


def test_crc16_check_value() -> None:
    # CRC-16/CCITT-FALSE standard check value.
    assert framing.crc16(b"123456789") == 0x29B1


@pytest.mark.parametrize("mode", list(Mode))
def test_round_trip_all_modes(mode: Mode) -> None:
    data = framing.build(PAYLOAD, mode)
    assert framing.parse(data) == Frame(mode=mode, payload=PAYLOAD)


def test_round_trip_empty_and_max_payload() -> None:
    assert framing.parse(framing.build(b"", Mode.AFSK)) == Frame(Mode.AFSK, b"")
    big = bytes(range(255))
    assert framing.parse(framing.build(big, Mode.ULTRASONIC)) == Frame(Mode.ULTRASONIC, big)


def test_build_rejects_oversize_payload() -> None:
    with pytest.raises(ValueError):
        framing.build(b"x" * 256, Mode.SPECTRUM_ROM)


def test_round_trip_survives_light_corruption() -> None:
    data = bytearray(framing.build(PAYLOAD, Mode.SPECTRUM_TURBO))
    for pos in (0, 5, 10, 20):
        data[pos] ^= 0xFF
    assert framing.parse(bytes(data)) == Frame(Mode.SPECTRUM_TURBO, PAYLOAD)


def test_bad_crc_returns_none() -> None:
    core = bytearray(framing.MAGIC + bytes([0x11, len(PAYLOAD)]) + PAYLOAD + b"\x00\x00")
    # Valid RS protection, but the CRC is wrong, so parse must reject it.
    assert framing.parse(fec.protect(bytes(core))) is None


def test_flipped_payload_byte_fails_crc() -> None:
    core = bytearray(framing.build(PAYLOAD, Mode.AFSK))
    # Recover, tamper with payload, re-protect: FEC passes but CRC must fail.
    plain = fec.recover(bytes(core))
    assert plain is not None
    tampered = bytearray(plain)
    tampered[4] ^= 0x01
    assert framing.parse(fec.protect(bytes(tampered))) is None


def test_wrong_magic_returns_none() -> None:
    good = framing.build(PAYLOAD, Mode.AFSK)
    plain = bytearray(fec.recover(good) or b"")
    plain[0] = ord("X")
    assert framing.parse(fec.protect(bytes(plain))) is None


def test_unknown_mode_returns_none() -> None:
    plain = bytearray(fec.recover(framing.build(PAYLOAD, Mode.AFSK)) or b"")
    plain[2] = 0x17  # version 1, mode 7 (undefined)
    assert framing.parse(fec.protect(bytes(plain))) is None


def test_unrecoverable_input_returns_none() -> None:
    assert framing.parse(b"\x00" * 10) is None

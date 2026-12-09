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
    # v2 caps URL payloads at 256 bytes (previously 255 under v1).
    with pytest.raises(ValueError):
        framing.build(b"x" * 257, Mode.SPECTRUM_ROM)
    assert framing.parse(framing.build(b"x" * 256, Mode.SPECTRUM_ROM)) is not None


def test_non_url_payload_limit_is_1024() -> None:
    big = bytes(range(32, 127)) * 8
    big = (big * 2)[:1024]
    assert framing.parse(framing.build(big, Mode.SPECTRUM_TURBO, 1)) == Frame(
        Mode.SPECTRUM_TURBO, big, 1
    )
    with pytest.raises(ValueError):
        framing.build(b"x" * 1025, Mode.SPECTRUM_TURBO, 1)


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


def _v1_core(payload: bytes, mode: Mode) -> bytes:
    """Hand-built v1 frame: MAGIC | VERMODE(v1) | LEN(1) | PAYLOAD | CRC16."""
    body = bytes([(1 << 4) | int(mode), len(payload)]) + payload
    return fec.protect(framing.MAGIC + body + framing.crc16(body).to_bytes(2, "big"))


@pytest.mark.parametrize("mode", list(Mode))
def test_v1_frame_still_parses(mode: Mode) -> None:
    assert framing.parse(_v1_core(PAYLOAD, mode)) == Frame(mode, PAYLOAD, 0)
    full = bytes(range(255))
    assert framing.parse(_v1_core(full, mode)) == Frame(mode, full, 0)


def test_v2_header_layout() -> None:
    plain = fec.recover(framing.build(b"abc", Mode.AFSK, 2))
    assert plain is not None
    assert plain[:2] == framing.MAGIC
    assert plain[2] == (2 << 4) | int(Mode.AFSK)
    assert plain[3] == 2  # TYPE
    assert plain[4:6] == (3).to_bytes(2, "big")  # LEN, big-endian 16-bit
    assert plain[6:9] == b"abc"
    assert plain[9:11] == framing.crc16(plain[2:9]).to_bytes(2, "big")


def test_unknown_payload_type_rejected() -> None:
    with pytest.raises(ValueError):
        framing.build(PAYLOAD, Mode.AFSK, 9)
    body = bytes([(2 << 4) | int(Mode.AFSK), 9]) + len(PAYLOAD).to_bytes(2, "big") + PAYLOAD
    core = framing.MAGIC + body + framing.crc16(body).to_bytes(2, "big")
    assert framing.parse(fec.protect(core)) is None


def test_unknown_version_rejected() -> None:
    plain = bytearray(fec.recover(framing.build(PAYLOAD, Mode.AFSK)) or b"")
    plain[2] = (3 << 4) | int(Mode.AFSK)
    assert framing.parse(fec.protect(bytes(plain))) is None


def test_v2_round_trip_keeps_type() -> None:
    data = framing.build(b"WIFI:T:nopass;S:x;P:;;", Mode.SPECTRUM_HYPER, 2)
    assert framing.parse(data) == Frame(Mode.SPECTRUM_HYPER, b"WIFI:T:nopass;S:x;P:;;", 2)

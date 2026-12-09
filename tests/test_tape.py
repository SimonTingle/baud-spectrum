import struct
from functools import reduce
from pathlib import Path
from typing import Any

import pytest

from baudspectrum.io import tape

DATA = bytes([0x01, 0x80, 0xAB, 0x00, 0xFF])


def _parse_tzx(blob: bytes) -> dict[str, Any]:
    """Parse a TZX file holding exactly one 0x11 block; return its fields."""
    assert blob[:8] == b"ZXTape!\x1a"
    assert blob[8] == 1 and blob[9] == 20
    assert blob[10] == 0x11
    pilot, sync1, sync2, zero, one, pilot_count, used_bits, pause = struct.unpack_from(
        "<HHHHHHBH", blob, 11
    )
    data_len = int.from_bytes(blob[26:29], "little")
    data = blob[29:]
    assert len(data) == data_len
    return {
        "pilot": pilot,
        "sync1": sync1,
        "sync2": sync2,
        "zero": zero,
        "one": one,
        "pilot_count": pilot_count,
        "used_bits": used_bits,
        "pause": pause,
        "data": data,
    }


def test_tap_block_layout_and_checksum() -> None:
    blob = tape.tap_block(DATA)
    length = struct.unpack_from("<H", blob, 0)[0]
    assert length == len(DATA) + 2  # flag + data + checksum
    assert len(blob) == 2 + length
    assert blob[2] == 0xFF
    assert blob[3:-1] == DATA
    expected = reduce(lambda a, b: a ^ b, bytes([0xFF]) + DATA, 0)
    assert blob[-1] == expected


def test_tap_checksum_of_zero_check_is_valid() -> None:
    # XOR over flag + data + checksum must be zero for a valid block.
    blob = tape.tap_block(b"\x12\x34")
    assert reduce(lambda a, b: a ^ b, blob[2:], 0) == 0


def test_tap_export_writes_file(tmp_path: Path) -> None:
    path = tmp_path / "x.tap"
    tape.export(DATA, "tap", path)
    assert path.read_bytes() == tape.tap_block(DATA)


def test_tap_rejects_oversize() -> None:
    with pytest.raises(ValueError):
        tape.tap_block(b"x" * 0xFFFF)


def test_tzx_header_and_rom_block_fields() -> None:
    fields = _parse_tzx(tape.tzx_file(DATA, "rom"))
    assert fields["pilot"] == 2168
    assert fields["sync1"] == 667
    assert fields["sync2"] == 735
    assert fields["zero"] == 855
    assert fields["one"] == 1710
    assert fields["pilot_count"] == 807  # 0.5 s of 2168 T half-pulses at 3.5 MHz
    assert fields["used_bits"] == 8
    assert fields["pause"] == 100
    assert fields["data"] == DATA


def test_tzx_turbo_scales_timings() -> None:
    fields = _parse_tzx(tape.tzx_file(DATA, "turbo"))
    assert fields["pilot"] == 1084
    assert fields["zero"] == 428  # round(427.5), ties to even
    assert fields["one"] == 855
    assert fields["pilot_count"] == round(0.5 * 3_500_000 / 1084)
    assert fields["data"] == DATA


def test_tzx_hyper_pilot_duration_fixed() -> None:
    fields = _parse_tzx(tape.tzx_file(DATA, "hyper"))
    duration = fields["pilot_count"] * fields["pilot"] / 3_500_000
    assert duration == pytest.approx(0.5, rel=0.01)


def test_tzx_export_writes_file(tmp_path: Path) -> None:
    path = tmp_path / "x.tzx"
    tape.export(DATA, "tzx", path, speed="rom")
    assert path.read_bytes() == tape.tzx_file(DATA, "rom")


def test_cdt_identical_to_tzx(tmp_path: Path) -> None:
    tzx = tmp_path / "a.tzx"
    cdt = tmp_path / "a.cdt"
    tape.export(DATA, "tzx", tzx, speed="turbo")
    tape.export(DATA, "cdt", cdt, speed="turbo")
    assert tzx.read_bytes() == cdt.read_bytes()


def test_unknown_format_and_speed_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        tape.export(DATA, "wav", tmp_path / "x")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        tape.turbo_block(DATA, "warp")  # type: ignore[arg-type]

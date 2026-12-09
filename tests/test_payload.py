"""Protocol v2 payload types: codec, framing, modem round trips and listener routing."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from baudspectrum import modem
from baudspectrum.codec import fec, framing, prefix
from baudspectrum.codec import payload as pc
from baudspectrum.codec.payload import Payload
from baudspectrum.codec.types import Frame, Mode, PayloadType
from baudspectrum.modem import spectrum
from baudspectrum.rx.listener import Event, _Listener

URL = "https://example.org/index.html?x=1"
TEXT = "Hello, Spectrum!\nline two\tTabbed ünïcode"
WIFI = "WIFI:T:WPA;S:Home Net;P:hunter2;;"
VCARD = (
    "BEGIN:VCARD\nVERSION:3.0\nFN:Ada Lovelace\nTEL;TYPE=CELL:+44 20 7946 0000\n"
    "EMAIL:ada@example.com\nORG:Analytical Engines\nNOTE:Hi\nEND:VCARD"
)
SAMPLES: dict[PayloadType, str] = {
    PayloadType.URL: URL,
    PayloadType.TEXT: TEXT,
    PayloadType.WIFI: WIFI,
    PayloadType.VCARD: VCARD,
}


def _v1_core(payload: bytes, mode: Mode) -> bytes:
    body = bytes([(1 << 4) | int(mode), len(payload)]) + payload
    return fec.protect(framing.MAGIC + body + framing.crc16(body).to_bytes(2, "big"))


@pytest.mark.parametrize("ptype", list(PayloadType))
def test_framing_round_trip_each_type(ptype: PayloadType) -> None:
    message = Payload(ptype, SAMPLES[ptype])
    body = pc.encode(message)
    frame = framing.parse(framing.build(body, Mode.SPECTRUM_ROM, ptype))
    assert frame == Frame(Mode.SPECTRUM_ROM, body, int(ptype))
    assert frame is not None
    assert pc.decode(frame.ptype, frame.payload) == message


@pytest.mark.parametrize("ptype", list(PayloadType))
def test_modem_round_trip_each_type_turbo(ptype: PayloadType) -> None:
    message = Payload(ptype, SAMPLES[ptype])
    audio = modem.transmit(pc.encode(message), Mode.SPECTRUM_TURBO, ptype)
    frame = modem.receive(audio)
    assert frame is not None
    assert frame.mode is Mode.SPECTRUM_TURBO
    assert pc.decode(frame.ptype, frame.payload) == message


def test_text_1024_bytes_round_trip_turbo() -> None:
    text = ("abcdefghij0123456789" * 52)[:1024]
    assert len(text.encode("utf-8")) == 1024
    audio = modem.transmit(pc.encode(Payload(PayloadType.TEXT, text)), Mode.SPECTRUM_TURBO, 1)
    frame = modem.receive(audio)
    assert frame is not None
    assert pc.decode(frame.ptype, frame.payload) == Payload(PayloadType.TEXT, text)


def test_text_length_is_limited_in_bytes() -> None:
    assert len(pc.encode(Payload(PayloadType.TEXT, "é" * 512))) == 1024
    with pytest.raises(ValueError):
        pc.encode(Payload(PayloadType.TEXT, "é" * 513))
    with pytest.raises(ValueError):
        pc.decode(PayloadType.TEXT, b"x" * 1025)


def test_text_strips_control_characters_but_keeps_newline_and_tab() -> None:
    raw = "a\x00b\x07c\r\nd\te\x7f"
    assert pc.decode(PayloadType.TEXT, pc.encode(Payload(PayloadType.TEXT, raw))).text == (
        "abc\nd\te"
    )


def test_text_decode_rejects_control_characters() -> None:
    with pytest.raises(ValueError):
        pc.decode(PayloadType.TEXT, b"a\x01b")


def test_v1_frame_still_parses_and_decodes_as_url() -> None:
    payload = prefix.encode(URL)
    for mode in Mode:
        frame = framing.parse(_v1_core(payload, mode))
        assert frame == Frame(mode, payload, 0)
        assert pc.decode(frame.ptype, frame.payload) == Payload(PayloadType.URL, URL)


def test_v1_frame_through_modem_receive() -> None:
    audio = spectrum.modulate(_v1_core(prefix.encode(URL), Mode.SPECTRUM_TURBO), "turbo")
    frame = modem.receive(audio)
    assert frame is not None
    assert pc.decode(frame.ptype, frame.payload).text == URL


@pytest.mark.parametrize(
    "text",
    [
        "WIFI:T:WPA;S:x;P:y",  # missing terminator
        "WIFI:T:ROT13;S:x;P:y;;",  # unknown auth
        "WIFI:T:WPA;P:y;S:x;;",  # wrong field order
        "WIFI:T:WPA;S:;P:y;;",  # empty SSID
        "WIFI:T:WPA;S:x;P:;;",  # password required for WPA
        "WIFI:T:WPA;S:a;b;P:y;;",  # unescaped ';' creates an extra field
        "WIFI:T:WPA;S:a\\qb;P:y;;",  # invalid escape
        "WIFI:T:WPA;S:" + "x" * 33 + ";P:y;;",  # SSID over 32 bytes
        "WIFI:T:WPA;S:x;P:y;;;",  # trailing field
    ],
)
def test_bad_wifi_rejected(text: str) -> None:
    with pytest.raises(ValueError):
        pc.encode(Payload(PayloadType.WIFI, text))
    with pytest.raises(ValueError):
        pc.decode(PayloadType.WIFI, text.encode("utf-8"))


def test_wifi_escaped_separators_accepted() -> None:
    text = "WIFI:T:WPA;S:a\\;b\\,c;P:p\\\\w;;"
    assert pc.decode(PayloadType.WIFI, text.encode()).text == text
    assert pc.decode(PayloadType.WIFI, b"WIFI:T:nopass;S:guest;P:;;").text == (
        "WIFI:T:nopass;S:guest;P:;;"
    )


@pytest.mark.parametrize(
    "text",
    [
        "FN:No header\nEND:VCARD",  # missing BEGIN
        "BEGIN:VCARD\nVERSION:2.1\nFN:x\nEND:VCARD",  # wrong version
        "BEGIN:VCARD\nVERSION:3.0\nFN:x",  # missing END
        "BEGIN:VCARD\nVERSION:3.0\nN:Lovelace;Ada\nEND:VCARD",  # N not allowed (no FN)
        "BEGIN:VCARD\nVERSION:3.0\nFN:x\nADR:;;Street\nEND:VCARD",  # ADR not allowed
        "BEGIN:VCARD\nVERSION:3.0\nFN:x\nPHOTO:data\nEND:VCARD",  # PHOTO not allowed
        "BEGIN:VCARD\nVERSION:3.0\nFN:x\nfn:lower\nEND:VCARD",  # lowercase property
        "BEGIN:VCARD\nVERSION:3.0\nTEL:+441234\nEND:VCARD",  # FN required
        "BEGIN:VCARD\nVERSION:3.0\nFN:x\nEND:VCARD\nTEL:1",  # content after END
    ],
)
def test_bad_vcard_rejected(text: str) -> None:
    with pytest.raises(ValueError):
        pc.encode(Payload(PayloadType.VCARD, text))
    with pytest.raises(ValueError):
        pc.decode(PayloadType.VCARD, text.encode("utf-8"))


def test_unknown_payload_type_rejected() -> None:
    with pytest.raises(ValueError):
        pc.decode(7, b"x")


def test_url_payload_validated_on_decode() -> None:
    with pytest.raises(ValueError):
        pc.decode(PayloadType.URL, prefix.encode("javascript:alert(1)"))
    with pytest.raises(ValueError):
        pc.encode(Payload(PayloadType.URL, "ftp://example.com/"))


@pytest.mark.parametrize("mode", [Mode.SPECTRUM_TURBO, Mode.AFSK])
def test_encode_url_still_works(mode: Mode) -> None:
    frame = modem.receive(modem.encode_url(URL, mode))
    assert frame is not None
    assert frame.ptype == PayloadType.URL
    assert pc.decode(frame.ptype, frame.payload).text == URL


class _FakeOpener:
    def __init__(self) -> None:
        self.opened: list[str] = []

    def maybe_open(self, url: str) -> bool:
        self.opened.append(url)
        return True


def _listener(events: list[Event], opener: _FakeOpener) -> _Listener:
    # Only the frame handling path is exercised; the audio components are unused here.
    no_audio: Any = None
    return _Listener(events.append, opener, no_audio, no_audio, no_audio, clock=lambda: 0.0)  # type: ignore[arg-type]


@pytest.mark.parametrize("ptype", [PayloadType.TEXT, PayloadType.WIFI, PayloadType.VCARD])
def test_listener_emits_text_and_never_opens_non_url(ptype: PayloadType) -> None:
    events: list[Event] = []
    opener = _FakeOpener()
    data = framing.build(pc.encode(Payload(ptype, SAMPLES[ptype])), Mode.AFSK, ptype)
    asyncio.run(_listener(events, opener)._handle(data))
    assert Event("text", (ptype, SAMPLES[ptype])) in events
    assert not any(e.kind == "url" for e in events)
    assert opener.opened == []


def test_listener_opens_url_and_ignores_second_copy() -> None:
    events: list[Event] = []
    opener = _FakeOpener()
    data = framing.build(pc.encode(Payload(PayloadType.URL, URL)), Mode.AFSK, 0)
    listener = _listener(events, opener)
    asyncio.run(listener._handle(data))
    asyncio.run(listener._handle(data))  # identical second burst copy
    assert opener.opened == [URL]
    assert [e.kind for e in events if e.kind == "url"] == ["url"]


def test_listener_rejects_malformed_text_payload() -> None:
    events: list[Event] = []
    opener = _FakeOpener()
    data = framing.build(b"WIFI:T:bogus", Mode.AFSK, PayloadType.WIFI)
    asyncio.run(_listener(events, opener)._handle(data))
    assert not any(e.kind == "text" for e in events)
    assert opener.opened == []


def test_cli_encode_type_wifi_round_trip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from click.testing import CliRunner

    from baudspectrum import cli
    from baudspectrum.io import wav

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    out = tmp_path / "wifi.wav"
    result = CliRunner().invoke(
        cli.main, ["encode", "--type", "wifi", WIFI, "--out", str(out), "--mode", "spectrum"]
    )
    assert result.exit_code == 0, result.output
    samples, sr = wav.read(out)
    frame = modem.receive(samples, sr)
    assert frame is not None
    assert pc.decode(frame.ptype, frame.payload) == Payload(PayloadType.WIFI, WIFI)


def test_cli_encode_type_rejects_bad_vcard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from click.testing import CliRunner

    from baudspectrum import cli

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    out = tmp_path / "bad.wav"
    result = CliRunner().invoke(
        cli.main, ["encode", "--type", "vcard", "BEGIN:VCARD", "--out", str(out)]
    )
    assert result.exit_code != 0
    assert not out.exists()

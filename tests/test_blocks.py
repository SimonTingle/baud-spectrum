"""Protocol v3 multi-pass blocks: block codec, assembler, modem round trip and listener routing."""

from __future__ import annotations

import asyncio
import importlib.util
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from baudspectrum import modem
from baudspectrum.codec import fec, framing
from baudspectrum.codec import payload as payload_codec
from baudspectrum.codec.blocks import (
    Assembler,
    Block,
    Event,
    build_blocks,
    message_budget,
    parse_block,
)
from baudspectrum.codec.payload import Payload
from baudspectrum.codec.types import Mode, PayloadType
from baudspectrum.modem import SAMPLE_RATE, receive_blocks, transmit_blocks
from baudspectrum.rx.listener import Event as ListenerEvent
from baudspectrum.rx.listener import _Listener

_spec = importlib.util.spec_from_file_location(
    "room_sim", Path(__file__).resolve().parents[1] / "tools" / "room_sim.py"
)
assert _spec is not None and _spec.loader is not None
_room_sim = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_room_sim)
room: Any = _room_sim.room

MSGID = 7
TEXT = PayloadType.TEXT


class FakeClock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


def _payload(n: int) -> bytes:
    return ("".join(chr(ord("a") + i % 26) for i in range(n))).encode()


def _core(block: bytes) -> bytes:
    core = fec.recover(block)
    assert core is not None
    return core


def _messages(events: list[Event]) -> list[Event]:
    return [e for e in events if e.kind == "message"]


def test_build_and_parse_roundtrip() -> None:
    payload = _payload(70)  # 32 + 32 + 6
    frames = build_blocks(payload, TEXT, Mode.ACOUSTIC_BALANCED, MSGID, 3)
    assert len(frames) == 3
    parsed = [parse_block(f) for f in frames]
    assert all(isinstance(p, Block) for p in parsed)
    blks = [p for p in parsed if p is not None]
    assert [b.idx for b in blks] == [0, 1, 2]
    assert {b.cnt for b in blks} == {3}
    assert {b.totlen for b in blks} == {70}
    assert {b.msgid for b in blks} == {MSGID}
    assert {b.repeats for b in blks} == {3}
    assert {b.msgcrc for b in blks} == {framing.crc16(payload)}
    assert {b.mode for b in blks} == {Mode.ACOUSTIC_BALANCED}
    assert [len(b.data) for b in blks] == [32, 32, 6]
    assert b"".join(b.data for b in blks) == payload


def test_build_rejects_bad_input() -> None:
    with pytest.raises(ValueError):
        build_blocks(b"", TEXT, Mode.ACOUSTIC_FAST, MSGID, 3)
    with pytest.raises(ValueError):
        build_blocks(b"x" * 1025, TEXT, Mode.ACOUSTIC_FAST, MSGID, 3)
    with pytest.raises(ValueError):
        build_blocks(b"x" * 257, PayloadType.URL, Mode.ACOUSTIC_FAST, MSGID, 3)
    with pytest.raises(ValueError):
        build_blocks(b"x", TEXT, Mode.ACOUSTIC_FAST, 256, 3)


def test_bad_crc_block_is_discarded() -> None:
    frame = build_blocks(_payload(40), TEXT, Mode.ACOUSTIC_FAST, MSGID, 3)[0]
    core = bytearray(_core(frame))
    core[13] ^= 0x01  # flip a data byte; FEC re-protects it so only the block CRC can catch it
    assert parse_block(fec.protect(bytes(core))) is None
    assert parse_block(frame) is not None


def test_v1_and_v2_frames_are_not_blocks() -> None:
    v2 = framing.build(b"https://example.org/", Mode.SPECTRUM_TURBO, PayloadType.URL)
    assert parse_block(v2) is None
    frame = framing.parse(v2)
    assert frame is not None and frame.payload == b"https://example.org/"

    body = bytes([(1 << 4) | int(Mode.AFSK), len(b"abc")]) + b"abc"
    v1 = fec.protect(b"BS" + body + framing.crc16(body).to_bytes(2, "big"))
    parsed_v1 = framing.parse(v1)
    assert parsed_v1 is not None
    assert parsed_v1.payload == b"abc"
    assert parsed_v1.ptype == 0
    assert parse_block(v1) is None


def test_duplicate_block_ignored() -> None:
    clock = FakeClock()
    frames = build_blocks(_payload(40), TEXT, Mode.ACOUSTIC_FAST, MSGID, 3)
    asm = Assembler(clock=clock)
    first = asm.feed(parse_block(frames[0]))  # type: ignore[arg-type]
    again = asm.feed(parse_block(frames[0]))  # type: ignore[arg-type]
    assert first[-1].bytes_held == 32
    assert again[-1].bytes_held == 32
    assert again[-1].pass_seen == 2  # a repeat still counts as a reception for pass counting
    assert not _messages(first + again)


def test_out_of_order_completion_emits_once() -> None:
    clock = FakeClock()
    payload = _payload(70)
    blks = [parse_block(f) for f in build_blocks(payload, TEXT, Mode.ACOUSTIC_FAST, MSGID, 3)]
    asm = Assembler(clock=clock)
    events: list[Event] = []
    for blk in reversed(blks):
        assert blk is not None
        events += asm.feed(blk)
    msgs = _messages(events)
    assert len(msgs) == 1
    assert msgs[0].payload == payload
    assert msgs[0].ptype == int(TEXT)
    complete = [e for e in events if e.kind == "progress" and e.complete]
    assert len(complete) == 1 and complete[0].text == payload.decode()
    # Later passes of the same message do not emit it again.
    for blk in blks:
        assert blk is not None
        assert not _messages(asm.feed(blk))


def test_gaps_render_as_underscores() -> None:
    clock = FakeClock()
    payload = b"A" * 32 + b"B" * 32 + b"C" * 10
    blks = [parse_block(f) for f in build_blocks(payload, TEXT, Mode.ACOUSTIC_FAST, MSGID, 3)]
    asm = Assembler(clock=clock)
    (event,) = asm.feed(blks[1])  # type: ignore[arg-type]
    assert event.kind == "progress" and not event.complete
    assert event.text == "_" * 32 + "B" * 32 + "_" * 10
    assert event.bytes_held == 32 and event.total == 74


def test_invalid_utf8_renders_as_underscores() -> None:
    clock = FakeClock()
    # 37 bytes: block 0 ends with the lead byte of "é" (C3); its continuation (A9) is in
    # block 1. Block 1 = A9 FF FE 'o' 'k'.
    payload = b"a" * 31 + b"\xc3" + b"\xa9\xff\xfe" + b"ok"
    blks = [parse_block(f) for f in build_blocks(payload, TEXT, Mode.ACOUSTIC_FAST, MSGID, 3)]
    assert len(blks) == 2
    asm = Assembler(clock=clock)
    (partial,) = asm.feed(blks[0])  # type: ignore[arg-type]
    assert partial.text == "a" * 31 + "_" * 6  # lone lead byte and five missing bytes
    done = asm.feed(blks[1])  # type: ignore[arg-type]
    # Joined, C3 A9 is a valid "é"; the FF and FE bytes are not and become "_".
    assert done[0].complete and done[0].text == "a" * 31 + "é" + "__" + "ok"
    assert [e.payload for e in _messages(done)] == [payload]


def test_timeout_emits_partial_then_abandons() -> None:
    clock = FakeClock()
    payload = _payload(70)
    blks = [parse_block(f) for f in build_blocks(payload, TEXT, Mode.ACOUSTIC_FAST, MSGID, 3)]
    asm = Assembler(clock=clock)  # no pass airtime: the 30 s minimum budget applies
    asm.feed(blks[0])  # type: ignore[arg-type]
    clock.t = 5.0
    assert asm.flush() == []
    clock.t = 30.0
    (final,) = asm.flush()
    assert final.kind == "progress" and not final.complete
    assert final.text == payload[:32].decode() + "_" * 38
    assert final.bytes_held == 32 and final.total == 70
    assert asm.flush() == []  # abandoned: nothing more is emitted for it
    # A late block starts from scratch and cannot complete the abandoned message alone.
    assert _messages(asm.feed(blks[2])) == []  # type: ignore[arg-type]


def test_listener_routes_blocks_and_opens_only_complete_url() -> None:
    class Opener:
        def __init__(self) -> None:
            self.opened: list[str] = []

        def maybe_open(self, url: str) -> bool:
            self.opened.append(url)
            return True

    url = "https://example.org/" + "p" * 60
    body = payload_codec.encode(Payload(PayloadType.URL, url))
    frames = build_blocks(body, PayloadType.URL, Mode.ACOUSTIC_BALANCED, MSGID, 3)
    assert len(frames) >= 2
    events: list[ListenerEvent] = []
    opener = Opener()
    no_audio: Any = None
    listener = _Listener(
        events.append,
        opener,  # type: ignore[arg-type]
        no_audio,
        no_audio,
        no_audio,
        clock=lambda: 0.0,
        budget=60.0,
    )
    for frame in reversed(frames[1:]):
        asyncio.run(listener._handle(frame))
    assert opener.opened == []  # incomplete: shown as progress only, never opened
    asyncio.run(listener._handle(frames[0]))
    assert opener.opened == [url]
    assert [e.kind for e in events if e.kind == "url"] == ["url"]


@pytest.mark.parametrize("seed", range(5))
def test_lost_block_recovered_on_second_pass_acoustic(seed: int) -> None:
    mode = Mode.ACOUSTIC_BALANCED
    payload = _payload(50)  # two blocks: 32 + 18
    msgid = seed * 37 % 256
    x = transmit_blocks(payload, mode, TEXT, repeats=2, msgid=msgid)
    # Lose block 0 of pass 1: silence over its burst (pass 1 starts with block 0).
    block0 = build_blocks(payload, TEXT, mode, msgid, 2)[0]
    first_burst = len(modem._modulate(block0, mode, SAMPLE_RATE))
    lead = 8000
    x = np.concatenate([np.zeros(lead), x, np.zeros(lead)]).astype(np.float32)
    x[lead : lead + first_burst] = 0.0
    y = room(x, 0.2, 10.0, sr=SAMPLE_RATE, snr_db=40.0, seed=seed)

    received = receive_blocks(y, SAMPLE_RATE)
    assert received, "no v3 blocks decoded"
    clock = FakeClock()
    asm = Assembler(budget=60.0, clock=clock)
    events: list[Event] = []
    for blk in received:
        events += asm.feed(blk)
    msgs = _messages(events)
    assert len(msgs) == 1
    assert msgs[0].payload == payload
    progress = [e for e in events if e.kind == "progress"]
    assert progress[0].text.startswith("_" * 32), "pass 1 block 0 should have been missing"
    assert progress[-1].complete


def test_transmit_blocks_repeats_and_gaps() -> None:
    payload = _payload(40)  # two blocks
    x1 = transmit_blocks(payload, Mode.ACOUSTIC_FAST, TEXT, repeats=1, msgid=1)
    x3 = transmit_blocks(payload, Mode.ACOUSTIC_FAST, TEXT, repeats=3, msgid=1)
    assert x3.size == 3 * x1.size + 2 * round(0.5 * SAMPLE_RATE)
    with pytest.raises(ValueError):
        transmit_blocks(payload, Mode.ACOUSTIC_FAST, TEXT, repeats=0)


def test_receive_returns_complete_v3_message() -> None:
    url = "https://example.org/fill"
    x = transmit_blocks(
        payload_codec.encode(Payload(PayloadType.URL, url)),
        Mode.SPECTRUM_TURBO,
        PayloadType.URL,
        repeats=2,
        msgid=99,
    )
    frame = modem.receive(x, SAMPLE_RATE)
    assert frame is not None
    assert frame.ptype == int(PayloadType.URL)
    assert frame.mode is Mode.SPECTRUM_TURBO


def test_header_repeats_roundtrip() -> None:
    payload = _payload(70)
    for reps in range(1, 9):
        frames = build_blocks(payload, TEXT, Mode.ACOUSTIC_FAST, MSGID, reps)
        blks = [parse_block(f) for f in frames]
        assert all(b is not None and b.repeats == reps for b in blks)
        assert _core(frames[0])[7] == reps  # REPEATS byte sits right after CNT
    for bad in (0, 9):
        with pytest.raises(ValueError):
            build_blocks(payload, TEXT, Mode.ACOUSTIC_FAST, MSGID, bad)


def test_budget_formula() -> None:
    assert message_budget(1, 1.0) == 30.0  # minimum
    assert message_budget(3, 10.0) == pytest.approx(44.0)  # 1.3 * 3 * 10 + 5
    assert message_budget(8, 20.0) == pytest.approx(213.0)  # 1.3 * 8 * 20 + 5


def test_budget_is_per_message_from_header() -> None:
    payload = _payload(70)
    blks = [parse_block(f) for f in build_blocks(payload, TEXT, Mode.ACOUSTIC_FAST, MSGID, 3)]
    clock = FakeClock()
    asm = Assembler(clock=clock, pass_seconds=lambda _m, _c, _t: 10.0)
    asm.feed(blks[0])  # type: ignore[arg-type]
    clock.t = 43.0
    assert asm.flush() == []
    clock.t = 44.0  # 1.3 * REPEATS(3) * pass(10 s) + 5 s
    assert len(asm.flush()) == 1


def test_manual_budget_is_a_floor() -> None:
    blks = [parse_block(f) for f in build_blocks(_payload(70), TEXT, Mode.ACOUSTIC_FAST, MSGID, 3)]
    clock = FakeClock()
    asm = Assembler(budget=100.0, clock=clock, pass_seconds=lambda _m, _c, _t: 10.0)
    asm.feed(blks[0])  # type: ignore[arg-type]
    clock.t = 60.0  # the header budget (44 s) is smaller, so the floor of 100 s applies
    assert asm.flush() == []
    clock.t = 100.0
    assert len(asm.flush()) == 1


def test_pass_airtime_is_exact() -> None:
    payload = _payload(70)
    mode = Mode.ACOUSTIC_BALANCED
    frames = build_blocks(payload, TEXT, mode, MSGID, 3)
    audio = sum(len(modem._modulate(f, mode, SAMPLE_RATE)) for f in frames)
    expected = audio / SAMPLE_RATE + 2 * modem.BLOCK_GAP_S
    assert modem.pass_airtime(mode, 3, 70) == pytest.approx(expected)


def test_auto_repeats_short_url_and_260_char_text() -> None:
    url = payload_codec.encode(Payload(PayloadType.URL, "https://example.org/fill"))
    assert modem.auto_repeats(Mode.SPECTRUM_TURBO, len(url)) == 8
    assert modem.auto_repeats(Mode.ACOUSTIC_BALANCED, len(url)) == 8
    text = payload_codec.encode(Payload(TEXT, "abcdefghij" * 26))
    assert len(text) == 260
    assert modem.auto_repeats(Mode.ACOUSTIC_BALANCED, len(text)) == 3  # pass ~31.6 s


def test_transmit_blocks_auto_matches_explicit_repeats() -> None:
    payload = _payload(40)
    auto = modem.auto_repeats(Mode.ACOUSTIC_FAST, len(payload))
    x_auto = transmit_blocks(payload, Mode.ACOUSTIC_FAST, TEXT, msgid=1)
    x_explicit = transmit_blocks(payload, Mode.ACOUSTIC_FAST, TEXT, repeats=auto, msgid=1)
    assert np.array_equal(x_auto, x_explicit)
    with pytest.raises(ValueError):
        transmit_blocks(payload, Mode.ACOUSTIC_FAST, TEXT, repeats=9)

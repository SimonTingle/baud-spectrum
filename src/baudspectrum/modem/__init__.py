"""Top-level modem API: URL payload -> burst audio, and audio -> decoded frame.

Every Spectrum/AFSK/ultrasonic transmission is the same frame sent twice (each copy with
its own pilot) with 0.2 s of silence in between; acoustic modes send a single burst.
:func:`transmit_blocks` sends a v3 multi-pass message: every block is one burst, the
blocks are sent in order, and the whole sequence repeats with 0.5 s silence between passes.
:func:`receive` works offline on a full recording and returns a v1/v2 frame or a complete
v3 message; :func:`receive_blocks` returns the raw v3 blocks for an :class:`Assembler`.
"""

from __future__ import annotations

import math
import secrets
from functools import cache
from typing import Literal, Protocol

import numpy as np
from numpy.typing import NDArray

from baudspectrum.codec import blocks as block_codec
from baudspectrum.codec import framing, prefix
from baudspectrum.codec.types import Frame, Mode, PayloadType
from baudspectrum.modem import acoustic, afsk, detect, spectrum, ultrasonic
from baudspectrum.rx import security

SAMPLE_RATE = 44100
GAP_S = 0.2
BLOCK_GAP_S = 0.2  # silence between blocks within a pass
PASS_GAP_S = 0.5  # silence between passes of a v3 message
_BLOCK = 2048

_SPEED: dict[Mode, Literal["rom", "turbo", "hyper"]] = {
    Mode.SPECTRUM_ROM: "rom",
    Mode.SPECTRUM_TURBO: "turbo",
    Mode.SPECTRUM_HYPER: "hyper",
}


class _Demod(Protocol):
    def feed(self, chunk: NDArray[np.float32]) -> list[bytes]: ...

    def flush(self) -> list[bytes]: ...


def mode_from(cfg_mode: str, speed: str) -> Mode:
    """Map the configured mode name and spectrum speed to a :class:`Mode`.

    ``cfg_mode`` is ``afsk``, ``ultrasonic``, ``acoustic`` (``speed`` ``fast``, ``balanced``,
    ``robust``, ``ultra-fast`` or ``ultra-robust``; a Spectrum speed name selects
    ``balanced``) or anything else
    (``spectrum``/``auto``), which selects the Spectrum modem at ``speed`` (``rom``,
    ``turbo`` or ``hyper``).
    """
    name = cfg_mode.lower()
    if name == "acoustic":
        by_acoustic = {
            "fast": Mode.ACOUSTIC_FAST,
            "balanced": Mode.ACOUSTIC_BALANCED,
            "robust": Mode.ACOUSTIC_ROBUST,
            "ultra-fast": Mode.ACOUSTIC_ULTRA_FAST,
            "ultra-robust": Mode.ACOUSTIC_ULTRA_ROBUST,
        }
        return by_acoustic.get(speed.lower(), Mode.ACOUSTIC_BALANCED)
    if name == "afsk":
        return Mode.AFSK
    if name == "ultrasonic":
        return Mode.ULTRASONIC
    by_speed = {
        "rom": Mode.SPECTRUM_ROM,
        "turbo": Mode.SPECTRUM_TURBO,
        "hyper": Mode.SPECTRUM_HYPER,
    }
    try:
        return by_speed[speed.lower()]
    except KeyError as exc:
        raise ValueError(f"unknown speed: {speed!r}") from exc


def _modulate(frame: bytes, mode: Mode, sr: int) -> NDArray[np.float32]:
    if mode in _SPEED:
        return spectrum.modulate(frame, _SPEED[mode], sr)
    if acoustic.is_acoustic(mode):
        return acoustic.modulate(frame, acoustic.speed_of(mode), sr)
    if mode is Mode.AFSK:
        return afsk.modulate(frame, sr)
    return ultrasonic.modulate(frame, sr)


def _make_demod(mode: Mode, sr: int) -> _Demod:
    if mode in _SPEED:
        return spectrum.Demod(sr)
    if acoustic.is_acoustic(mode):
        return acoustic.Demod(sr)
    if mode is Mode.AFSK:
        return afsk.Demod(sr)
    return ultrasonic.Demod(sr)


def transmit(
    payload: bytes, mode: Mode, ptype: PayloadType = PayloadType.URL
) -> NDArray[np.float32]:
    """Frame ``payload`` for ``mode``; two bursts (acoustic modes: a single burst)."""
    frame = framing.build(payload, mode, ptype)
    burst = _modulate(frame, mode, SAMPLE_RATE)
    if acoustic.is_acoustic(mode):
        return burst
    gap = np.zeros(round(GAP_S * SAMPLE_RATE), dtype=np.float32)
    return np.concatenate([burst, gap, burst]).astype(np.float32)


@cache
def airtime(mode: Mode, nbytes: int) -> float:
    """Seconds of audio :func:`modulate` produces for one frame of ``nbytes`` bytes (exact)."""
    return len(_modulate(bytes(nbytes), mode, SAMPLE_RATE)) / SAMPLE_RATE


def pass_airtime(mode: Mode, cnt: int, totlen: int) -> float:
    """Seconds for one pass of a v3 message: every block's airtime plus the gaps between."""
    if totlen <= 0 or not 1 <= cnt <= block_codec.MAX_BLOCKS:
        raise ValueError(f"bad layout: cnt={cnt} totlen={totlen}")
    blocks = sum(airtime(mode, block_codec.wire_len(i, cnt, totlen)) for i in range(cnt))
    return blocks + (cnt - 1) * BLOCK_GAP_S


def auto_repeats(mode: Mode, totlen: int) -> int:
    """Passes the sender plays by default: about 60 s of passes, clamped to 3..8."""
    cnt = -(-totlen // block_codec.BLOCK_SIZE)
    per_pass = pass_airtime(mode, cnt, totlen)
    return min(block_codec.MAX_REPEATS, max(3, math.floor(60.0 / per_pass)))


def transmit_blocks(
    payload: bytes,
    mode: Mode,
    ptype: PayloadType = PayloadType.URL,
    repeats: int | None = None,
    msgid: int | None = None,
) -> NDArray[np.float32]:
    """Send ``payload`` as v3 blocks, the whole block sequence ``repeats`` times.

    ``repeats`` (1..8) is written into every block header. ``None`` chooses it with
    :func:`auto_repeats`. Each block is one burst (for every mode). ``msgid`` is random
    when not given and is the same on every pass.
    """
    if not payload:
        raise ValueError("payload is empty")
    if repeats is None:
        repeats = auto_repeats(mode, len(payload))
    if not 1 <= repeats <= block_codec.MAX_REPEATS:
        raise ValueError(f"repeats must be 1..{block_codec.MAX_REPEATS}")
    if msgid is None:
        msgid = secrets.randbelow(256)
    blocks = block_codec.build_blocks(payload, ptype, mode, msgid, repeats)
    block_gap = np.zeros(round(BLOCK_GAP_S * SAMPLE_RATE), dtype=np.float32)
    pass_gap = np.zeros(round(PASS_GAP_S * SAMPLE_RATE), dtype=np.float32)
    pieces: list[NDArray[np.float32]] = []
    for p in range(repeats):
        if p:
            pieces.append(pass_gap)
        for i, block in enumerate(blocks):
            if i:
                pieces.append(block_gap)
            pieces.append(_modulate(block, mode, SAMPLE_RATE))
    return np.concatenate(pieces).astype(np.float32)


def _block_order(samples: NDArray[np.float32], sr: int) -> list[Mode]:
    """Candidate modes: the detector's guess first, then the rest (one acoustic demod)."""
    detected = _detect(samples, sr)
    order = [detected] if detected is not None else []
    order += [m for m in Mode if m != detected]
    out: list[Mode] = []
    tried_acoustic = False
    for mode in order:
        if acoustic.is_acoustic(mode):
            if tried_acoustic:  # one acoustic demod identifies the speed itself
                continue
            tried_acoustic = True
        out.append(mode)
    return out


def receive(x: NDArray[np.float32], sr: int = SAMPLE_RATE) -> Frame | None:
    """Decode the first valid frame in a recording, or ``None``.

    The detector's guess (if any) is tried first; every other mode is then tried in
    turn, so a missed or wrong pilot detection does not lose the frame. A v3 message is
    returned once all of its blocks have been received (in any pass) and its CRC matches.
    """
    samples = np.asarray(x, dtype=np.float32).ravel()
    for mode in _block_order(samples, sr):
        assembler = block_codec.Assembler(budget=float("inf"), clock=lambda: 0.0)  # never abandon
        for raw in _demodulate(mode, samples, sr):
            frame = framing.parse(raw)
            if frame is not None:
                return frame
            blk = block_codec.parse_block(raw)
            if blk is None:
                continue
            for event in assembler.feed(blk):
                if event.kind == "message":
                    return Frame(mode=blk.mode, payload=event.payload, ptype=event.ptype)
    return None


def receive_blocks(x: NDArray[np.float32], sr: int = SAMPLE_RATE) -> list[block_codec.Block]:
    """All valid v3 blocks in a recording, in arrival order (empty if none)."""
    samples = np.asarray(x, dtype=np.float32).ravel()
    for mode in _block_order(samples, sr):
        blocks = [
            blk for raw in _demodulate(mode, samples, sr) if (blk := block_codec.parse_block(raw))
        ]
        if blocks:
            return blocks
    return []


def _detect(x: NDArray[np.float32], sr: int) -> Mode | None:
    det = detect.Detector(sr)
    for i in range(0, x.size, _BLOCK):
        mode = det.feed(x[i : i + _BLOCK])
        if mode is not None:
            return mode
    return None


def _demodulate(mode: Mode, x: NDArray[np.float32], sr: int) -> list[bytes]:
    demod = _make_demod(mode, sr)
    out: list[bytes] = []
    for i in range(0, x.size, _BLOCK):
        out.extend(demod.feed(x[i : i + _BLOCK]))
    out.extend(demod.flush())
    return out


def url_payload(url: str) -> bytes:
    """Validate ``url`` and prefix-encode it into frame payload bytes."""
    payload = prefix.encode(security.validate(url))
    limit = framing.max_payload(PayloadType.URL)
    if len(payload) > limit:
        raise security.InvalidURL(f"URL too long after encoding ({len(payload)} bytes)")
    return payload


def encode_url(url: str, mode: Mode) -> NDArray[np.float32]:
    """Validate, prefix-encode and modulate ``url`` for ``mode`` (URL payload type)."""
    return transmit(url_payload(url), mode)

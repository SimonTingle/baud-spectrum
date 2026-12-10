"""Protocol v3: a payload split into independently FEC-protected block frames.

Block core (before Reed-Solomon protection)::

    MAGIC "BS" | VERMODE | TYPE(1) | MSGID(1) | IDX(1) | CNT(1) | REPEATS(1)
    | TOTLEN(2, BE) | MSGCRC(2, BE) | LEN(1) | DATA(LEN) | CRC16(2, BE)

VERMODE is ``3 << 4 | mode``. REPEATS is the number of passes the sender plays (1..8).
The block CRC covers VERMODE through DATA; MSGCRC is the CRC16 of the whole payload and is
repeated in every block. Every block is 32 bytes of data except the last, so
``LEN == 32`` for ``IDX < CNT - 1``.

:class:`Assembler` collects valid blocks keyed by ``(MSGID, TYPE, MSGCRC)`` across passes,
reports progress with ``_`` for each missing byte, and emits the message once the payload
CRC matches. Each message is abandoned after its own budget of silence, derived from the
REPEATS and pass airtime in its header (see :func:`message_budget`). v1 and v2 frames are
handled by :mod:`baudspectrum.codec.framing`.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal

from baudspectrum.codec import fec, framing, prefix
from baudspectrum.codec.types import Mode, PayloadType

MAGIC = framing.MAGIC
VERSION = 3
BLOCK_SIZE = 32
MAX_BLOCKS = 32
MAX_REPEATS = 8
MIN_BUDGET_S = 30.0
_BUDGET_MARGIN = 1.3
_BUDGET_SLACK_S = 5.0
_HEADER = len(MAGIC) + 1 + 1 + 1 + 1 + 1 + 1 + 2 + 2 + 1  # magic..LEN = 13 bytes
_CRC_LEN = 2
_DONE_MEMORY = 64  # completed keys remembered so later passes do not re-emit the message

PassAirtime = Callable[[Mode, int, int], float]  # (mode, cnt, totlen) -> seconds per pass


@dataclass(frozen=True)
class Block:
    mode: Mode
    ptype: int
    msgid: int
    idx: int
    cnt: int
    repeats: int
    totlen: int
    msgcrc: int
    data: bytes


def _block_len(idx: int, cnt: int, totlen: int) -> int:
    return BLOCK_SIZE if idx < cnt - 1 else totlen - BLOCK_SIZE * (cnt - 1)


def wire_len(idx: int, cnt: int, totlen: int) -> int:
    """Bytes on the wire (after FEC) for block ``idx``. Depends only on the message layout."""
    return len(fec.protect(bytes(_HEADER + _block_len(idx, cnt, totlen) + _CRC_LEN)))


def message_budget(repeats: int, pass_s: float) -> float:
    """Silence (seconds) after which a message is abandoned: ``max(30, 1.3 R T + 5)``."""
    return max(MIN_BUDGET_S, _BUDGET_MARGIN * repeats * pass_s + _BUDGET_SLACK_S)


def build_blocks(payload: bytes, ptype: int, mode: Mode, msgid: int, repeats: int) -> list[bytes]:
    """Split ``payload`` into FEC-protected v3 block frames, one per 32-byte chunk."""
    kind = PayloadType(ptype)
    if not payload:
        raise ValueError("payload is empty")
    limit = framing.max_payload(kind)
    if len(payload) > limit:
        raise ValueError(f"payload too long: {len(payload)} > {limit} for {kind.name}")
    if not 0 <= msgid <= 255:
        raise ValueError(f"msgid out of range: {msgid}")
    if not 1 <= repeats <= MAX_REPEATS:
        raise ValueError(f"repeats out of range: {repeats}")

    totlen = len(payload)
    cnt = -(-totlen // BLOCK_SIZE)  # ceil division; 1..MAX_BLOCKS since totlen <= 1024
    msgcrc = framing.crc16(payload)
    out: list[bytes] = []
    for idx in range(cnt):
        data = payload[idx * BLOCK_SIZE : (idx + 1) * BLOCK_SIZE]
        body = (
            bytes([(VERSION << 4) | int(mode), int(kind), msgid, idx, cnt, repeats])
            + totlen.to_bytes(2, "big")
            + msgcrc.to_bytes(2, "big")
            + bytes([len(data)])
            + data
        )
        core = MAGIC + body + framing.crc16(body).to_bytes(_CRC_LEN, "big")
        out.append(fec.protect(core))
    return out


def parse_block(data: bytes) -> Block | None:
    """Recover and validate one v3 block. Returns ``None`` for anything that is not one."""
    core = fec.recover(data)
    if core is None or len(core) < _HEADER + _CRC_LEN or core[: len(MAGIC)] != MAGIC:
        return None
    body = core[2:-_CRC_LEN]
    if framing.crc16(body) != int.from_bytes(core[-_CRC_LEN:], "big"):
        return None
    if core[2] >> 4 != VERSION:
        return None
    try:
        mode = Mode(core[2] & 0x0F)
        kind = PayloadType(core[3])
    except ValueError:
        return None

    msgid, idx, cnt, repeats = core[4], core[5], core[6], core[7]
    totlen = int.from_bytes(core[8:10], "big")
    msgcrc = int.from_bytes(core[10:12], "big")
    length = core[12]
    if not 1 <= cnt <= MAX_BLOCKS or idx >= cnt:
        return None
    if not 1 <= repeats <= MAX_REPEATS:
        return None
    if not 1 <= totlen - BLOCK_SIZE * (cnt - 1) <= BLOCK_SIZE:
        return None  # TOTLEN and CNT disagree
    if length != _block_len(idx, cnt, totlen) or len(core) != _HEADER + length + _CRC_LEN:
        return None
    return Block(
        mode=mode,
        ptype=int(kind),
        msgid=msgid,
        idx=idx,
        cnt=cnt,
        repeats=repeats,
        totlen=totlen,
        msgcrc=msgcrc,
        data=core[_HEADER : _HEADER + length],
    )


@dataclass(frozen=True)
class Event:
    """``message``: a complete, CRC-verified payload. ``progress``: state of one message."""

    kind: Literal["message", "progress"]
    msgid: int = 0
    ptype: int = 0
    payload: bytes = b""  # message only
    pass_seen: int = 0  # progress only: max receptions of any block so far
    repeats: int = 0  # progress only: REPEATS from the header
    bytes_held: int = 0
    total: int = 0
    text: str = ""  # progress only: decoded text with '_' for each missing byte
    complete: bool = False


@dataclass
class _Msg:
    cnt: int
    totlen: int
    repeats: int
    budget: float
    last: float
    blocks: dict[int, bytes] = field(default_factory=dict)
    hits: dict[int, int] = field(default_factory=dict)


def _render(buf: list[int | None]) -> str:
    """Decode bytes as UTF-8; each missing byte, and each byte not in valid UTF-8, is ``_``."""
    out: list[str] = []
    i = 0
    while i < len(buf):
        byte = buf[i]
        if byte is None:
            out.append("_")
            i += 1
            continue
        if byte < 0x80:
            need = 1
        elif 0xC2 <= byte <= 0xDF:
            need = 2
        elif 0xE0 <= byte <= 0xEF:
            need = 3
        elif 0xF0 <= byte <= 0xF4:
            need = 4
        else:
            need = 0
        chunk = [b for b in buf[i : i + need] if b is not None]
        if need and len(chunk) == need:
            try:
                out.append(bytes(chunk).decode("utf-8"))
                i += need
                continue
            except UnicodeDecodeError:
                pass
        out.append("_")
        i += 1
    return "".join(out)


class Assembler:
    """Collects v3 blocks across passes.

    Each message is abandoned after its own budget of silence, :func:`message_budget` of its
    header REPEATS and pass airtime (``pass_seconds``). ``budget``, when given, is a floor.
    Without ``pass_seconds`` the pass airtime is taken as zero (the 30 s minimum applies).
    """

    def __init__(
        self,
        budget: float | None = None,
        clock: Callable[[], float] = time.monotonic,
        pass_seconds: PassAirtime | None = None,
    ) -> None:
        self._floor = budget
        self._clock = clock
        self._pass_seconds = pass_seconds
        self._msgs: dict[tuple[int, int, int], _Msg] = {}
        self._done: dict[tuple[int, int, int], None] = {}  # ordered set of completed keys

    def _budget_for(self, block: Block) -> float:
        pass_s = (
            self._pass_seconds(block.mode, block.cnt, block.totlen) if self._pass_seconds else 0.0
        )
        budget = message_budget(block.repeats, pass_s)
        return budget if self._floor is None else max(budget, self._floor)

    def feed(self, block: Block) -> list[Event]:
        key = (block.msgid, block.ptype, block.msgcrc)
        if key in self._done:
            return []
        now = self._clock()
        msg = self._msgs.get(key)
        if msg is None:
            msg = _Msg(
                cnt=block.cnt,
                totlen=block.totlen,
                repeats=block.repeats,
                budget=self._budget_for(block),
                last=now,
            )
            self._msgs[key] = msg
        elif (msg.cnt, msg.totlen) != (block.cnt, block.totlen):
            return []  # same key but a different layout: inconsistent, discard
        msg.last = now
        msg.hits[block.idx] = msg.hits.get(block.idx, 0) + 1
        msg.blocks.setdefault(block.idx, block.data)  # duplicates ignored

        if len(msg.blocks) == msg.cnt:
            payload = b"".join(msg.blocks[i] for i in range(msg.cnt))
            if framing.crc16(payload) == block.msgcrc:
                del self._msgs[key]
                self._done[key] = None
                if len(self._done) > _DONE_MEMORY:
                    del self._done[next(iter(self._done))]
                prog = self._progress(key, msg, complete=True)
                return [
                    prog,
                    Event("message", msgid=key[0], ptype=key[1], payload=payload),
                ]
        return [self._progress(key, msg, complete=False)]

    def flush(self, now: float | None = None) -> list[Event]:
        """Abandon messages idle for their budget, emitting their final progress."""
        t = self._clock() if now is None else now
        out: list[Event] = []
        for key, msg in list(self._msgs.items()):
            if t - msg.last >= msg.budget:
                out.append(self._progress(key, msg, complete=False))
                del self._msgs[key]
        return out

    @staticmethod
    def _progress(key: tuple[int, int, int], msg: _Msg, complete: bool) -> Event:
        buf: list[int | None] = []
        for idx in range(msg.cnt):
            part = msg.blocks.get(idx)
            if part is None:
                buf.extend([None] * _block_len(idx, msg.cnt, msg.totlen))
            else:
                buf.extend(part)
        text = _render(buf)
        if complete and key[1] == int(PayloadType.URL):
            try:
                text = prefix.decode(bytes(b for b in buf if b is not None))
            except ValueError:
                pass
        return Event(
            kind="progress",
            msgid=key[0],
            ptype=key[1],
            pass_seen=max(msg.hits.values(), default=0),
            repeats=msg.repeats,
            bytes_held=sum(len(d) for d in msg.blocks.values()),
            total=msg.totlen,
            text=text,
            complete=complete,
        )

"""Prefix substitution: common URL fragments are replaced by single bytes 0x80-0x91."""

from __future__ import annotations

_TABLE: tuple[tuple[int, str], ...] = (
    (0x80, "https://www."),
    (0x81, "https://"),
    (0x82, "http://www."),
    (0x83, "http://"),
    (0x84, ".com/"),
    (0x85, ".com"),
    (0x86, ".org/"),
    (0x87, ".org"),
    (0x88, ".net/"),
    (0x89, ".net"),
    (0x8A, ".co.uk/"),
    (0x8B, ".co.uk"),
    (0x8C, ".io/"),
    (0x8D, ".io"),
    (0x8E, "youtube.com/watch?v="),
    (0x8F, "github.com/"),
    (0x90, "index.html"),
    (0x91, "?utm_source="),
)

# Longest substrings first so that greedy matching prefers the longest token.
_ENCODE_TABLE: tuple[tuple[int, str], ...] = tuple(
    sorted(_TABLE, key=lambda item: len(item[1]), reverse=True)
)
_DECODE_TABLE: dict[int, str] = dict(_TABLE)


def encode(url: str) -> bytes:
    """Encode an ASCII URL, replacing known fragments with their 0x80+ code.

    Printable ASCII (0x20-0x7E) is kept verbatim. Raises ``ValueError`` for any
    other character.
    """
    out = bytearray()
    i = 0
    n = len(url)
    while i < n:
        for code, text in _ENCODE_TABLE:
            if url.startswith(text, i):
                out.append(code)
                i += len(text)
                break
        else:
            o = ord(url[i])
            if not 0x20 <= o <= 0x7E:
                raise ValueError(f"cannot encode character {url[i]!r} at index {i}")
            out.append(o)
            i += 1
    return bytes(out)


def decode(b: bytes) -> str:
    """Inverse of :func:`encode`. Raises ``ValueError`` on unknown or non-printable bytes."""
    parts: list[str] = []
    for byte in b:
        if byte >= 0x80:
            text = _DECODE_TABLE.get(byte)
            if text is None:
                raise ValueError(f"unknown prefix code 0x{byte:02X}")
            parts.append(text)
        elif 0x20 <= byte <= 0x7E:
            parts.append(chr(byte))
        else:
            raise ValueError(f"unexpected control byte 0x{byte:02X}")
    return "".join(parts)

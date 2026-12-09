"""Typed payloads carried in v2 frames: URL, TEXT, WIFI and VCARD.

:func:`encode` turns a :class:`Payload` into the frame payload bytes; :func:`decode`
does the reverse and validates. Non-URL payloads are never acted on by the receiver;
they are only shown or logged.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from baudspectrum.codec import prefix
from baudspectrum.codec.types import PayloadType
from baudspectrum.rx import security

MAX_TEXT_BYTES = 1024
_KEEP_CONTROL = frozenset("\n\t")
_WIFI_AUTH = frozenset({"WPA", "WEP", "nopass"})
_WIFI_ESCAPABLE = frozenset('\\;,:"')
_WIFI_SSID_MAX = 32
_VCARD_PROPS = frozenset({"FN", "TEL", "EMAIL", "ORG", "URL", "NOTE"})
_VCARD_LINE = re.compile(r"([A-Z]+)((?:;[A-Z]+=[A-Za-z0-9._,-]+)*):(.+)")


@dataclass(frozen=True)
class Payload:
    type: PayloadType
    text: str


def _strip_control(text: str) -> str:
    """Drop control and format characters, keeping newline and tab."""
    return "".join(
        ch for ch in text if ch in _KEEP_CONTROL or not unicodedata.category(ch).startswith("C")
    )


def _has_bad_control(text: str) -> bool:
    return any(ch not in _KEEP_CONTROL and unicodedata.category(ch).startswith("C") for ch in text)


def _split_unescaped(body: str) -> list[str]:
    """Split a WIFI body on ``;`` that is not preceded by a backslash escape."""
    fields: list[str] = []
    cur: list[str] = []
    i = 0
    while i < len(body):
        ch = body[i]
        if ch == "\\":
            cur.append(body[i : i + 2])
            i += 2
            continue
        if ch == ";":
            fields.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
        i += 1
    fields.append("".join(cur))
    return fields


def _unescape(value: str) -> str:
    out: list[str] = []
    i = 0
    while i < len(value):
        ch = value[i]
        if ch == "\\":
            if i + 1 >= len(value) or value[i + 1] not in _WIFI_ESCAPABLE:
                raise ValueError("invalid escape in WIFI field")
            out.append(value[i + 1])
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _check_wifi(text: str) -> str:
    """Validate ``WIFI:T:<auth>;S:<ssid>;P:<pass>;;`` (fields in that order)."""
    if not (text.startswith("WIFI:") and text.endswith(";;")):
        raise ValueError("WIFI payload must be WIFI:T:<auth>;S:<ssid>;P:<pass>;;")
    fields = _split_unescaped(text[len("WIFI:") : -2])
    if len(fields) != 3 or not all(
        f.startswith(k + ":") for f, k in zip(fields, "TSP", strict=True)
    ):
        raise ValueError("WIFI payload must have fields T, S, P in that order")
    auth, ssid, password = (_unescape(f[2:]) for f in fields)
    if auth not in _WIFI_AUTH:
        raise ValueError(f"unknown WIFI auth type: {auth!r}")
    if not ssid or len(ssid.encode("utf-8")) > _WIFI_SSID_MAX:
        raise ValueError(f"WIFI SSID must be 1-{_WIFI_SSID_MAX} bytes")
    if auth != "nopass" and not password:
        raise ValueError("WIFI password is required unless T:nopass")
    return text


def _check_vcard(text: str) -> str:
    """Validate a vCard 3.0 card containing only FN/TEL/EMAIL/ORG/URL/NOTE properties."""
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    if len(lines) < 4 or lines[0] != "BEGIN:VCARD" or lines[1] != "VERSION:3.0":
        raise ValueError("VCARD must start with BEGIN:VCARD and VERSION:3.0")
    if lines[-1] != "END:VCARD":
        raise ValueError("VCARD must end with END:VCARD")
    names: list[str] = []
    for line in lines[2:-1]:
        match = _VCARD_LINE.fullmatch(line)
        if match is None or match.group(1) not in _VCARD_PROPS:
            raise ValueError(f"VCARD property not allowed: {line[:32]!r}")
        names.append(match.group(1))
    if "FN" not in names:
        raise ValueError("VCARD requires an FN line")
    return text


def encode(p: Payload) -> bytes:
    """Return the frame payload bytes for ``p``. Raises ``ValueError`` if invalid."""
    kind = PayloadType(p.type)
    if kind is PayloadType.URL:
        try:
            return prefix.encode(security.validate(p.text))
        except security.InvalidURL as exc:
            raise ValueError(str(exc)) from exc

    text = _strip_control(p.text)
    if kind is PayloadType.WIFI:
        text = _check_wifi(text)
    elif kind is PayloadType.VCARD:
        text = _check_vcard(text)
    data = text.encode("utf-8")
    if len(data) > MAX_TEXT_BYTES:
        raise ValueError(f"payload too long: {len(data)} > {MAX_TEXT_BYTES} bytes")
    return data


def decode(ptype: int, b: bytes) -> Payload:
    """Validate and unpack frame payload bytes of type ``ptype``. Raises ``ValueError``."""
    kind = PayloadType(ptype)
    if kind is PayloadType.URL:
        try:
            url = security.validate(prefix.decode(b))
        except security.InvalidURL as exc:
            raise ValueError(str(exc)) from exc
        return Payload(kind, url)

    if len(b) > MAX_TEXT_BYTES:
        raise ValueError(f"payload too long: {len(b)} > {MAX_TEXT_BYTES} bytes")
    text = b.decode("utf-8")  # UnicodeDecodeError is a ValueError
    if _has_bad_control(text):
        raise ValueError("control characters not allowed in payload")
    if kind is PayloadType.WIFI:
        text = _check_wifi(text)
    elif kind is PayloadType.VCARD:
        text = _check_vcard(text)
    return Payload(kind, text)

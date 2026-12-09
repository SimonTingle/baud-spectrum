"""Strict URL sanitisation applied before anything is encoded or opened.

Only ``http``/``https`` URLs with a plain hostname are accepted. The result is
pure ASCII: the host is IDNA-encoded and any non-ASCII or unsafe characters in
the path, query or fragment are percent-encoded. Userinfo (``user@host``) is
rejected outright, as are control characters inside the URL.
"""

from __future__ import annotations

import re
import unicodedata
from urllib.parse import quote, urlsplit

MAX_URL_LEN = 256
_SCHEMES = frozenset({"http", "https"})
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
# Characters left verbatim in path/query/fragment; everything else is percent-encoded.
_SAFE = "/?:@!$&'()*+,;=%"
_BARE_PERCENT = re.compile(r"%(?![0-9A-Fa-f]{2})")


class InvalidURL(Exception):
    """Raised when a URL fails sanitisation."""


def _is_edge_junk(ch: str) -> bool:
    return ch.isspace() or unicodedata.category(ch).startswith("C")


def _strip_edges(text: str) -> str:
    start, end = 0, len(text)
    while start < end and _is_edge_junk(text[start]):
        start += 1
    while end > start and _is_edge_junk(text[end - 1]):
        end -= 1
    return text[start:end]


def _quote(part: str) -> str:
    # Escape bare '%' so it is not mistaken for an existing escape, then quote.
    return quote(_BARE_PERCENT.sub("%25", part), safe=_SAFE)


def validate(url: str) -> str:
    """Return the sanitised form of ``url`` or raise :class:`InvalidURL`.

    Leading and trailing whitespace/control characters are stripped. Control
    characters anywhere else are rejected.
    """
    if not isinstance(url, str):
        raise InvalidURL("URL must be a string")
    text = _strip_edges(url)
    if not text:
        raise InvalidURL("empty URL")
    if any(unicodedata.category(ch).startswith("C") for ch in text):
        raise InvalidURL("control characters not allowed")

    try:
        parts = urlsplit(text)
    except ValueError as exc:
        raise InvalidURL(f"unparseable URL: {exc}") from exc

    if parts.scheme not in _SCHEMES:
        raise InvalidURL("only http and https URLs are allowed")
    if "@" in parts.netloc:
        raise InvalidURL("userinfo not allowed")
    try:
        port = parts.port
    except ValueError as exc:
        raise InvalidURL("invalid port") from exc

    host = parts.hostname
    if not host:
        raise InvalidURL("missing host")
    try:
        ascii_host = host.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise InvalidURL("invalid host") from exc
    if not all(_LABEL.fullmatch(label) for label in ascii_host.split(".")):
        raise InvalidURL("invalid host")

    out = f"{parts.scheme}://{ascii_host}"
    if port is not None:
        out += f":{port}"
    out += _quote(parts.path)
    if parts.query:
        out += "?" + _quote(parts.query)
    if parts.fragment:
        out += "#" + _quote(parts.fragment)

    if len(out) > MAX_URL_LEN:
        raise InvalidURL(f"URL longer than {MAX_URL_LEN} characters")
    return out


def domain(url: str) -> str:
    """Return the ASCII (IDNA) hostname of a sanitised URL."""
    host = urlsplit(validate(url)).hostname
    if host is None:  # pragma: no cover - validate() guarantees a host
        raise InvalidURL("missing host")
    return host

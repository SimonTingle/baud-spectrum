"""Accept/reject matrix for rx.security.validate and domain."""

from __future__ import annotations

import pytest

from baudspectrum.rx import security


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("https://example.com/", "https://example.com/"),
        ("HTTP://Example.COM/Path", "http://example.com/Path"),
        ("  https://example.com/x \n", "https://example.com/x"),
        ("\x07https://example.com\x1f", "https://example.com"),
        ("https://example.com", "https://example.com"),
        ("https://bücher.de/", "https://xn--bcher-kva.de/"),
        ("https://example.com/café", "https://example.com/caf%C3%A9"),
        ("https://example.com/a b", "https://example.com/a%20b"),
        ("https://example.com:8080/p?q=1#frag", "https://example.com:8080/p?q=1#frag"),
        ("https://example.com/%7Euser", "https://example.com/%7Euser"),
        ("https://example.com/100%", "https://example.com/100%25"),
        ("https://sub.example.co.uk/", "https://sub.example.co.uk/"),
        ("https://example.com/\x00", "https://example.com/"),
        ("https://192.168.0.1/", "https://192.168.0.1/"),
        ("https://example.com/" + "a" * 236, "https://example.com/" + "a" * 236),  # exactly 256
    ],
)
def test_accepts(raw: str, expected: str) -> None:
    out = security.validate(raw)
    assert out == expected
    assert len(out) <= 256
    assert out.isascii()


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "example.com",
        "ftp://example.com/",
        "javascript:alert(1)",
        "file:///etc/passwd",
        "data:text/html,hi",
        "mailto:a@b.com",
        "https://",
        "https:///path",
        "https://user@example.com/",
        "https://user:pass@example.com/",
        "https://example.com\\@evil.com/",
        "https://a\x07b.com/",
        "https://example.com/\n/x",
        "https://example.com/\x00x",
        "https://example.com/‮evil",  # RTL override (Cf)
        "https://exa mple.com/",
        "https://exa%41mple.com/",
        "https://-bad-.com/",
        "https://example..com/",
        "https://example.com:99999/",
        "https://example.com:abc/",
        "https://[::1]/",
        "https://" + "a" * 64 + ".com/",
        "https://example.com/" + "a" * 237,  # 257 chars
    ],
)
def test_rejects(raw: str) -> None:
    with pytest.raises(security.InvalidURL):
        security.validate(raw)


def test_domain_is_ascii_host() -> None:
    assert security.domain("https://Bücher.de/x?y=1") == "xn--bcher-kva.de"
    assert security.domain("http://example.com:8080/") == "example.com"


def test_domain_rejects_invalid() -> None:
    with pytest.raises(security.InvalidURL):
        security.domain("ftp://example.com/")

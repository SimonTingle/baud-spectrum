"""TOFU, confirm-decline, dedupe and rate-limit behaviour of rx.opener.Opener."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from baudspectrum.config import Config
from baudspectrum.rx.history import History
from baudspectrum.rx.opener import Opener


class FakeClock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


@dataclass
class Harness:
    opener: Opener
    clock: FakeClock
    opened: list[str] = field(default_factory=list)
    asked: list[str] = field(default_factory=list)
    answer: bool = True
    history: History | None = None


@pytest.fixture
def make(tmp_path: Path) -> Harness:
    cfg = Config(
        history_path=tmp_path / "history.json",
        log_path=tmp_path / "log.txt",
        beep=False,
    )
    clock = FakeClock()
    h = Harness(opener=None, clock=clock)  # type: ignore[arg-type]

    def confirm(url: str) -> bool:
        h.asked.append(url)
        return h.answer

    def open_fn(url: str) -> bool:
        h.opened.append(url)
        return True

    h.opener = Opener(cfg, confirm, open_fn=open_fn, clock=clock)
    h.history = History(cfg.history_path)
    return h


def test_tofu_untrusted_confirm_yes_opens_and_trusts(make: Harness) -> None:
    assert make.opener.maybe_open("https://example.com/a") is True
    assert make.asked == ["https://example.com/a"]
    assert make.opened == ["https://example.com/a"]
    assert make.history is not None
    assert make.history.is_trusted("example.com")


def test_trusted_domain_opens_without_confirm(make: Harness) -> None:
    assert make.history is not None
    make.history.trust("example.com")
    assert make.opener.maybe_open("https://example.com/b") is True
    assert make.asked == []
    assert make.opened == ["https://example.com/b"]


def test_confirm_no_does_not_open_or_trust(make: Harness) -> None:
    make.answer = False
    assert make.opener.maybe_open("https://evil.example/") is False
    assert make.asked == ["https://evil.example/"]
    assert make.opened == []
    assert make.history is not None
    assert not make.history.is_trusted("evil.example")
    entries = [json.loads(x) for x in make.history._path.read_text().splitlines()]
    assert entries[-1]["opened"] is False
    assert entries[-1]["domain"] == "evil.example"


def test_invalid_url_is_rejected_without_prompt(make: Harness) -> None:
    assert make.opener.maybe_open("javascript:alert(1)") is False
    assert make.asked == []
    assert make.opened == []


def test_dedupe_same_url_within_window(make: Harness) -> None:
    url = "https://example.com/d"
    assert make.opener.maybe_open(url) is True
    make.clock.t = 10.0
    assert make.opener.maybe_open(url) is False
    assert make.opened == [url]
    assert make.asked == [url]  # no second prompt


def test_dedupe_expires_after_window(make: Harness) -> None:
    url = "https://example.com/d"
    make.opener.maybe_open(url)
    make.clock.t = 30.5
    assert make.opener.maybe_open(url) is True
    assert len(make.opened) == 2


def test_dedupe_applies_to_declined_url(make: Harness) -> None:
    make.answer = False
    url = "https://no.example/"
    make.opener.maybe_open(url)
    make.clock.t = 5.0
    make.opener.maybe_open(url)
    assert make.asked == [url]


def test_rate_limit_blocks_then_allows(make: Harness) -> None:
    assert make.opener.maybe_open("https://example.com/1") is True
    make.clock.t = 2.0
    assert make.history is not None
    make.history.trust("example.com")
    assert make.opener.maybe_open("https://example.com/2") is False
    assert make.opened == ["https://example.com/1"]
    make.clock.t = 5.0
    assert make.opener.maybe_open("https://example.com/2") is True
    assert make.opened == ["https://example.com/1", "https://example.com/2"]


def test_rate_limited_url_is_not_prompted(make: Harness) -> None:
    make.opener.maybe_open("https://first.example/")
    make.clock.t = 1.0
    assert make.opener.maybe_open("https://second.example/") is False
    assert make.asked == ["https://first.example/"]


def test_open_failure_returns_false_and_records_history(
    tmp_path: Path,
) -> None:
    cfg = Config(history_path=tmp_path / "h.json", beep=False)
    clock = FakeClock()

    def boom(url: str) -> bool:
        raise OSError("no browser")

    opener = Opener(cfg, lambda url: True, open_fn=boom, clock=clock)
    assert opener.maybe_open("https://example.com/") is False
    entries = [json.loads(x) for x in cfg.history_path.read_text().splitlines()]
    assert entries[-1]["opened"] is False


def test_history_and_trust_files_beside_each_other(tmp_path: Path) -> None:
    hist = History(tmp_path / "history.json")
    hist.add("https://a.example/", opened=True)
    hist.trust("A.example")
    hist.trust("a.example")  # idempotent
    assert (tmp_path / "trusted.txt").read_text().splitlines() == ["a.example"]
    assert hist.is_trusted("a.example")
    assert not hist.is_trusted("b.example")
    lines = (tmp_path / "history.json").read_text().splitlines()
    assert len(lines) == 1 and json.loads(lines[0])["domain"] == "a.example"

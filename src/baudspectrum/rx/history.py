"""Opened-URL history (JSON lines) and the trusted-domain list.

The history file is ``path`` (one JSON object per line). Trusted domains live in
``trusted.txt`` beside it, one lowercase domain per line.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from baudspectrum.rx import security


class History:
    def __init__(self, path: Path) -> None:
        self._path = Path(path)
        self._trusted_path = self._path.parent / "trusted.txt"

    def add(self, url: str, opened: bool) -> None:
        try:
            domain = security.domain(url)
        except security.InvalidURL:
            domain = ""
        record = {"ts": time.time(), "url": url, "domain": domain, "opened": opened}
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=True) + "\n")

    def is_trusted(self, domain: str) -> bool:
        return domain.lower() in self._load_trusted()

    def trust(self, domain: str) -> None:
        name = domain.strip().lower()
        if not name or any(c.isspace() or c == "/" for c in name):
            raise ValueError(f"invalid domain: {domain!r}")
        if self.is_trusted(name):
            return
        self._trusted_path.parent.mkdir(parents=True, exist_ok=True)
        with self._trusted_path.open("a", encoding="utf-8") as fh:
            fh.write(name + "\n")

    def _load_trusted(self) -> set[str]:
        try:
            text = self._trusted_path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return set()
        return {
            line.strip().lower()
            for line in text.splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        }

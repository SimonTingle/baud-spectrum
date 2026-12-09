"""Opens decoded URLs in the browser with trust-on-first-use confirmation.

Policy per URL: sanitise; drop duplicates seen within ``dedupe_s``; drop URLs
while under ``min_interval_s`` since the last open attempt; open directly if the
domain is trusted, otherwise ask ``confirm``. A "yes" trusts the domain.
"""

from __future__ import annotations

import logging
import time
import webbrowser
from collections.abc import Callable

from baudspectrum.config import Config
from baudspectrum.rx import security
from baudspectrum.rx.history import History

log = logging.getLogger("baudspectrum.rx.opener")


class Opener:
    def __init__(
        self,
        cfg: Config,
        confirm: Callable[[str], bool],
        open_fn: Callable[[str], bool] = webbrowser.open,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._cfg = cfg
        self._confirm = confirm
        self._open_fn = open_fn
        self._clock = clock
        self._history = History(cfg.history_path)
        self._seen: dict[str, float] = {}
        self._last_open: float | None = None

    def maybe_open(self, url: str) -> bool:
        """Handle one decoded URL. Returns True if the browser was opened."""
        try:
            clean = security.validate(url)
        except security.InvalidURL as exc:
            log.warning("rejected URL: %s", exc)
            return False

        now = self._clock()
        seen = self._seen.get(clean)
        if seen is not None and now - seen < self._cfg.dedupe_s:
            log.debug("duplicate URL ignored")
            return False
        if self._last_open is not None and now - self._last_open < self._cfg.min_interval_s:
            log.info("rate limited; URL not opened")
            return False
        self._seen[clean] = now

        domain = security.domain(clean)
        trusted = self._cfg.trust == "tofu" and self._history.is_trusted(domain)
        if not trusted:
            if not self._confirm(clean):
                log.info("user declined %s", domain)
                self._history.add(clean, opened=False)
                return False
            if self._cfg.trust == "tofu":
                self._history.trust(domain)

        opened = self._open(clean)
        self._last_open = self._clock()
        self._history.add(clean, opened=opened)
        if opened and self._cfg.beep:
            self._beep()
        return opened

    def _open(self, url: str) -> bool:
        try:
            return bool(self._open_fn(url))
        except Exception:
            log.exception("failed to open browser")
            return False

    @staticmethod
    def _beep() -> None:
        try:
            from baudspectrum.ui import cue  # lazy: ui package may be unavailable

            cue.beep()
        except Exception:
            log.debug("beep failed", exc_info=True)

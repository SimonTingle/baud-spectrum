"""Rich terminal UI for ``listen`` and ``encode --play``.

Listening runs :func:`baudspectrum.rx.listener.run` inside ``asyncio.run`` in the
calling thread while a Rich ``Live`` view repaints from the events it emits.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections import deque
from typing import TYPE_CHECKING

import numpy as np
from rich.console import Console, Group, RenderableType
from rich.layout import Layout
from rich.live import Live
from rich.panel import Panel
from rich.prompt import Prompt
from rich.text import Text

from baudspectrum.config import Config
from baudspectrum.ui import theme, visuals

if TYPE_CHECKING:
    from baudspectrum.rx.listener import Event

SAMPLE_RATE = 44100
FULL = "█"
BINS = 64
SPECTRUM_ROWS = 12
LOG_MAX = 500
PILOT_SECONDS = 0.5
WINDOW = 2048
ENCODE_ANIM_S = 1.0
FRAME_S = 1.0 / 20


class _ListenView:
    """Thread-safe state behind the listen screen."""

    def __init__(self, console: Console, cfg: Config) -> None:
        self._console = console
        self._cfg = cfg
        self._lock = threading.Lock()
        self._log: deque[Text] = deque(maxlen=LOG_MAX)
        self._levels = np.zeros(BINS, dtype=np.float64)
        self._mode = "searching"
        self._status = "starting"
        self._urls = 0

    def on_event(self, event: Event) -> None:
        with self._lock:
            kind = event.kind
            data = event.data
            if kind == "level":
                arr = np.asarray(data, dtype=np.float64).ravel()
                if arr.size >= BINS:
                    self._levels = arr[:BINS]
                return
            if kind == "mode":
                self._mode = str(data)
                self._log.append(Text(f"mode: {data}", style="cyan"))
            elif kind == "bytes":
                self._log.append(Text(f"bytes: {_printable(data)}", style="white"))
            elif kind == "url":
                self._urls += 1
                self._log.append(Text(f"URL: {data}", style="bold green"))
            elif kind == "error":
                self._log.append(Text(f"error: {data}", style="bold red"))

    def set_status(self, status: str) -> None:
        with self._lock:
            self._status = status

    def renderable(self) -> RenderableType:
        with self._lock:
            height = max(self._console.size.height - 8, 3)
            lines = list(self._log)[-height:]
            log_body: RenderableType = Group(*lines) if lines else Text("(nothing decoded yet)")
            levels = self._levels.copy()
            mode, status, urls = self._mode, self._status, self._urls

        layout = Layout()
        layout.split_column(
            Layout(name="header", size=3),
            Layout(name="body"),
            Layout(name="status", size=3),
        )
        layout["body"].split_row(
            Layout(Panel(log_body, title="decoded", padding=(0, 1)), name="log", ratio=1),
            Layout(
                Panel(_spectrum(levels), title="spectrum", padding=(0, 1)),
                name="spectrum",
                size=BINS + 4,
            ),
        )
        layout["header"].update(Panel(theme.header(self._cfg.theme), padding=(0, 1)))
        layout["status"].update(
            Panel(
                Text(f"{status} | mode: {mode} | urls: {urls} | Ctrl+C to quit"),
                padding=(0, 1),
            )
        )
        return layout


def _printable(data: object) -> str:
    if isinstance(data, bytes):
        return "".join(chr(b) if 0x20 <= b < 0x7F else "." for b in data)
    return str(data)


def _spectrum(levels: np.ndarray) -> Text:
    """Vertical bar chart; ``levels`` is ~0..1 per bin."""
    heights = np.clip(np.nan_to_num(levels), 0.0, 1.0) * SPECTRUM_ROWS
    text = Text(no_wrap=True)
    for row in range(SPECTRUM_ROWS, 0, -1):
        if row > SPECTRUM_ROWS * 0.8:
            style = "red"
        elif row > SPECTRUM_ROWS * 0.5:
            style = "yellow"
        else:
            style = "green"
        line = "".join(FULL if h >= row else " " for h in heights)
        text.append(line, style=style)
        if row > 1:
            text.append("\n")
    return text


def run_listen(cfg: Config) -> None:
    """Show the live listen screen until Ctrl+C."""
    from baudspectrum.rx import listener  # lazy: heavy audio/rx deps

    console = Console()
    if cfg.theme:
        theme.boot_screen(console)

    view = _ListenView(console, cfg)

    with Live(
        get_renderable=view.renderable,
        console=console,
        refresh_per_second=8,
        screen=True,
        transient=False,
    ) as live:

        def confirm(url: str) -> bool:
            # Called from the listener's event loop; pause the live view to ask.
            live.stop()
            try:
                answer = Prompt.ask(
                    f"Open untrusted link? {url}",
                    choices=["y", "n"],
                    default="n",
                    console=console,
                )
            finally:
                live.start()
            return bool(answer == "y")

        view.set_status("listening")
        try:
            asyncio.run(listener.run(cfg, view.on_event, confirm))
        except KeyboardInterrupt:
            pass
        view.set_status("stopped")

    console.print("baudspectrum: listen stopped")


def run_encode(cfg: Config, x: np.ndarray, play: bool) -> None:
    """Animate the configured visual over an encoded burst, optionally playing it."""
    from baudspectrum.io import audio  # lazy: sounddevice needs PortAudio

    console = Console()
    kind = visuals.coerce_kind(cfg.visual)
    duration = len(x) / SAMPLE_RATE
    total = max(duration, 1e-6)
    errors: list[str] = []
    player: threading.Thread | None = None

    if play:

        def _play() -> None:
            try:
                audio.play(x, sr=SAMPLE_RATE)
            except Exception as exc:  # playback failure must not crash the animation
                errors.append(str(exc))

        player = threading.Thread(target=_play, daemon=True)

    anim_s = total if play else min(total, ENCODE_ANIM_S)
    label = "playing" if play else "encoded"

    def frame(progress: float, elapsed: float) -> RenderableType:
        pos = int(progress * len(x))
        in_pilot = play and elapsed < PILOT_SECONDS
        window = None if in_pilot else x[pos : pos + WINDOW]
        head = Text(f"{label} {duration:.2f}s  [{cfg.visual}]", style="bold")
        return Group(head, visuals.render(kind, progress, window))

    start = time.monotonic()
    with Live(console=console, refresh_per_second=20, transient=False) as live:
        if player is not None:
            player.start()
        while True:
            elapsed = time.monotonic() - start
            progress = min(elapsed / anim_s, 1.0)
            live.update(frame(progress, elapsed))
            busy = player is not None and player.is_alive()
            if progress >= 1.0 and not busy:
                break
            time.sleep(FRAME_S)
        live.update(frame(1.0, time.monotonic() - start))

    for message in errors:
        console.print(f"[red]playback failed:[/red] {message}")

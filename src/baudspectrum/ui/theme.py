"""Retro ZX Spectrum styling: boot screen and banner."""

from __future__ import annotations

import time

from rich.console import Console
from rich.text import Text

COPYRIGHT = "© 1982 Sinclair Research Ltd"
STRIPES: tuple[str, ...] = ("red", "yellow", "green", "cyan")
BLOCK = "█"
MAX_ROWS = 24
MAX_COLS = 80


def header(themed: bool = True) -> Text:
    """One-line banner; with ``themed`` it carries the four Spectrum stripes."""
    if not themed:
        return Text("BAUDSPECTRUM", style="bold")
    text = Text()
    for colour in STRIPES:
        text.append(BLOCK * 3, style=colour)
    text.append("  BAUDSPECTRUM", style="bold white")
    return text


def boot_screen(console: Console, delay: float = 0.4) -> None:
    """Show the black/white copyright screen, then the colour stripes, briefly.

    ``delay`` is the pause after the copyright screen in seconds; each stripe
    holds for half of it. Pass 0 to skip the pauses (tests).
    """
    terminal = console.is_terminal
    if terminal:
        console.clear()

    width = min(console.size.width, MAX_COLS)
    height = min(console.size.height, MAX_ROWS)
    lines = [" " * width] * height
    middle = height // 2
    lines[middle] = COPYRIGHT.center(width)[:width]
    screen = Text("\n".join(lines), style="bold white on black", no_wrap=True, overflow="crop")
    console.print(screen, end="\n")
    if delay > 0:
        time.sleep(delay)

    for colour in STRIPES:
        console.print(Text(BLOCK * width, style=colour, no_wrap=True, overflow="crop"))
        if delay > 0:
            time.sleep(delay / 2)

    if terminal:
        console.clear()

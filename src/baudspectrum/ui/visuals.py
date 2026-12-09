"""Progress and waveform visuals for the TUI, GUI-free.

Each :func:`render` call returns a Rich renderable. ``progress`` is clamped to
[0, 1]. ``samples`` is mono float32 audio in [-1, 1]; ``None`` means "pilot tone
or no data yet" and selects the pilot colours for the border.
"""

from __future__ import annotations

import math
from typing import Literal

import numpy as np
from rich.console import RenderableType
from rich.panel import Panel
from rich.text import Text

VisualKind = Literal["bar", "border", "wave"]
KINDS: tuple[VisualKind, ...] = ("bar", "border", "wave")

BAR_WIDTH = 40
PARTIAL_CELLS = " ▏▎▍▌▋▊▉"  # 1/8 .. 7/8 fill
FULL_CELL = "█"
EMPTY_CELL = "░"

PILOT_STRIPES: tuple[str, str] = ("red", "cyan")
DATA_STRIPES: tuple[str, str] = ("blue", "yellow")
BORDER_FLIPS = 16  # colour changes across the whole 0..1 progress range

WAVE_COLS = 60
WAVE_ROWS = 8


def coerce_kind(name: str) -> VisualKind:
    """Validate a configured visual name."""
    for kind in KINDS:
        if kind == name:
            return kind
    raise ValueError(f"unknown visual {name!r}; expected one of {', '.join(KINDS)}")


def render(kind: VisualKind, progress: float, samples: np.ndarray | None) -> RenderableType:
    """Build a renderable for ``kind``."""
    p = _clamp(progress)
    if kind == "bar":
        return _bar(p)
    if kind == "border":
        return _border(p, samples)
    if kind == "wave":
        return _wave(samples)
    raise ValueError(f"unknown visual {kind!r}")


def _clamp(progress: float) -> float:
    if not math.isfinite(progress):
        return 0.0
    return min(max(progress, 0.0), 1.0)


def _bar(p: float) -> Text:
    cells = p * BAR_WIDTH
    full = int(cells)
    eighths = int((cells - full) * 8)
    partial = PARTIAL_CELLS[eighths] if eighths > 0 and full < BAR_WIDTH else ""
    empty = BAR_WIDTH - full - len(partial)
    text = Text.assemble(
        (FULL_CELL * full, "bold yellow"),
        (partial, "yellow"),
        (EMPTY_CELL * empty, "dim"),
    )
    text.append(f" {p:4.0%}", style="bold white")
    return text


def _border(p: float, samples: np.ndarray | None) -> Panel:
    palette = PILOT_STRIPES if samples is None else DATA_STRIPES
    colour = palette[int(p * BORDER_FLIPS) % len(palette)]
    label = "PILOT" if samples is None else "DATA"
    return Panel(_bar(p), title=label, border_style=colour, padding=(0, 1))


def _row_for(value: float) -> int:
    """Map a sample in [-1, 1] to a waveform row (0 = top)."""
    return round((1.0 - value) / 2.0 * (WAVE_ROWS - 1))


def _wave(samples: np.ndarray | None) -> Text:
    centre = _row_for(0.0)
    grid = [[" "] * WAVE_COLS for _ in range(WAVE_ROWS)]
    if samples is None or np.size(samples) == 0:
        for col in range(WAVE_COLS):
            grid[centre][col] = "-"
    else:
        arr = np.clip(np.nan_to_num(np.ravel(samples).astype(np.float64)), -1.0, 1.0)
        for col, chunk in enumerate(np.array_split(arr, WAVE_COLS)):
            if chunk.size == 0:
                grid[centre][col] = "-"
                continue
            top = _row_for(float(chunk.max()))
            bottom = _row_for(float(chunk.min()))
            for row in range(top, bottom + 1):
                grid[row][col] = "#"
    return Text("\n".join("".join(row) for row in grid), style="green", no_wrap=True)

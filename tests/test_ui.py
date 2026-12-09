"""Headless tests for the UI helpers: no audio hardware, no terminal, no display."""

from __future__ import annotations

import io

import numpy as np
import pytest
from rich.console import Console

from baudspectrum.ui import theme, visuals


def _console() -> tuple[Console, io.StringIO]:
    buf = io.StringIO()
    return Console(file=buf, width=80, height=25, force_terminal=False, color_system=None), buf


@pytest.mark.parametrize("kind", ["bar", "border", "wave"])
@pytest.mark.parametrize("progress", [-0.5, 0.0, 0.3, 1.0, 7.0, float("nan")])
@pytest.mark.parametrize("source", ["none", "empty", "tone"])
def test_render_all_kinds_render_without_error(kind: str, progress: float, source: str) -> None:
    arr: np.ndarray | None
    if source == "none":
        arr = None
    elif source == "empty":
        arr = np.zeros(0, np.float32)
    else:
        t = np.arange(4410, dtype=np.float32) / 44100
        arr = np.sin(2 * np.pi * 1200 * t).astype(np.float32)
    renderable = visuals.render(visuals.coerce_kind(kind), progress, arr)
    console, buf = _console()
    console.print(renderable)
    assert buf.getvalue().strip()


def test_render_rejects_unknown_kind() -> None:
    with pytest.raises(ValueError):
        visuals.coerce_kind("hologram")


def test_bar_shows_percentage() -> None:
    console, buf = _console()
    console.print(visuals.render("bar", 0.5, None))
    assert "50%" in buf.getvalue()


def test_wave_is_60_by_8_grid() -> None:
    t = np.linspace(0, 1, 44100, dtype=np.float32)
    samples = np.sin(2 * np.pi * 50 * t).astype(np.float32)
    renderable = visuals.render("wave", 0.2, samples)
    lines = renderable.plain.split("\n")  # type: ignore[attr-defined]
    assert len(lines) == visuals.WAVE_ROWS
    assert all(len(line) == visuals.WAVE_COLS for line in lines)
    assert any("#" in line for line in lines)


def test_wave_without_samples_is_flat_line() -> None:
    renderable = visuals.render("wave", 0.0, None)
    lines = renderable.plain.split("\n")  # type: ignore[attr-defined]
    assert len(lines) == visuals.WAVE_ROWS
    assert "#" not in renderable.plain  # type: ignore[attr-defined]


def test_border_colours_depend_on_pilot_or_data() -> None:
    pilot = visuals.render("border", 0.0, None)
    data = visuals.render("border", 0.0, np.zeros(10, np.float32))
    assert pilot.border_style == "red"  # type: ignore[attr-defined]
    assert data.border_style == "blue"  # type: ignore[attr-defined]


def test_boot_screen_renders_copyright_and_stripes() -> None:
    console, buf = _console()
    theme.boot_screen(console, delay=0)
    out = buf.getvalue()
    assert theme.COPYRIGHT in out
    assert "█" in out


def test_header_plain_and_themed() -> None:
    assert "BAUDSPECTRUM" in theme.header(False).plain
    assert "BAUDSPECTRUM" in theme.header(True).plain

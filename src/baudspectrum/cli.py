"""Command-line interface: encode URLs to audio/tape files, listen for URLs, autostart."""

from __future__ import annotations

import asyncio
import dataclasses
import logging
import math
from pathlib import Path
from typing import Literal, cast

import click

from baudspectrum import config as config_mod
from baudspectrum import log as log_mod
from baudspectrum.codec import framing
from baudspectrum.codec import payload as payload_codec
from baudspectrum.codec.payload import Payload
from baudspectrum.codec.types import Mode, PayloadType
from baudspectrum.config import Config
from baudspectrum.install import autostart
from baudspectrum.io import tape, wav
from baudspectrum.modem import mode_from, transmit_blocks
from baudspectrum.modem import sim as channel

SAMPLE_RATE = 44100
_MARKER_NAME = "autostart-installed"
_SPEEDS = ("rom", "turbo", "hyper")
_ACOUSTIC_SPEEDS = ("fast", "balanced", "robust", "ultra-fast", "ultra-robust")
_SPECTRUM_SPEEDS = frozenset({Mode.SPECTRUM_ROM, Mode.SPECTRUM_TURBO, Mode.SPECTRUM_HYPER})
_PAYLOAD_TYPES = {
    "url": PayloadType.URL,
    "text": PayloadType.TEXT,
    "wifi": PayloadType.WIFI,
    "vcard": PayloadType.VCARD,
}

log = logging.getLogger("baudspectrum.cli")


@click.group()
def main() -> None:
    """baudspectrum: encode URLs as tape audio and decode them from the microphone."""


def _load_config(path: Path | None = None) -> Config:
    try:
        return config_mod.load(path)
    except (OSError, ValueError) as exc:
        raise click.ClickException(f"config: {exc}") from exc


def _speed_literal(speed: str) -> Literal["rom", "turbo", "hyper"]:
    if speed not in _SPEEDS:
        raise click.BadParameter(f"unknown speed {speed!r}")
    return cast(Literal["rom", "turbo", "hyper"], speed)


@main.command()
@click.argument("text")
@click.option(
    "--type",
    "type_name",
    type=click.Choice(list(_PAYLOAD_TYPES)),
    default="url",
    show_default=True,
    help="Payload type. TEXT is UTF-8; WIFI is WIFI:T:..;S:..;P:..;; ; VCARD is vCard 3.0.",
)
@click.option(
    "--mode",
    "mode_name",
    type=click.Choice(["spectrum", "afsk", "ultrasonic", "acoustic"]),
    default=None,
    help="Modulation (default: config mode, else spectrum).",
)
@click.option(
    "--speed",
    type=click.Choice(_SPEEDS + _ACOUSTIC_SPEEDS),
    default=None,
    help="Spectrum speed rom|turbo|hyper (default: config speed); "
    "acoustic speed fast|balanced|robust|ultra-fast|ultra-robust (default: balanced).",
)
@click.option("--out", type=click.Path(dir_okay=False, path_type=Path), help="Write a WAV file.")
@click.option("--play", is_flag=True, help="Play the burst on the default output device.")
@click.option(
    "--export",
    "export_fmt",
    type=click.Choice(["tap", "tzx", "cdt"]),
    default=None,
    help="Also write a tape image (Spectrum modes only).",
)
@click.option(
    "--export-path",
    type=click.Path(dir_okay=False, path_type=Path),
    default=None,
    help="Destination for --export.",
)
@click.option(
    "--repeats",
    type=click.IntRange(min=1, max=8),
    default=None,
    help="Send the whole message this many times, 1-8 (default: auto, about 60 s of passes "
    "clamped to 3-8).",
)
@click.option("--visual", type=click.Choice(["bar", "border", "wave"]), default=None)
@click.option("--no-theme", is_flag=True, help="Skip the boot screen and theme colours.")
@click.option(
    "--sim-noise",
    type=float,
    default=None,
    metavar="SNR_DB",
    help="Simulate the tape channel: add white noise at this SNR.",
)
@click.option(
    "--sim-wow",
    type=float,
    default=None,
    metavar="PCT",
    help="Simulate the tape channel: wow/flutter depth in percent.",
)
def encode(
    text: str,
    type_name: str,
    mode_name: str | None,
    speed: str | None,
    out: Path | None,
    play: bool,
    export_fmt: str | None,
    export_path: Path | None,
    repeats: int | None,
    visual: str | None,
    no_theme: bool,
    sim_noise: float | None,
    sim_wow: float | None,
) -> None:
    """Encode a URL (default) or another payload type as audio."""
    cfg = _load_config()
    if visual is not None:
        cfg = dataclasses.replace(cfg, visual=visual)
    if no_theme:
        cfg = dataclasses.replace(cfg, theme=False)
    speed_name = speed or cfg.speed
    if (mode_name or cfg.mode) == "acoustic" and speed_name not in _ACOUSTIC_SPEEDS:
        speed_name = "balanced"
    try:
        mode = mode_from(mode_name or cfg.mode, speed_name)
        ptype = _PAYLOAD_TYPES[type_name]
        body = payload_codec.encode(Payload(ptype, text))
    except ValueError as exc:
        raise click.BadParameter(str(exc), param_hint="TEXT") from exc

    if export_fmt is not None and export_path is None:
        raise click.UsageError("--export requires --export-path")
    if export_fmt is not None and mode not in _SPECTRUM_SPEEDS:
        raise click.UsageError("tape export is only available for Spectrum modes")

    x = transmit_blocks(body, mode, ptype, repeats=repeats)
    if sim_noise is not None or sim_wow is not None:
        snr = sim_noise if sim_noise is not None else math.inf
        x = channel.degrade(x, snr_db=snr, wow_pct=sim_wow or 0.0, sr=SAMPLE_RATE)

    if out is not None:
        wav.write(out, x, SAMPLE_RATE)
        click.echo(f"wrote {out} ({len(x) / SAMPLE_RATE:.2f} s)")
    if export_fmt is not None and export_path is not None:
        frame = framing.build(body, mode, ptype)
        tape.export(
            frame,
            cast(Literal["tap", "tzx", "cdt"], export_fmt),
            export_path,
            speed=_speed_literal(speed_name),
        )
        click.echo(f"wrote {export_path} ({export_fmt})")
    if play or (out is None and export_fmt is None):
        from baudspectrum.ui import tui

        tui.run_encode(cfg, x, play=play)


def _marker() -> Path:
    return config_mod.default_config_path().parent / _MARKER_NAME


def _ensure_autostart() -> None:
    """Install the login entry on first headless run only; the marker records that."""
    marker = _marker()
    if marker.exists():
        return
    try:
        if not autostart.is_installed():
            path = autostart.install()
            log.info("autostart installed: %s", path)
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.touch()
    except (OSError, NotImplementedError) as exc:
        log.warning("could not install autostart entry: %s", exc)


def _run_daemon(cfg: Config) -> None:
    """Headless listener: decoded URLs are opened only if trusted; others are logged."""
    from baudspectrum.rx import listener

    def on_event(event: listener.Event) -> None:
        if event.kind == "url":
            log.info("decoded URL: %s", event.data)
        elif event.kind == "error":
            log.error("listener error: %s", event.data)

    def confirm(url: str) -> bool:
        log.warning("pending (untrusted domain, not opened): %s", url)
        return False

    try:
        asyncio.run(listener.run(cfg, on_event, confirm))
    except KeyboardInterrupt:
        pass


@main.command()
@click.option("--device", default=None, help="Input device index or name.")
@click.option("--daemon", is_flag=True, help="Headless listener (no TUI); logs only.")
@click.option("--gui", is_flag=True, help="Open the tkinter window instead of the TUI.")
@click.option(
    "--config",
    "config_path",
    type=click.Path(dir_okay=False, path_type=Path),
    default=None,
    help="YAML config file.",
)
@click.option("--verbose", is_flag=True, help="Debug logging.")
@click.option(
    "--budget",
    type=click.FloatRange(min=0, min_open=True),
    default=None,
    metavar="SECONDS",
    help="Abandon a multi-pass message after this much silence, as a floor above the "
    "automatic per-message budget (default: config, else automatic).",
)
def listen(
    device: str | None,
    daemon: bool,
    gui: bool,
    config_path: Path | None,
    verbose: bool,
    budget: float | None,
) -> None:
    """Listen on an audio input and open decoded URLs."""
    if daemon and gui:
        raise click.UsageError("--daemon and --gui are mutually exclusive")
    cfg = _load_config(config_path)
    if device is not None:
        cfg = dataclasses.replace(cfg, device=int(device) if device.isdigit() else device)
    if budget is not None:
        cfg = dataclasses.replace(cfg, budget_s=budget)
    log_mod.setup(cfg.log_path, verbose=verbose)

    if gui:
        from baudspectrum.ui import gui as gui_mod

        gui_mod.run(cfg)
    elif daemon:
        _ensure_autostart()
        _run_daemon(cfg)
    else:
        from baudspectrum.ui import tui

        tui.run_listen(cfg)


@main.command("install-autostart")
@click.option("--uninstall", is_flag=True, help="Remove the login autostart entry.")
def install_autostart(uninstall: bool) -> None:
    """Install (or remove) the login autostart entry."""
    if uninstall:
        removed = autostart.uninstall()
        click.echo("autostart entry removed" if removed else "no autostart entry found")
    else:
        click.echo(f"autostart entry written: {autostart.install()}")
    # Either way, record that the user has been asked, so first-run install is skipped.
    _marker().parent.mkdir(parents=True, exist_ok=True)
    _marker().touch()

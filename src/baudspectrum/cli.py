"""Command-line interface (stubs; subcommands not yet implemented)."""

import click


@click.group()
def main() -> None:
    """baudspectrum: encode URLs as tape audio and decode them from the microphone."""


@main.command()
@click.argument("url")
def encode(url: str) -> None:
    """Encode URL as audio."""
    click.echo("TODO: encode")


@main.command()
def listen() -> None:
    """Listen on an audio input and open decoded URLs."""
    click.echo("TODO: listen")


@main.command("install-autostart")
def install_autostart() -> None:
    """Install (or remove) the login autostart entry."""
    click.echo("TODO: install-autostart")

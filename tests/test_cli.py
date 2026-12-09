"""CLI tests via click's CliRunner: encode to WAV and decode back, and autostart."""

from __future__ import annotations

from pathlib import Path

import pytest
from click.testing import CliRunner

from baudspectrum import cli
from baudspectrum.codec import prefix
from baudspectrum.install import autostart
from baudspectrum.io import wav
from baudspectrum.modem import receive

URL = "https://example.org/index.html?x=1"


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point HOME and XDG config at a temporary directory."""
    home_dir = tmp_path / "home"
    home_dir.mkdir()
    monkeypatch.setenv("HOME", str(home_dir))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home_dir / ".config"))
    monkeypatch.setenv("USERPROFILE", str(home_dir))
    return home_dir


def test_encode_wav_then_receive(tmp_path: Path, home: Path) -> None:
    out = tmp_path / "burst.wav"
    result = CliRunner().invoke(cli.main, ["encode", URL, "--out", str(out), "--mode", "spectrum"])
    assert result.exit_code == 0, result.output
    assert out.exists()

    samples, sr = wav.read(out)
    frame = receive(samples, sr)
    assert frame is not None
    assert prefix.decode(frame.payload) == URL


def test_encode_afsk_wav_then_receive(tmp_path: Path, home: Path) -> None:
    out = tmp_path / "afsk.wav"
    result = CliRunner().invoke(cli.main, ["encode", URL, "--out", str(out), "--mode", "afsk"])
    assert result.exit_code == 0, result.output
    samples, sr = wav.read(out)
    frame = receive(samples, sr)
    assert frame is not None
    assert prefix.decode(frame.payload) == URL


def test_encode_rejects_invalid_url(tmp_path: Path, home: Path) -> None:
    out = tmp_path / "bad.wav"
    result = CliRunner().invoke(cli.main, ["encode", "javascript:alert(1)", "--out", str(out)])
    assert result.exit_code != 0
    assert not out.exists()


def test_install_autostart_and_uninstall(home: Path) -> None:
    runner = CliRunner()

    result = runner.invoke(cli.main, ["install-autostart"])
    assert result.exit_code == 0, result.output
    assert autostart.is_installed(home)

    result = runner.invoke(cli.main, ["install-autostart", "--uninstall"])
    assert result.exit_code == 0, result.output
    assert not autostart.is_installed(home)


def test_autostart_module_linux_with_home(tmp_path: Path) -> None:
    assert not autostart.is_installed(tmp_path, system="Linux")
    path = autostart.install(tmp_path, system="Linux")
    assert path == tmp_path / ".config" / "autostart" / "baudspectrum.desktop"
    text = path.read_text(encoding="utf-8")
    assert "Exec=" in text and "listen" in text and "--daemon" in text
    assert autostart.is_installed(tmp_path, system="Linux")
    assert autostart.uninstall(tmp_path, system="Linux")
    assert not autostart.is_installed(tmp_path, system="Linux")
    assert not autostart.uninstall(tmp_path, system="Linux")


def test_autostart_module_macos_and_windows_paths(tmp_path: Path) -> None:
    mac = autostart.install(tmp_path, system="Darwin")
    assert mac == tmp_path / "Library" / "LaunchAgents" / "com.baudspectrum.listen.plist"
    assert b"com.baudspectrum.listen" in mac.read_bytes()

    win = autostart.install(tmp_path, system="Windows")
    assert win.suffix in {".bat", ".vbs"}
    assert "Startup" in win.parts
    assert autostart.uninstall(tmp_path, system="Windows")

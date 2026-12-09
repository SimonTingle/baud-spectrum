"""Login autostart entry for the headless listener (``listen --daemon``).

Linux:   ~/.config/autostart/baudspectrum.desktop
macOS:   ~/Library/LaunchAgents/com.baudspectrum.listen.plist
Windows: <Startup folder>/baudspectrum.vbs (starts the listener without a console)

``home`` defaults to the user's home directory; tests pass a temporary one.
``system`` defaults to ``platform.system()`` and can be overridden to exercise the
other platforms' file layouts.
"""

from __future__ import annotations

import platform
import plistlib
import shutil
import sys
from pathlib import Path

LABEL = "com.baudspectrum.listen"
_DESKTOP_NAME = "baudspectrum.desktop"
_PLIST_NAME = f"{LABEL}.plist"
_VBS_NAME = "baudspectrum.vbs"
_WIN_STARTUP = Path("AppData/Roaming/Microsoft/Windows/Start Menu/Programs/Startup")


def _command() -> list[str]:
    """Argv that starts the headless listener, for the installed program."""
    if getattr(sys, "frozen", False):
        return [sys.executable, "listen", "--daemon"]
    exe = shutil.which("baudspectrum")
    if exe:
        return [exe, "listen", "--daemon"]
    return [sys.executable, "-m", "baudspectrum", "listen", "--daemon"]


def _entry_path(home: Path, system: str) -> Path:
    if system == "Linux":
        return home / ".config" / "autostart" / _DESKTOP_NAME
    if system == "Darwin":
        return home / "Library" / "LaunchAgents" / _PLIST_NAME
    if system == "Windows":
        return home / _WIN_STARTUP / _VBS_NAME
    raise NotImplementedError(f"autostart not supported on {system!r}")


def _desktop_text(argv: list[str]) -> str:
    exec_line = " ".join(_quote_posix(a) for a in argv)
    return (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=baud-spectrum listener\n"
        f"Exec={exec_line}\n"
        "Terminal=false\n"
        "X-GNOME-Autostart-enabled=true\n"
    )


def _quote_posix(arg: str) -> str:
    if arg and all(c.isalnum() or c in "/._-=" for c in arg):
        return arg
    return '"' + arg.replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$") + '"'


def _plist_bytes(argv: list[str]) -> bytes:
    return plistlib.dumps(
        {"Label": LABEL, "ProgramArguments": argv, "RunAtLoad": True},
        fmt=plistlib.FMT_XML,
    )


def _vbs_text(argv: list[str]) -> str:
    cmd = " ".join(f'""{a}""' if " " in a else a for a in argv)
    return f'CreateObject("WScript.Shell").Run "{cmd}", 0, False\r\n'


def _content(argv: list[str], system: str) -> bytes:
    if system == "Linux":
        return _desktop_text(argv).encode("utf-8")
    if system == "Darwin":
        return _plist_bytes(argv)
    return _vbs_text(argv).encode("utf-8")


def install(home: Path | None = None, system: str | None = None) -> Path:
    """Write the autostart entry for this platform and return its path."""
    home = home or Path.home()
    system = system or platform.system()
    path = _entry_path(home, system)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_content(_command(), system))
    return path


def uninstall(home: Path | None = None, system: str | None = None) -> bool:
    """Remove the autostart entry. Returns True if a file was removed."""
    home = home or Path.home()
    system = system or platform.system()
    path = _entry_path(home, system)
    if path.exists():
        path.unlink()
        return True
    return False


def is_installed(home: Path | None = None, system: str | None = None) -> bool:
    """True if the autostart entry for this platform exists."""
    home = home or Path.home()
    system = system or platform.system()
    try:
        return _entry_path(home, system).exists()
    except NotImplementedError:
        return False

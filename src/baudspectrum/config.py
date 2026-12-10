"""User configuration: YAML file loaded into a :class:`Config` dataclass."""

from __future__ import annotations

from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

import platformdirs
import yaml

APP_NAME = "baudspectrum"


def default_config_path() -> Path:
    return Path(platformdirs.user_config_dir(APP_NAME)) / "config.yaml"


def _default_history_path() -> Path:
    return Path(platformdirs.user_data_dir(APP_NAME)) / "history.json"


def _default_log_path() -> Path:
    return Path(platformdirs.user_log_dir(APP_NAME)) / "baudspectrum.log"


@dataclass
class Config:
    mode: str = "auto"
    speed: str = "turbo"
    device: int | str | None = None
    visual: str = "border"
    theme: bool = True
    trust: str = "tofu"
    dedupe_s: float = 30.0
    min_interval_s: float = 5.0
    # v3 multi-pass: silence after which a message is abandoned. None (default) = automatic
    # from the header (max(30 s, 1.3 x REPEATS x pass airtime + 5 s)); a value is a floor.
    budget_s: float | None = None
    beep: bool = True
    history_path: Path = field(default_factory=_default_history_path)
    log_path: Path = field(default_factory=_default_log_path)


_PATH_KEYS = frozenset({"history_path", "log_path"})
_FIELD_NAMES = frozenset(f.name for f in fields(Config))


def load(path: Path | None = None) -> Config:
    """Load configuration from YAML.

    If ``path`` is given it must exist. Otherwise the default user config file is
    used when present, and built-in defaults apply when it is absent.
    Unknown keys raise :class:`ValueError` so typos are not silently ignored.
    """
    if path is None:
        path = default_config_path()
        if not path.exists():
            return Config()
    elif not path.exists():
        raise FileNotFoundError(path)

    raw: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
    if raw is None:
        return Config()
    if not isinstance(raw, dict):
        raise ValueError(f"{path}: top level must be a mapping")

    unknown = sorted(str(k) for k in raw if k not in _FIELD_NAMES)
    if unknown:
        raise ValueError(f"{path}: unknown config keys: {', '.join(unknown)}")

    values: dict[str, Any] = {}
    for key, value in raw.items():
        if key in _PATH_KEYS and value is not None:
            value = Path(str(value)).expanduser()
        values[key] = value
    return Config(**values)

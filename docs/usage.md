# baud-spectrum usage

## Installation

Requires Python 3.11 or newer.

```sh
pip install -e .            # runtime
pip install -e ".[dev]"     # plus pytest, ruff, mypy, pyright, pyinstaller
```

Audio uses `sounddevice`, which needs PortAudio:

- **Windows and macOS**: the wheels bundle PortAudio. If the import still fails on macOS, run `brew install portaudio`.
- **Debian / Ubuntu**: `sudo apt install libportaudio2`
- **Fedora**: `sudo dnf install portaudio`

The GUI needs tkinter. On Debian / Ubuntu, install `python3-tk`.

## CLI

### `baudspectrum encode URL`

Encode a payload as audio. With no `--out`, `--export` or `--play`, the burst is shown in the terminal UI animation (`tui.run_encode`) and not saved.

| Option | Values | Default | Meaning |
|--------|--------|---------|---------|
| `TEXT` | string | required | The payload. URLs are passed through `security.validate` first; other types are checked by their own rules (see `security.md` section 9) |
| `--type` | `url`, `text`, `wifi`, `vcard` | `url` | Payload type. `text` is UTF-8; `wifi` is `WIFI:T:<auth>;S:<ssid>;P:<pass>;;`; `vcard` is vCard 3.0 with `BEGIN`/`VERSION`/`END` lines and only `FN`, `TEL`, `EMAIL`, `ORG`, `URL`, `NOTE` properties |
| `--mode` | `spectrum`, `afsk`, `ultrasonic` | config `mode` (`auto` is treated as `spectrum`) | Modem family |
| `--speed` | `rom`, `turbo`, `hyper` | config `speed` | Spectrum speed (ignored for AFSK and ultrasonic) |
| `--out` | path to `.wav` | none | Write a WAV file |
| `--play` | flag | off | Play through the default output device |
| `--export` | `tap`, `tzx`, `cdt` | none | Write a tape file (requires `--export-path`) |
| `--export-path` | path | none | Destination for `--export` |
| `--visual` | `bar`, `border`, `wave` | config `visual` | Progress visual in the terminal UI |
| `--no-theme` | flag | off | Skip the boot screen |
| `--sim-noise` | SNR in dB | none | Add white noise at this SNR via `sim.degrade` (testing) |
| `--sim-wow` | percent | `0` | Apply `sim.degrade` with wow (testing) |

Examples:

```sh
baudspectrum encode "https://example.com/" --out hello.wav
baudspectrum encode "https://example.com/" --speed hyper --play
baudspectrum encode "https://example.com/" --export tzx --export-path hello.tzx
baudspectrum encode "https://example.com/" --sim-noise 12 --sim-wow 1 --out test.wav

baudspectrum encode --type text "Meet at the bridge, 9pm" --out text.wav
baudspectrum encode --type wifi "WIFI:T:WPA;S:Home;P:secret;;" --out wifi.wav
baudspectrum encode --type vcard $'BEGIN:VCARD\nVERSION:3.0\nFN:Ada Lovelace\nTEL:+441234567890\nEND:VCARD' --out card.wav
```

Only URLs are ever opened by the listener. `text`, `wifi` and `vcard` are shown and logged on the receiving side and nothing else happens (see `security.md` section 9).

### `baudspectrum listen`

Listen on an audio input and open decoded URLs. Non-URL payloads (text, wifi, vcard) are logged as `decoded <TYPE> payload (not opened)` and shown in the UI, but never opened or acted on.

| Option | Meaning |
|--------|---------|
| `--device X` | Input device: integer index or name substring. Overrides `device` in config |
| `--daemon` | Headless listener: no UI, output goes to the log only. Opens trusted domains; untrusted URLs are logged as pending and not opened (see `security.md` section 7) |
| `--gui` | Open the tkinter window instead of the terminal UI. Mutually exclusive with `--daemon` |
| `--config PATH` | Use this YAML file. Must exist |
| `--verbose` | Log at DEBUG level to the log file |

The listener's mode and speed come from the config file (`mode`, `speed`). `listen` has no CLI flags for them.

### `baudspectrum install-autostart [--uninstall]`

Write or remove the login entry that runs `listen --daemon`:

| OS | Location |
|----|----------|
| Linux | `~/.config/autostart/baudspectrum.desktop` |
| macOS | `~/Library/LaunchAgents/com.baudspectrum.listen.plist` |
| Windows | Startup folder, `baudspectrum.vbs` (runs without a console) |

The first `listen --daemon` installs this entry automatically, once. A marker file beside the config records that the question has been settled, so later runs do not reinstall it after `--uninstall`.

## Configuration

Configuration is YAML. The defaults apply when no file exists.

Default location: `platformdirs.user_config_dir("baudspectrum") / "config.yaml"`. On Linux this is `~/.config/baudspectrum/config.yaml`. Use `--config PATH` to load another file. A path that does not exist is an error.

Unknown keys are an error, so typos are caught. `config.example.yaml` in the repository root lists every key with its default.

| Key | Type | Default | Meaning |
|-----|------|---------|---------|
| `mode` | `auto`, `spectrum`, `afsk`, `ultrasonic` | `auto` | Signal family to listen for. `auto` uses the detector |
| `speed` | `rom`, `turbo`, `hyper` | `turbo` | Spectrum speed for encoding and for listening when `mode` is `spectrum` |
| `device` | int, string or null | `null` | Audio input device. `null` is the system default |
| `visual` | `bar`, `border`, `wave` | `border` | Visual feedback style |
| `theme` | bool | `true` | Show the boot screen at start-up |
| `trust` | string | `tofu` | `tofu` trusts each domain after one confirmation. Any other value confirms every URL |
| `dedupe_s` | float | `30` | Ignore a URL already decoded within this many seconds |
| `min_interval_s` | float | `5` | Minimum seconds between two browser opens |
| `beep` | bool | `true` | Beep when a URL opens |
| `history_path` | path | `~/.local/share/baudspectrum/history.json` on Linux | Opened-URL history (JSON lines). `trusted.txt` is kept beside it |
| `log_path` | path | `~/.cache/baudspectrum/log/baudspectrum.log` on Linux | Rotating log file, 1 MB x 3 |

`~` is expanded in path values.

Example:

```yaml
mode: spectrum
speed: hyper
device: "USB Audio"
trust: tofu
dedupe_s: 60
```

## Python API

### Encode and decode a file

```python
import numpy as np

from baudspectrum.codec import framing, prefix
from baudspectrum.codec.types import Mode
from baudspectrum.io import wav
from baudspectrum.modem import spectrum
from baudspectrum.rx import security

url = security.validate("https://example.com/")
frame = framing.build(prefix.encode(url), Mode.SPECTRUM_TURBO)
wav.write("hello.wav", spectrum.modulate(frame, "turbo"))

x, sr = wav.read("hello.wav")
x = np.concatenate([np.zeros(4410, np.float32), x, np.zeros(4410, np.float32)])
d = spectrum.Demod(sr)
for raw in d.feed(x) + d.flush():
    parsed = framing.parse(raw)
    if parsed is not None:
        print(prefix.decode(parsed.payload))
```

Pad with silence before decoding, as the tests do. The demodulator needs a few milliseconds of lead-in to settle its filters.

### Export to tape

```python
from baudspectrum.io import tape

tape.export(frame, "tzx", "hello.tzx", speed="turbo")  # also "tap" and "cdt"
```

### Terminal UI and GUI

```python
from baudspectrum import config
from baudspectrum.ui import gui, tui

cfg = config.load()
tui.run_listen(cfg)  # Rich terminal listener
gui.run(cfg)  # tkinter window: encode, play, save, listen, confirm
```

## Web decoder

The browser app in `web/` decodes and encodes entirely in the page, with nothing uploaded. See `web.md` for usage, deployment and tests.

Decoding in the web app is not bit-identical to the Python decoder: its band-pass low corner is 300 Hz (Python: 100 Hz).

## Tests

```sh
pytest
```

Tests run in memory. They need no audio hardware, network or browser. `tests/test_noise_matrix.py` round-trips each mode through simulated noise and wow.

A PyInstaller spec, `baudspectrum.spec`, builds a single-file executable: `pyinstaller --noconfirm baudspectrum.spec`.

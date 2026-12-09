# baud-spectrum

Encode a web address as tape-style audio. Play it from any device, and a computer listening on its microphone decodes the address and opens it in the browser.

## The retro idea

Home computers of the early 1980s saved programs to ordinary cassette tape. A ZX Spectrum loaded them with a pilot tone, a sync pulse, and pulse-width-coded bits. baud-spectrum uses the same pulse format to carry a URL. The audio sounds like a Spectrum loading a tape.

Two other modems are included: a Bell 202 style AFSK, and an ultrasonic FSK (18 to 19.5 kHz) that is hard for most people to hear.

## Features

| Mode | Signal | Raw rate (random data) |
|------|--------|------------------------|
| `SPECTRUM_ROM` | Spectrum pulse, original speed | about 1.36 kbit/s |
| `SPECTRUM_TURBO` | Spectrum pulse, 2x (default) | about 2.73 kbit/s |
| `SPECTRUM_HYPER` | Spectrum pulse, 3x | about 4.09 kbit/s |
| `AFSK` | Bell 202, 1200 baud, mark 1200 Hz, space 2200 Hz | 1200 baud |
| `ULTRASONIC` | FSK, 600 baud, mark 18000 Hz, space 19500 Hz | 600 baud |

- **Integrity**: Reed-Solomon RS(255,223) with 32 parity bytes per block, CRC-16/CCITT-FALSE, and a magic/version/mode header.
- **Compact URLs**: common fragments (`https://www.`, `.com/`, `index.html`, and others) are sent as single bytes.
- **Double burst**: each transmission is sent twice. The receiver uses the first copy that passes CRC.
- **Auto-detect**: the listener recognises the mode from the pilot tone.
- **Strict validation**: only `http` and `https` URLs with plain hostnames are accepted. See [docs/security.md](docs/security.md).
- **Trust on first use**: the first URL on each domain asks for confirmation, then opens silently.
- **Interfaces**: a Rich terminal UI and a tkinter GUI. The web decoder runs in any browser.
- **Tape export**: TAP, TZX and CDT files for real hardware or emulators.
- **Web decoder**: `web/index.html` decodes WAV recordings or listens on the microphone, with no install.

The CLI (`encode`, `listen`, `install-autostart`) is implemented, including a headless `listen --daemon` that opens only trusted domains. See [docs/usage.md](docs/usage.md).

## Installation

Requires Python 3.11 or newer.

```sh
pip install -e .
```

Audio uses `sounddevice`, which needs PortAudio:

- **Windows and macOS**: the wheels include PortAudio. On macOS, if the import fails, run `brew install portaudio`.
- **Debian / Ubuntu**: `sudo apt install libportaudio2`
- **Fedora**: `sudo dnf install portaudio`

The GUI needs tkinter (`python3-tk` on Debian / Ubuntu).

For development: `pip install -e ".[dev]"`.

## Quickstart

Encode a URL to a WAV file and decode it again, from Python:

```python
import numpy as np
from baudspectrum.codec import framing, prefix
from baudspectrum.codec.types import Mode
from baudspectrum.io import wav
from baudspectrum.modem import spectrum
from baudspectrum.rx import security

url = security.validate("https://example.com/")
wav.write("hello.wav", spectrum.modulate(framing.build(prefix.encode(url), Mode.SPECTRUM_TURBO)))

x, sr = wav.read("hello.wav")
x = np.concatenate([np.zeros(4410, np.float32), x, np.zeros(4410, np.float32)])
d = spectrum.Demod(sr)
for raw in d.feed(x) + d.flush():
    frame = framing.parse(raw)
    if frame is not None:
        print(prefix.decode(frame.payload))   # https://example.com/
```

The same work from the command line:

```sh
baudspectrum encode "https://example.com/" --out hello.wav
baudspectrum listen              # terminal UI; add --gui for the window
```

Listening mode and speed are set in the config file (`mode`, `speed`); see [config.example.yaml](config.example.yaml).

## Robustness

Measured with `sim.degrade` on one 61-character URL (26-byte payload), 10 seeds per cell. SNR is measured over the whole clip, including the pilot.

| Mode | 12 dB, no wow | 12 dB, 1 % wow | 20 dB, 1 % wow |
|------|---------------|----------------|----------------|
| ROM | 9 / 10 | 10 / 10 | 10 / 10 |
| TURBO | 10 / 10 | 10 / 10 | 10 / 10 |
| HYPER | 9 / 10 | 10 / 10 | 10 / 10 |
| AFSK | 10 / 10 | 10 / 10 | 10 / 10 |
| ULTRASONIC | 10 / 10 | 0 / 10 | 0 / 10 |

Ultrasonic does not yet tolerate wow: it failed in a 3-seed check at 0.1 % wow. The Spectrum modes decode at 12 dB in most, but not all, trials. `pytest` covers clean round trips, and `tests/test_noise_matrix.py` round-trips the Spectrum modes and AFSK through SNR 14 to 30 dB and wow up to 3 %.

## Documentation

- [docs/protocol.md](docs/protocol.md): byte and timing specification.
- [docs/usage.md](docs/usage.md): CLI, configuration keys and Python API.
- [docs/security.md](docs/security.md): validation, trust, rate limits and the threat model.
- [config.example.yaml](config.example.yaml): every configuration key with its default.

## Licence

GNU General Public Licence v3. See [LICENSE](LICENSE).

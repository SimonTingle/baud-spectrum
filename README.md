```text
▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓
░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░
▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓
░░░░                                                            ░░░░
▓▓▓▓                 BAUD-SPECTRUM  tape loader                 ▓▓▓▓
░░░░                                                            ░░░░
▓▓▓▓                                                            ▓▓▓▓
░░░░                                                            ░░░░
▓▓▓▓                                                            ▓▓▓▓
░░░░                                                            ░░░░
▓▓▓▓                                                            ▓▓▓▓
░░░░                                                            ░░░░
▓▓▓▓                                                            ▓▓▓▓
░░░░    h t t p : / / w w w . s i m o n t i n g l e . c o m     ░░░░
▓▓▓▓                                                            ▓▓▓▓
░░░░                                                            ░░░░
▓▓▓▓                    Program: simontingle                    ▓▓▓▓
░░░░                                                            ░░░░
▓▓▓▓                                                            ▓▓▓▓
░░░░                                                            ░░░░
▓▓▓▓                                                            ▓▓▓▓
░░░░                                                            ░░░░
▓▓▓▓                                                            ▓▓▓▓
░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░
▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓
░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░░

![baud-spectrum tape loader screen](docs/loading.png)

# baud-spectrum

Encode a web address (or other short text) as tape-style audio. Play it from any device, and a computer listening on its microphone decodes it. A URL is opened in the browser after you confirm it.

## The retro idea

Home computers of the early 1980s saved programs to ordinary cassette tape. A ZX Spectrum loaded them with a pilot tone, a sync pulse, and pulse-width-coded bits. baud-spectrum uses the same pulse format to carry a payload. The audio sounds like a Spectrum loading a tape.

Two other modems are included: a Bell 202 style AFSK, and an ultrasonic FSK (18 to 19.5 kHz) that is hard for most people to hear.

## Features

| Mode | Use | Signal | Rate |
|------|-----|--------|------|
| `ACOUSTIC_FAST` | Speaker → mic, close range | 64-tone MFSK, chirp sync, guard intervals | about 71 bytes/s |
| `ACOUSTIC_BALANCED` | Speaker → mic (web default) | same, longer symbols | about 35 bytes/s |
| `ACOUSTIC_ROBUST` | Speaker → mic, echoey rooms | same, longest symbols | about 17 bytes/s |
| `ACOUSTIC_ULTRA_FAST` | Speaker → mic, near-silent | same design at 18.5–21 kHz | about 55 bytes/s |
| `ACOUSTIC_ULTRA_ROBUST` | Speaker → mic, near-silent | same, longer symbols | about 26 bytes/s |
| `SPECTRUM_ROM` | Cable / WAV only | Spectrum pulse, original speed | about 1.36 kbit/s |
| `SPECTRUM_TURBO` | Cable / WAV only | Spectrum pulse, 2x (CLI default) | about 2.73 kbit/s |
| `SPECTRUM_HYPER` | Cable / WAV only | Spectrum pulse, 3x | about 4.09 kbit/s |
| `AFSK` | Cable / WAV only | Bell 202, 1200 baud, mark 1200 Hz, space 2200 Hz | 1200 baud |
| `ULTRASONIC` | Cable / WAV only | FSK, 600 baud, mark 18000 Hz, space 19500 Hz | 600 baud |

**Speaker to microphone:** use an `ACOUSTIC` mode. Room echo smears the Spectrum pulses and single-tone FSK, so those modes do not decode from a speaker (confirmed with a real MacBook → iPhone test and `tools/room_sim.py`). They stay for audio cables, WAV files and TZX/TAP/CDT tape emulators. Acoustic balanced and robust have decoded a 260-character message from a MacBook speaker to an iPhone.

- **Typed payloads (protocol v2)**: URL, TEXT, WIFI (`WIFI:T:...;S:...;P:...;;`) and VCARD (vCard 3.0). Only URLs are ever opened. The others are shown and logged. See [docs/protocol.md](docs/protocol.md).
- **Integrity**: Reed-Solomon RS(255,223) with 32 parity bytes per block, CRC-16/CCITT-FALSE, and a magic/version/mode/type header. Protocol v1 frames still decode.
- **Size limits**: URLs up to 256 characters after validation. Other types up to 1024 bytes of UTF-8.
- **Compact URLs**: common fragments (`https://www.`, `.com/`, `index.html`, and others) are sent as single bytes.
- **Double burst**: each cable/WAV-mode transmission is sent twice (acoustic modes send once, with erasure-aware RS). The receiver uses the first copy that passes CRC.
- **Auto-detect**: the listener recognises the mode from the pilot tone.
- **Strict validation**: only `http` and `https` URLs with plain hostnames are accepted. See [docs/security.md](docs/security.md).
- **Trust on first use**: the first URL on each domain asks for confirmation, then opens silently.
- **Interfaces**: a Rich terminal UI, a tkinter GUI, and the [web app](#web-app).
- **Tape export**: TAP, TZX and CDT files for real hardware or emulators (Spectrum modes).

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
        print(prefix.decode(frame.payload))  # https://example.com/
```

The same work from the command line:

```sh
baudspectrum encode "https://example.com/" --out hello.wav
baudspectrum encode "Hello from tape" --type text --out hello.wav
baudspectrum encode "WIFI:T:WPA;S:Home;P:secret;;" --type wifi --out wifi.wav
baudspectrum listen              # terminal UI; add --gui for the window
```

`--type` is `url` (default), `text`, `wifi` or `vcard`. `--mode` selects `spectrum`, `afsk` or `ultrasonic`.

Listening mode and speed are set in the config file (`mode`, `speed`); see [config.example.yaml](config.example.yaml).

## Web app

The web app lives in `web/` and runs in any modern browser with no install and no build step. It is plain static files: `index.html`, `style.css`, `core.js` (the DSP and codec, shared with Python by cross-checked tests) and `app.js` (the DOM).

- **Listen**: one tap on "TAP TO LISTEN" starts the microphone and keeps listening. Echo cancellation, noise suppression and auto gain are turned off so the tape signal is not altered.
- **Live visuals**: bars, scope or stripes, chosen from the menu and remembered. A mode and level meter is always shown.
- **Log**: decoded messages, newest first, kept in local storage (last 100). Clear and copy buttons.
- **Decoded items**: URLs are shown as a link and need confirmation before they open; trusted domains are remembered. Text is shown as plain text. WIFI shows the SSID, authentication type and password, and takes no action. VCARD shows its fields and can be downloaded as `.vcf`.
- **QR code**: a QR code of the decoded URL, generated in the page.
- **Feedback**: a beep and a short vibration on each successful decode.
- **WAV drop zone**: drop a recording on the page to decode it.
- **Encode tab**: choose type, text and mode, then play the audio or download it as WAV.
- **Deploy**: see [Deployment](#deployment).

Tests: `node web/test_core.mjs` (needs Python with `baudspectrum` installed for the cross-checks).

## Deployment

1. **Domain and DNS.** The canonical host is read from `web/index.html` (currently `baud.simontingle.com`). `set_domain.mjs` has no default; to change it, run `node deploy/set_domain.mjs <host>`. It rewrites `index.html`, `robots.txt`, `sitemap.xml` and `.well-known/security.txt`. Then check `web/manifest.webmanifest` and the `Contact` and `Canonical` lines in `security.txt` by eye. Point the DNS record for the host at your server.
2. **CapRover (Docker Swarm), recommended.** `captain-definition` builds `deploy/Dockerfile`.
   - Create an app. Under **HTTP Settings**, set the container HTTP port to **8080**, then enable **HTTPS** and **Force HTTPS**. Browsers only allow the microphone over HTTPS.
   - Deploy with `caprover deploy` from the repo root, or connect the GitHub repo and branch in the app's **Deployment** tab.
   - CapRover has no read-only setting in its UI. The image runs as uid 101 and writes only under `/tmp`. For a read-only root filesystem with a `/tmp` tmpfs, use a Swarm service spec or stack file with `read_only: true` and `tmpfs: [/tmp]`. See [deploy/README-security.md](deploy/README-security.md).
   - No separate health endpoint: nginx itself is the check (CapRover/Swarm see the container as up while nginx runs).
3. **Local test.** The authors have never run this `docker build`, so check it first:

   ```sh
   docker build -f deploy/Dockerfile -t baud-web .
   docker run --rm -p 8080:8080 --read-only --tmpfs /tmp baud-web
   curl -i localhost:8080/
   ```

4. **GitHub Pages (alternative).** In **Settings → Pages**, set **Source** to **GitHub Actions**. `.github/workflows/pages.yml` uploads `web/` on push to `main`. It does not run `deploy/build.mjs` and does not set the nginx security headers (CSP, HSTS, Permissions-Policy and the rest). Use CapRover if you need them.
5. **After deploy.**
   - Check the headers at [securityheaders.com](https://securityheaders.com).
   - Submit the apex domain at [hstspreload.org](https://hstspreload.org) only after the site has been served over HTTPS for a while. Preload is hard to undo.
   - Submit `https://<host>/sitemap.xml` in Google Search Console and Bing Webmaster Tools.
   - Run `https://<host>/` through Google's Rich Results Test.
   - Open the page over HTTPS, tap **TAP TO LISTEN** and allow the microphone.
6. **Tests before deploy.**

   ```sh
   pytest
   node web/test_core.mjs
   node tests_web/test_web.mjs
   node tests_web/test_seo.mjs
   ```

   `test_core.mjs` needs Python with `baudspectrum` installed. `test_web.mjs` needs Playwright and Chromium.

## Robustness

Spectrum modes are checked with `sim.degrade` (white noise at a given SNR, measured over the whole clip including the pilot, plus wow/flutter):

- `tests/test_spectrum_snr.py`: ROM, TURBO and HYPER decode 20 of 20 seeds at 12 dB SNR, with 0 % and 1 % wow.
- `tests/test_noise_matrix.py`: round trips for all five modes at SNR 30, 20 and 14 dB, with 0, 1 and 3 % wow. Ultrasonic decodes at 14 dB with up to 3 % wow.

`pytest` covers clean round trips. Run `pytest tests/test_noise_matrix.py` for the channel matrix.

## Documentation

- [docs/protocol.md](docs/protocol.md): byte and timing specification, including payload types.
- [docs/usage.md](docs/usage.md): CLI, configuration keys and Python API.
- [docs/security.md](docs/security.md): validation, trust, rate limits and the threat model.
- [docs/WEB_PLAN.md](docs/WEB_PLAN.md): web app design notes.
- [Deployment](#deployment): domain, hosting and the checklist before going live.
- [config.example.yaml](config.example.yaml): every configuration key with its default.

## Licence

GNU General Public Licence v3. See [LICENSE](LICENSE).

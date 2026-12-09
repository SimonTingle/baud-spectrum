# baud-spectrum — Build Spec (shared context for all build tasks)

Encode URLs as retro ZX Spectrum-style tape audio (plus AFSK/ultrasonic modes); listen on mic, decode, open in browser.

## Global rules
- Python ≥3.11, package `baudspectrum` in `src/`. Licence GPL-3.0. Sample rate 44100, mono float32 in [-1,1].
- Deps: numpy, scipy, sounddevice, soundfile, reedsolo, rich, pyyaml, click, platformdirs. Dev: pytest, ruff, mypy, pyright, pyinstaller.
- Full type hints; must pass `ruff check`, `ruff format --check`, `mypy src`, `pyright src`.
- Tests: pytest, in-memory only (no audio hardware, no network, no browser). Max URL in tests 256 chars.
- Only touch files your task owns. Don't change public signatures below; if one is truly unworkable, note it in your final report.

## Protocol (authoritative)
### Payload
1. `security.validate(url)` → strict sanitise: strip whitespace/control chars, scheme must be http/https, IDNA-encode host, percent-encode non-ASCII, len ≤256 → else `InvalidURL`.
2. `prefix.encode`: greedy longest match, ASCII 0x20–0x7E kept verbatim, codes 0x80+ replace substrings:
   `0x80 https://www.` `0x81 https://` `0x82 http://www.` `0x83 http://` `0x84 .com/` `0x85 .com` `0x86 .org/` `0x87 .org` `0x88 .net/` `0x89 .net` `0x8A .co.uk/` `0x8B .co.uk` `0x8C .io/` `0x8D .io` `0x8E youtube.com/watch?v=` `0x8F github.com/` `0x90 index.html` `0x91 ?utm_source=`. Unknown byte ≥0x80 on decode → `ValueError`.

### Frame (bytes)
`core = MAGIC b"BS" | VERMODE(1) | LEN(1) | PAYLOAD(LEN) | CRC16(2, big-endian)`
- VERMODE: high nibble version=1, low nibble Mode id: 0 SPECTRUM_ROM, 1 SPECTRUM_TURBO, 2 SPECTRUM_HYPER, 3 AFSK, 4 ULTRASONIC.
- CRC16-CCITT-FALSE (poly 0x1021, init 0xFFFF) over VERMODE..PAYLOAD.
- `fec.protect(core)` = `reedsolo.RSCodec(32)` encode (auto-chunks at 255). `fec.recover` returns core or None.
- Transmission = burst sent **twice**, 0.2 s silence between, each with its own pilot. Receiver uses first copy that passes CRC; dedupes identical second copy.

### Spectrum modulation (pulse-width, square wave ±0.8, light 2nd-order LPF at 12 kHz)
Timings in Z80 T-states @3.5 MHz (samples = T·44100/3.5e6), divided by speed factor rom=1, turbo=2, hyper=3:
- Pilot half-pulse 2168 T, fixed duration 0.5 s (any speed).
- Sync: half-pulses 667 T then 735 T.
- Bit 0 = two half-pulses of 855 T; bit 1 = two half-pulses of 1710 T. Bytes MSB first.
- End: one 945 T half-pulse then 0.1 s silence.
- Each half-pulse toggles level (starting +0.8). Accumulate fractional samples (no drift).
**Demod**: 4th-order Butterworth bandpass 300 Hz–(12 kHz rom / 16 kHz turbo+hyper), AGC, zero-crossing detection with hysteresis (±0.05 after AGC), half-pulse length measurement. Calibrate scale from mean pilot half-pulse length (absorbs wow/speed error); threshold bit0/bit1 at 1282 T-equivalent; pair half-pulses into bits. Sync = first half-pulse shorter than 0.4×pilot after ≥200 pilot pulses. Frame ends on ≥5 ms silence or invalid pulse; emit collected bytes.

### AFSK (Bell 202): mark 1200 Hz = 1, space 2200 Hz = 0, 1200 baud, phase-continuous. UART per byte: start 0, 8 data LSB first, stop 1. Pilot 0.5 s mark, then sync bytes `0x2D 0xD4`, then frame bytes, then 0.1 s mark. Demod: Goertzel per bit window with clock recovery on transitions.
### ULTRASONIC: same as AFSK but mark 18000 Hz, space 19500 Hz, 600 baud.
### Auto-detect: `Detector` watches pilot: Spectrum pilot ≈808 Hz rom / 1615 turbo / 2423 hyper (from half-pulse length), 1200 Hz steady tone with no 808/1615 → AFSK (ambiguous with nothing), dominant 18 kHz → ULTRASONIC. Returns Mode.

## Public API (fixed)
```python
# baudspectrum/codec/types.py
class Mode(IntEnum): SPECTRUM_ROM=0; SPECTRUM_TURBO=1; SPECTRUM_HYPER=2; AFSK=3; ULTRASONIC=4
@dataclass(frozen=True) class Frame: mode: Mode; payload: bytes
# codec
prefix.encode(url: str) -> bytes ; prefix.decode(b: bytes) -> str
fec.protect(b: bytes) -> bytes ; fec.recover(b: bytes) -> bytes | None
framing.crc16(b: bytes) -> int
framing.build(payload: bytes, mode: Mode) -> bytes   # returns fec-protected bytes
framing.parse(data: bytes) -> Frame | None           # fec.recover + magic + crc check
# modem — every modulator: (frame_bytes) -> np.ndarray float32 (ONE burst incl pilot+tail)
spectrum.modulate(frame: bytes, speed: Literal["rom","turbo","hyper"]="turbo", sr: int=44100) -> np.ndarray
class spectrum.Demod: __init__(self, sr: int=44100); feed(self, chunk: np.ndarray) -> list[bytes]; flush(self) -> list[bytes]
afsk.modulate(frame: bytes, sr: int=44100) -> np.ndarray ; class afsk.Demod (same interface)
ultrasonic.modulate(frame: bytes, sr: int=44100) -> np.ndarray ; class ultrasonic.Demod (same)
class detect.Detector: __init__(self, sr: int=44100); feed(self, chunk) -> Mode | None; reset(self)
class agc.AGC: __init__(self, target: float=0.5, attack: float=0.01, release: float=0.5, sr: int=44100); process(self, chunk) -> np.ndarray
sim.degrade(x: np.ndarray, snr_db: float=40, wow_pct: float=0, flutter_hz: float=0.5, sr: int=44100, seed: int=0) -> np.ndarray
modem.transmit(url_payload: bytes, mode: Mode) -> np.ndarray   # in modem/__init__.py: build frame, burst x2 with 0.2s gap
modem.receive(x: np.ndarray, sr: int=44100) -> Frame | None    # offline: detect → demod → parse (tries all modes if detect fails)
# io
audio.devices() -> list[dict] ; audio.play(x, sr=44100, device: int|str|None=None) -> None
audio.stream(device: int|str|None=None, sr=44100, blocksize=2048) -> AsyncIterator[np.ndarray]
wav.write(path, x, sr=44100) ; wav.read(path) -> tuple[np.ndarray, int]   # read resamples to mono float32
tape.export(frame: bytes, fmt: Literal["tap","tzx","cdt"], path, speed="turbo") -> None
#   TAP: block = len(2 LE) + flag 0xFF + data + XOR checksum. TZX/CDT: "ZXTape!\x1A" v1.20, block 0x11 turbo with protocol timings above (CDT identical format).
# rx
security.InvalidURL(Exception) ; security.validate(url: str) -> str ; security.domain(url) -> str
class history.History: __init__(self, path); add(self, url: str, opened: bool); is_trusted(self, domain) -> bool; trust(self, domain)
class opener.Opener: __init__(self, cfg: Config, confirm: Callable[[str], bool]); maybe_open(self, url: str) -> bool
#   TOFU: trusted domain → open via webbrowser.open; untrusted → confirm(url); yes → trust+open. Dedupe same URL 30 s; ≥5 s between opens. Beep on open (ui.cue).
async listener.run(cfg: Config, on_event: Callable[[Event], None], confirm: Callable[[str], bool]) -> None
#   asyncio: audio.stream → AGC → Detector → Demod → framing.parse → prefix.decode → validate → Opener. First URL only per burst pair. Bad CRC: log + discard. Partial frame: try parse on flush; if fails try other copy.
@dataclass Event: kind: Literal["level","mode","bytes","url","error"]; data: object  # 'level' carries spectrum np.ndarray (64 bins)
# config
@dataclass Config: mode: str="auto"; speed: str="turbo"; device: int|str|None=None; visual: str="border"; theme: bool=True; trust: str="tofu"; dedupe_s: float=30; min_interval_s: float=5; beep: bool=True; history_path: Path; log_path: Path
config.load(path: Path | None=None) -> Config   # YAML; default ~ platformdirs user_config_dir("baudspectrum")/config.yaml
log.setup(path: Path, verbose: bool=False) -> logging.Logger  # RotatingFileHandler 1MB x3
# ui
theme.boot_screen(console) ; visuals.render(kind: Literal["bar","border","wave"], progress: float, samples: np.ndarray|None) -> rich renderable
tui.run_listen(cfg) ; tui.run_encode(...)  # Rich Live: decoded text + 64-bin spectrum
gui.run(cfg)  # tkinter: encode box + listen toggle + log + confirm dialog
cue.beep() -> None  # 880 Hz 80 ms via audio.play, silent on failure
# cli (click): baudspectrum encode URL [--mode spectrum|afsk|ultrasonic] [--speed rom|turbo|hyper] [--out f.wav] [--play] [--export tap|tzx|cdt --export-path p] [--visual bar|border|wave] [--no-theme] [--sim-noise SNR --sim-wow PCT]
#                 baudspectrum listen [--device X] [--daemon] [--gui] [--config p] [--verbose]
#                 baudspectrum install-autostart [--uninstall]   (also run once automatically on first `listen --daemon`)
```

## Layout
```
pyproject.toml config.example.yaml README.md LICENSE baudspectrum.spec
src/baudspectrum/{__init__,__main__,cli,config,log}.py
src/baudspectrum/codec/{__init__,types,prefix,fec,framing}.py
src/baudspectrum/modem/{__init__,spectrum,afsk,ultrasonic,detect,agc,sim}.py
src/baudspectrum/io/{__init__,audio,wav,tape}.py
src/baudspectrum/rx/{__init__,listener,opener,security,history}.py
src/baudspectrum/ui/{__init__,theme,tui,visuals,gui,cue}.py
src/baudspectrum/install/{__init__,autostart}.py
web/index.html  docs/{protocol,usage,security}.md  tests/test_*.py
```

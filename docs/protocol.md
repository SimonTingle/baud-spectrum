# baud-spectrum protocol

This document is the byte and timing specification for the implementation in `src/baudspectrum`.
Where the original build spec differs from the code, the code value is given and the difference is noted.

Conventions: all audio is mono float32 in [-1, 1] at 44100 Hz. Z80 timings are in T-states at 3.5 MHz (`T`). Byte order is big-endian unless stated.

## 1. Payload

A v2 frame carries one of four payload types (`codec/types.py: PayloadType`). v1 frames carry no type and are always URLs.

| TYPE | Name | Max bytes | Content |
|------|------|-----------|---------|
| 0 | URL | 256 | Prefix-coded URL, sections 1.1 and 1.2 |
| 1 | TEXT | 1024 | UTF-8 text |
| 2 | WIFI | 1024 | `WIFI:T:<auth>;S:<ssid>;P:<pass>;;` |
| 3 | VCARD | 1024 | vCard 3.0 text |

`codec/payload.py` provides `encode(Payload) -> bytes` and `decode(type, bytes) -> Payload`. Both raise `ValueError` on invalid input. Only URL payloads are ever opened by the listener. The other types are emitted as `text` events and logged.

**TEXT.** Control and format characters (Unicode category `C*`) are removed on encode, except `\n` and `\t`. Decoding rejects any remaining control character. The limit of 1024 applies to the UTF-8 byte length.

**WIFI.** The text must start with `WIFI:` and end with `;;`. It contains exactly three fields in the order `T`, `S`, `P`, separated by unescaped `;`. `T` is `WPA`, `WEP` or `nopass`. `S` is 1 to 32 bytes. `P` is required, and must be non-empty unless `T:nopass`. Inside `S` and `P`, a backslash may escape `\`, `;`, `,`, `:` or `"`. Any other backslash sequence is rejected.

**VCARD.** The text must be `BEGIN:VCARD`, `VERSION:3.0`, one or more property lines, then `END:VCARD`, separated by `\n`. A trailing newline is allowed. Property lines must be uppercase `NAME[;PARAM=value]:value` where `NAME` is one of `FN`, `TEL`, `EMAIL`, `ORG`, `URL` or `NOTE`. `FN` is required. Any other property is rejected.

### 1.1 URL sanitisation (`rx/security.py: validate`)

### 1.1 Sanitisation (`rx/security.py: validate`)

1. Strip leading and trailing whitespace and Unicode category `C*` characters.
2. Reject if empty, or if any control character (category `C*`) remains.
3. Parse with `urllib.parse.urlsplit`. Scheme must be `http` or `https`.
4. Reject any `@` in the network location (no userinfo).
5. Port, if present, must parse as an integer.
6. Host is IDNA-encoded to ASCII and each label must match `[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?`.
7. Path, query and fragment are percent-encoded. Safe characters are `/ ? : @ ! $ & ' ( ) * + , ; = %`. A bare `%` not followed by two hex digits is escaped to `%25`.
8. The output `scheme://host[:port]path[?query][#fragment]` must be at most 256 characters.

### 1.2 URL prefix coding (`codec/prefix.py`)

Encoding is greedy longest-match over the table below. Bytes `0x20`–`0x7E` are kept verbatim. Any other character is an error.

| Code | Text | Code | Text |
|------|------|------|------|
| 0x80 | `https://www.` | 0x8A | `.co.uk/` |
| 0x81 | `https://` | 0x8B | `.co.uk` |
| 0x82 | `http://www.` | 0x8C | `.io/` |
| 0x83 | `http://` | 0x8D | `.io` |
| 0x84 | `.com/` | 0x8E | `youtube.com/watch?v=` |
| 0x85 | `.com` | 0x8F | `github.com/` |
| 0x86 | `.org/` | 0x90 | `index.html` |
| 0x87 | `.org` | 0x91 | `?utm_source=` |
| 0x88 | `.net/` | | |
| 0x89 | `.net` | | |

Decoding maps codes `0x80`–`0x91` back to their text. Printable ASCII is passed through. Any other byte (control bytes, `0x7F`, and unassigned `0x92`–`0xFF`) raises `ValueError`.

Payload length is at most 256 bytes for URLs (never more than 255 after prefix coding). The payload is not padded.

## 2. Frame (core)

Two layouts exist. The encoder always emits v2. The parser accepts both.

**v2** (emitted by `framing.build`):

```
offset  size   field
0       2      MAGIC     "BS" (0x42 0x53)
2       1      VERMODE   high nibble = VERSION (2); low nibble = Mode id
3       1      TYPE      PayloadType (section 1)
4       2      LEN       payload length, big-endian, 0..1024
6       LEN    PAYLOAD
6+LEN   2      CRC16     big-endian, over bytes 2 .. 5+LEN (VERMODE..PAYLOAD)
```

Core length is `8 + LEN`. URL payloads are limited to 256 bytes and other types to 1024.

**v1** (legacy; parse only):

```
offset  size   field
0       2      MAGIC     "BS"
2       1      VERMODE   high nibble = VERSION (1); low nibble = Mode id
3       1      LEN       payload length, 0..255
4       LEN    PAYLOAD   always a URL
4+LEN   2      CRC16     big-endian, over bytes 2 .. 3+LEN
```

Core length is `6 + LEN`. A v1 frame parses as `Frame(mode, payload, ptype=0)`.

Mode ids (`codec/types.py`):

| Id | Mode | Modem |
|----|------|-------|
| 0 | `SPECTRUM_ROM` | Spectrum pulse, 1x |
| 1 | `SPECTRUM_TURBO` | Spectrum pulse, 2x |
| 2 | `SPECTRUM_HYPER` | Spectrum pulse, 3x |
| 3 | `AFSK` | 1200 baud FSK |
| 4 | `ULTRASONIC` | 600 baud FSK |

CRC is CRC-16/CCITT-FALSE: polynomial `0x1021`, initial value `0xFFFF`, no reflection, no final XOR. Check value: `crc16(b"123456789") == 0x29B1`.

The CRC covers VERMODE through PAYLOAD only. MAGIC is not in the CRC; it is checked separately.

Receiver checks, in order: FEC recovery; length at least 6; MAGIC equals `BS`; VERMODE high nibble is 1 or 2; low nibble is a known mode. For v2: length at least 8, TYPE is a known payload type, and the 16-bit LEN equals the actual payload length. For v1: `core[3]` equals the actual payload length. Then the CRC must match. Any failure discards the frame.

## 3. Forward error correction

`codec/fec.py` uses `reedsolo.RSCodec(32)`: Reed-Solomon over GF(2^8), primitive polynomial `0x11D`, first consecutive root 0, 32 parity bytes per block.

The core is split into blocks of at most 223 message bytes. Each block gains 32 parity bytes, so the encoded length is:

```
encoded = core + 32 * ceil(core / 223)
```

Examples (verified): LEN 0 gives 38 bytes; LEN 255 gives 325 bytes. Each block corrects up to 16 byte errors. Uncorrectable input returns `None`.

## 4. Burst and transmission

One **burst** is: pilot, sync, data, end pulse, silence. Each burst carries its own pilot.

A **transmission** is the burst sent twice, with 0.2 s of silence between copies. The receiver uses the first copy that passes CRC. A second identical copy is ignored (see `security.md`).

`modem.transmit(payload, mode, ptype=URL)` builds the v2 frame, modulates one burst and returns the two-burst transmission as float32. `modem.receive(x)` is the offline receiver: it runs the detector first, then tries the detected mode and every other mode until one yields a frame that passes `framing.parse`. The returned `Frame` carries `ptype`. Payloads over the per-type limit are rejected. `modem.encode_url(url, mode)` is unchanged and sends a URL payload.

## 5. Spectrum pulse modem (`modem/spectrum.py`)

### 5.1 Transmit

Square wave at amplitude ±0.8. The level starts at +0.8 and toggles on every half-pulse. Half-pulse boundaries are accumulated in fractional samples, so there is no drift.

Speed factor `k` is 1 (rom), 2 (turbo) or 3 (hyper). A half-pulse of `t` T-states lasts `t / k * sr / 3.5e6` samples.

| Element | Length (T) | Notes |
|---------|-----------|-------|
| Pilot half-pulse | 2168 | Repeated for a fixed 0.5 s, for any speed |
| Sync | 667, then 735 | Two half-pulses |
| Bit 0 | 855, 855 | Two half-pulses |
| Bit 1 | 1710, 1710 | Two half-pulses |
| End | 945 | One half-pulse |
| Tail | 0.1 s silence | Appended after the waveform |

Data bytes are sent MSB first. Bits from each byte are concatenated in order.

After generation the waveform is low-pass filtered with a 2nd-order Butterworth at `min(12000 Hz, 0.45 sr)`.

### 5.2 Pulse frequencies

Pilot period per speed factor, in Hz: rom about 807, turbo about 1614, hyper about 2422 (from `pilot = 3.5e6 * k / (2 * 2168)`).

### 5.3 Receive

1. Band-pass: 4th-order Butterworth, 100 Hz to 16 kHz (the build spec says 300 Hz low; 100 Hz is used so that the low-frequency droop does not create false crossings).
2. AGC (`modem/agc.py`).
3. Zero crossings with hysteresis of ±0.05 after AGC, interpolated to sub-sample time.
4. Half-pulse durations are measured from successive crossings. A gap over 5 ms (`_SILENCE_S`) ends any frame in progress.
5. **Pilot**: pulses within ±25 % of a running mean are counted. Mean is kept over at most 64 samples. After at least 200 pilot pulses, the first pulse shorter than 0.4 x pilot mean is the first sync half-pulse. The second sync half-pulse follows.
6. **Reference**: after sync, `r = pilot_mean * 855 / 2168`. This is the expected bit-0 half-pulse length.
7. **Data**: half-pulses are validated against `0.45 r <= d <= 2.7 r`. Any value outside this range ends the frame. Valid half-pulses are paired. A pair with sum greater than `3 r` is bit 1; otherwise bit 0. After each pair, `r` moves 5 % of the way toward the observed half-pulse length (divided by 4 for bit 1, by 2 for bit 0).
8. The frame ends on an out-of-range half-pulse, on silence over 5 ms, or on `flush()`. The bits are packed MSB-first into bytes. The bit count is truncated to a multiple of 8. Fewer than 32 bits yields nothing.

The end half-pulse (945 T) is validated as a half-pulse but never completes a pair, so it is dropped.

## 6. AFSK (`modem/afsk.py`, Bell 202 style)

- Mark 1200 Hz is logic 1; space 2200 Hz is logic 0. Rate 1200 baud. Phase-continuous.
- Amplitude 0.8.
- UART framing per byte: start bit 0, eight data bits LSB first, stop bit 1.
- Burst: 0.5 s mark pilot, sync bytes `0x2D 0xD4` (UART-framed), frame bytes, 0.1 s mark tail.
- Receiver: tone correlators for mark and space over a one-bit window. A start-bit transition resynchronises the bit clock for each byte. Carrier is present while tone energy exceeds 10 % of a decaying recent peak (time constant 1 s).
- Mark pilot must last at least 16 bit periods before a start bit is trusted during sync hunt.
- Loss of carrier longer than 10 ms, a framing error, or `flush()` ends the frame.

## 7. Ultrasonic (`modem/ultrasonic.py`)

Same framing and burst structure as AFSK, with:

- Mark 18000 Hz, space 19500 Hz, 600 baud.
- Receiver (differs from AFSK): wow moves these tones by hundreds of Hz, so fixed-frequency correlators are not used. The band is mixed down around 18750 Hz and low-passed (41-tap FIR, 2.2 kHz cutoff). The instantaneous frequency is the phase advance of the one-bit-averaged lag-1 product, sliced against 18750 Hz times a tracked speed scale (EMA, 15 ms, updated from whichever tone the sample falls nearest to). Carrier detection, sync and framing are as for AFSK. The bit clock is additionally nudged by 0.2 of the timing error at every in-byte frequency transition, so 3 % speed error does not accumulate across a byte.
- Channel simulator note: `sim.degrade` resamples with a Hann-windowed sinc (16 taps); linear interpolation attenuated 18-20 kHz tones by up to 15 dB depending on the fractional offset.

## 8. Mode detection (`modem/detect.py`)

`Detector` works on a 0.3 s Hann window, evaluated every 0.05 s.

1. Windows with RMS below 1e-3 (after mean removal) are ignored.
2. Power below 300 Hz is excluded. The strongest bin is the peak frequency `f`.
3. The peak must hold at least 30 % of total power within ±4 % of `f`.
4. `f` is matched against candidates within ±4 %: 807 Hz to rom, 1614 Hz to turbo, 2422 Hz to hyper, 1200 Hz to AFSK, 18000 Hz and 19500 Hz to ultrasonic.

## 9. Tape export (`io/tape.py`)

- **TAP**: one block. Two-byte little-endian length (flag + data + checksum), flag `0xFF`, data, then XOR checksum over flag and data.
- **TZX / CDT**: header `"ZXTape!\x1A"`, version 1.20, one Turbo Speed Data block (ID `0x11`) with protocol timings divided by the speed factor. CDT uses the same bytes as TZX.

## 10. Measured burst durations

For a 10-byte payload at default settings, burst length including pilot and tail: rom 0.88 s, turbo 0.74 s, AFSK 1.02 s. A transmission is two bursts plus 0.2 s.

## 11. Raw bit rates

For random data the average bit lasts 2565 T (mean of 1710 and 3420 T). That gives about 1.36 kbit/s (rom), 2.73 kbit/s (turbo) and 4.09 kbit/s (hyper). Overhead from pilot, sync, FEC and framing reduces the effective payload rate.

AFSK and ultrasonic: 1200 and 600 baud. With UART framing (10 bits per byte), that is 120 and 60 bytes/s on the wire.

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

## 12. Acoustic modes (`modem/acoustic.py`)

Echo-proof 64-tone MFSK for speaker-to-microphone paths. Mode ids (low nibble of VERMODE): 5 `acoustic_fast`, 6 `acoustic_balanced`, 7 `acoustic_robust`, 8 `acoustic_ultra_fast`, 9 `acoustic_ultra_robust` (near-ultrasonic, section 12.6). The frame is the unchanged v2 `framing.build` output (RS(255,223) chunks, CRC), sent **once** (no second burst). CLI: `--mode acoustic --speed fast|balanced|robust|ultra-fast|ultra-robust` (default balanced). All times are seconds, converted to samples with `round(t * sr)` (any `sr`); tone and chirp sample `n` of a segment uses `t = n / sr`.

### 12.1 Parameters

| | FAST | BALANCED | ROBUST |
|---|---|---|---|
| tone burst Ts | 0.022 | 0.045 | 0.090 |
| guard Tg | 0.006 | 0.012 | 0.025 |
| ramp (raised cosine, each end) | 0.002 | 0.003 | 0.004 |
| rx window start after onset (delay) | 0.002 | 0.005 | 0.010 |
| rx window length W | 0.020 | 0.040 | 0.080 |
| first tone f0 (Hz) | 1000 | 1000 | 1000 |
| spacing df (Hz) = n / W | 50 (n=1) | 75 (n=3) | 75 (n=6) |
| top tone (Hz) | 4150 | 5725 | 5725 |
| sync chirp | up | down | up then down |
| symbol period Ts+Tg | 0.028 | 0.057 | 0.115 |

Tone `k` (0..63) has frequency `f0 + k*df`. Group `g` (0..3) owns tones `16g..16g+15`. A data symbol carries 4 nibbles, nibble `g` selecting tone `16g + gray(v)` with `gray(v) = v ^ (v >> 1)`; all four tones are summed, each with amplitude `0.25`.

### 12.2 Burst layout (all offsets from burst start)

1. **Arpeggio** (flavour, 0.3 s): six 0.05 s square-wave notes at 523.25, 659.25, 880, 1046.5, 1318.5, 1760 Hz; sample = `0.25 * (sin(2*pi*f*n/sr) >= 0 ? 1 : -1)` times the taper below (2 ms), phase restarting at each note.
2. **Silence 0.05 s.**
3. **Sync chirp** (start = `s0`): sweeps of length 0.15 s, `phase(t) = 2*pi*(fa*t + (fb-fa)*t^2 / (2*0.15))`, `fa->fb` = 600->6000 (up) or 6000->600 (down), amplitude 0.9, Tukey-style taper `0.5-0.5*cos(pi*(i+0.5)/K)` over the first and last `K = round(0.01*sr)` samples. up = one up sweep, down = one down sweep, ROBUST = up sweep immediately followed by a down sweep (0.30 s).
4. **Gap 0.03 s**, then symbols at `T_i = s0 + chirp_len + 0.03 + i*(Ts+Tg)` (sample start `round(T_i*sr)` computed from the float time, `i = 0..N-1`), with `N = 2 + 3 + S`:
   - `i=0,1` **training**: all 64 tones, tone `k` = `0.25*0.5*sin(2*pi*f_k*t + pi*k^2/64)` times envelope;
   - `i=2,3,4` **header**: the same 4 header nibbles each time (below), as data symbols;
   - `i>=5` **data**, `S = ceil(nbytes/2)` symbols.
   Each symbol is `Ts*sr` samples of tones times the envelope (raised-cosine taper of `round(ramp*sr)` samples at both ends, same formula as the chirp taper), then silence for the guard. Symbols are added into a zero buffer.
5. **Gap 0.03 s**, **end chirp** (identical to the sync chirp), **tail silence 0.15 s**.
6. The whole burst is scaled so its peak is 0.8.

### 12.3 Header, interleaver, framing

- `nbytes` = length of the RS-protected frame (8..2047). Header nibbles `[(nbytes>>8)&7, (nbytes>>4)&15, nbytes&15, (n0 + 3*n1 + 5*n2 + 10) & 15]`. Receiver sums the equalised tone magnitudes of the three header symbols, takes the argmax per group, rejects the burst if `n0 > 7` or the check nibble mismatches or `nbytes < 8`.
- Frame bytes become nibbles (high nibble first), padded with zero nibbles to `M = 4*S`. Slot `p` (symbol `p//4`, group `p%4`) carries frame nibble `(p*a) mod M` where `a = int(M*0.6180339887) | 1`, then `a += 2` until `gcd(a, M) == 1`.

### 12.4 Receiver

1. **Detect**: matched filter (complex template `exp(j*phase)` times taper) of up, down and up+down templates. Up+down is scored as `(|c_up(s)| + |c_down(s+L)|)/sqrt(2)` (tolerates clock error), each `|c|` divided by `sqrt(template samples)`. Score per kind = that value times `sqrt(2)/sqrt(energy of the window)`; candidates need score >= 0.2; the kind with the largest unnormalised value wins; `s` = start sample. Decision waits until 0.33 s of audio follows `s`.
2. Read training + header assuming the clock ratio 1; reject (resume search) if the header is invalid.
3. Wait for the end chirp (searched within +-0.5 % + 0.02 s of its nominal position). Clock ratio `r = (end_pos - s0) / nominal_end_offset` (1.0 if score < 0.1 or |r-1| > 0.005). Rx samples per tx sample.
4. Per symbol: window start `round(s0 + r*sr*(T_i_offset + delay))`, length `round(W*sr*r)`, rectangular; correlate with `exp(-2j*pi*n*f_k/r/sr)` for all 64 tones; magnitude `|c_k|`.
5. Equalise: `g_k` = mean of the two training magnitudes; divide by `max(g_k, 0.25*median(g))`.
6. Per group: argmax tone, nibble = `gray^-1`; confidence = best / second-best.
7. De-interleave; byte confidence = min of its two nibbles. Per 255-byte RS chunk, try erasing the lowest-confidence `e` bytes with confidence < 4 for `e` in 0, 6, 12, 18, 24, 30 until `reedsolo` decodes; the clean message is re-protected and returned, so `framing.parse` accepts it (if every attempt fails the raw bytes are returned and parse rejects them).

### 12.5 Measured

Wire rate is 2 bytes per symbol period: FAST 71.4 B/s, BALANCED 35.1 B/s, ROBUST 17.4 B/s. A 260-character TEXT message is a 332-byte frame: burst 5.65 s / 10.61 s / 20.82 s (fixed overhead 1.0 / 1.15 / 1.7 s). Passes 5/5 seeds of `tools/room_sim.py` at every cell of the target table (FAST to RT60 0.2 s / DRR +10, BALANCED to 0.3 / +6, ROBUST to 0.4 / +3), also at SNR 15 dB, +-1000 ppm clock, 48 kHz input and x0.05 amplitude, and all combined. A 20.8 s ROBUST burst decodes in about 0.7 s CPU.

### 12.6 Near-ultrasonic modes (ULTRA_FAST, ULTRA_ROBUST)

Same design as 12.1 to 12.5 (64 tones, 4 groups of 16, Gray, interleaver, header, training, single burst, erasure RS), moved to **18.5-21 kHz** so the burst is near-silent. Differences from the audible modes:

| | ULTRA_FAST (id 8) | ULTRA_ROBUST (id 9) |
|---|---|---|
| tone burst Ts / guard Tg | 0.030 / 0.006 | 0.056 / 0.020 |
| ramp (raised cosine, each end) | 0.005 | 0.006 |
| rx window start (delay) / length W | 0.005 / 0.025 | 0.006 / 0.050 |
| f0 (Hz) / spacing df (Hz) | 18550 / 40 (n=1) | 18550 / 40 (n=2) |
| top tone (Hz) | 21070 | 21070 |
| sync chirp | 18500->21000 up | 21000->18500 down |
| symbol period | 0.036 | 0.076 |

- **No arpeggio.** The burst starts with the 0.05 s silence, then the sync chirp. Chirp definition, 0.15 s length, amplitude 0.9 and 0.01 s taper are as in 12.2; only the sweep band differs. Chirp kinds are therefore six sweeps in two bands (audible 600-6000 Hz: up, down, up+down; ultra 18500-21000 Hz: up, down). Every mode has its own kind, and the matched filters of one band do not respond to the other, so audible and ultra bursts are never confused. The detector scores all five kinds on shared correlations.
- **Ramps** of 5-6 ms keep the switching spectrum away from the audible range: energy below 17 kHz is about 93-99 dB under the in-band (18.3-21.2 kHz) energy, and about 45 dB (FAST) / 52 dB (ROBUST) under it above 21.2 kHz (tested: below 17 kHz at least 40 dB, above 21.2 kHz at least 30 dB, at 44.1 and 48 kHz). The top tone is 21.07 kHz, leaving 0.9 kHz below Nyquist at 44.1 kHz.
- **Header clock ratio.** At 21 kHz a +-0.1 % sample-clock error moves tones by about half of df, so the header cannot be read at ratio 1. Before reading the header the receiver evaluates ratios `1 + 0.0005*i`, `i = -3..3` (range +-0.15 %, narrower than the comb period df/21 kHz = 0.19 %), each with its own tone frequencies `f_k / r` and window positions, and keeps the one maximising the power of the strongest tone of each group over the three header symbols (first maximum wins). The header is then read at that ratio. The final ratio still comes from the end chirp (12.4 step 3).
- A single (not up+down) chirp is used by ULTRA_ROBUST because the time shift of an up+down correlation peak under clock error (about 1.3 ms at 1000 ppm in this band) would split its two sweeps.
- Everything else (training, header, interleaver, framing, erasure schedule, detection thresholds) is unchanged. The tone-spacing rule `df * W` integer holds (1 and 2).

Simulator: `tools/room_sim.py` `room(..., hf=True)` replaces the 9 kHz low-pass by a 250 Hz high-pass and a linear-phase FIR with -1.5 dB at 16 kHz, -3 dB at 18 kHz, -6 dB at 20 kHz, -12 dB at 21 kHz.

Measured (5 seeds each, `hf=True`, SNR 20 dB, 120-character TEXT and 40-character URL): ULTRA_FAST passes RT60 0.15 / DRR +15 and 0.2 / +10 (in fact also 0.3 / +6 and 0.4 / +3 on the 5 seeds tried); ULTRA_ROBUST passes those and 0.3 / +6 (also 0.4 / +3); both pass +-1000 ppm clock, 48 kHz input and SNR 15 dB. Wire rate: FAST 55.6 B/s, ROBUST 26.3 B/s. 120-character TEXT burst: 3.6 s / 7.0 s; 40-character URL: 2.0 s / 3.6 s (including the 0.05 s lead-in, chirps and 0.15 s tail). Practical limit: the device speaker and microphone must reach 20 kHz, and many phone speakers roll off well before that.

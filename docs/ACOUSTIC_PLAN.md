# Acoustic (echo-proof) mode — spec

## Why
Speaker→room→mic tests: room echo (reverb) breaks pulse-width (Spectrum) and 1-tone-per-bit FSK, because the echo tail smears every zero crossing and bit. Measured with tools/room_sim.py (speaker band-pass 250 Hz–9 kHz, exponential-decay room impulse response, noise): Spectrum rom fails even at RT60 0.2 s / direct-to-reverb +10 dB.

## Mode ids (low nibble of VERMODE, protocol v2 frame unchanged)
5 ACOUSTIC_FAST, 6 ACOUSTIC_BALANCED, 7 ACOUSTIC_ROBUST. JS names: `acoustic_fast`, `acoustic_balanced`, `acoustic_robust`. CLI `--mode acoustic --speed fast|balanced|robust` (default balanced).

## Design (starting point; tune to meet targets, document final numbers in docs/protocol.md)
- **MFSK, 4 parallel groups × 16 tones** = 4 nibbles = 16 bits per symbol. Tones are sines (harmonics would hit other bins) with a short raised-cosine attack/decay envelope (chiptune "blip" feel, also limits spectral splatter).
- Each symbol = tone window `Ts` followed by guard `Tg` of silence, so most of each echo tail falls in the guard. Receiver integrates only over the window, starting a short delay after the expected onset.
- Tone spacing ≥ 1/Ts (orthogonal). Band roughly 1–6 kHz (laptop speakers and phone mics are good there).
- Starting params: FAST Ts 22 ms Tg 6 ms; BALANCED Ts 45 ms Tg 12 ms; ROBUST Ts 90 ms Tg 25 ms. Targets ≈70 / 35 / 18 bytes/s.
- **Preamble (retro sound):** a short square-wave chiptune arpeggio (pure flavour, ~0.3 s), then **sync chirp** 150 ms linear sweep 600→6000 Hz (FAST: up, BALANCED: down, ROBUST: up then down) — the receiver identifies the speed by which chirp correlates best. Matched-filter peak = direct path, gives symbol timing.
- **Training symbol(s)** right after sync: all 64 tones in a known pattern, used to measure per-tone gain (equalises speaker/mic response) and refine timing.
- **Coding:** frame = existing `framing.build(...)` bytes (RS(32) + CRC). Split into nibbles, **interleave** across symbols and groups so one smeared symbol hits many codewords. Gray-code the nibble→tone mapping. Per-nibble confidence = best/second-best energy ratio; low-confidence nibbles become **RS erasures** (reedsolo `erase_pos`), doubling correction capacity. Acoustic modes send the burst **once** (no double burst).
- Receiver tolerates sample-rate offset ±0.2% (re-time from sync + training, track drift via tone-energy centroid if needed), any sr (44.1/48 kHz).

## Targets (tools/room_sim.py, 5 seeds each, text payload of 260 chars)
| | RT60 0.15 / DRR +15 | 0.2 / +10 | 0.3 / +6 | 0.4 / +3 |
|---|---|---|---|---|
| FAST | pass | pass | — | — |
| BALANCED | pass | pass | pass | — |
| ROBUST | pass | pass | pass | pass |
Also: SNR 15 dB noise, clock offset ±0.1%, 48 kHz capture, amplitude ×0.05.

## Web
`core.js` gets the same modem (encode + decodeBuffer + StreamDecoder), cross-checked against Python both ways. Encode tab: mode select gains ACOUSTIC FAST/BALANCED/ROBUST, default **ACOUSTIC BALANCED**. Listen auto-detects all modes. Debug: "RECORD MIC" button keeps a rolling 20 s raw capture buffer and saves it as WAV (`baud-capture-<time>.wav`) for tuning.

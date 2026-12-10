# Multi-pass fill-in (protocol v3) — authoritative spec

## Sender
- `encode --repeats N` (default 5). The whole message (all blocks) is transmitted N times, with 0.5 s silence between passes. Acoustic and cable modes both.
- Web Encode tab: REPEATS select (1, 3, 5, 8), default 5.
- A message ID (MSGID, 0–255) is chosen randomly per encode and is the same on every pass.

## Blocks
- Full payload (after prefix coding, as now) is split into blocks of 32 bytes (last block shorter). BLOCK_CNT = ceil(len/32), 1..32 (so payload ≤1024 bytes).
- Each block is one protected frame (fec.protect over core) — same modem, one block per burst-slot. Pass = blocks 0..CNT-1 in order.

## Block core (v3), bytes
`MAGIC b"BS" | VERMODE | TYPE(1) | MSGID(1) | IDX(1) | CNT(1) | TOTLEN(2 BE) | MSGCRC(2 BE) | LEN(1) | DATA(LEN) | CRC16(2 BE)`
- VERMODE: high nibble = 3, low nibble = Mode id (as v2).
- MSGCRC = CRC16-CCITT-FALSE over the full payload (all blocks concatenated). Repeated in every block.
- CRC16 (block CRC) = CRC16-CCITT-FALSE over VERMODE..DATA.
- DATA length LEN = 32 for all blocks except the last (= TOTLEN − 32·(CNT−1)).
- Parse: magic, version 3, IDX < CNT, LEN consistent with TOTLEN/IDX/CNT, block CRC ok → Block record. Otherwise discard the block only.
- v1 and v2 frames are unchanged and still parse as single-frame messages.

## Listener / assembler
- Keyed by (MSGID, TYPE, MSGCRC). Holds the set of valid blocks, first-seen time, and last progress.
- Each valid block adds to the set (duplicates ignored). Completion: all CNT blocks present AND concatenated payload CRC16 == MSGCRC → emit `message` (type, payload) once, then clear that key.
- Progress event after each new block (and at timeout): `progress` with pass estimate, bytes held / total, and the text with `_` for each missing byte.
  - Missing block → `_` × its expected length (32 or last-block length).
  - Display text = payload decoded as UTF-8 with replacement disabled; a byte run that is not valid UTF-8 becomes `_` per byte. Prefix-decode URL type only when complete.
- Timeout: a key with no new block for `budget` seconds (default 60 s, configurable) is abandoned after emitting final partial progress, and its gaps are shown. Nothing is opened for partial data.
- URL type: only a complete, CRC-verified message is validated and offered to Opener. Partial URLs are shown as text only.
- Pass counter: passes seen = max over blocks of the number of times that IDX has been received (since a block repeats once per pass).

## Settings
- CLI: `listen --budget SECONDS` (default 60); `encode --repeats N` (default 5).
- Web: menu → SETTINGS holding BUDGET (30 / 60 / 120 s, default 60) and stored in localStorage.

## Log format (per pass line)
`pass 2/5 · 40/60 bytes · h_tp_//w_w.simontingle.com` ; complete: `COMPLETE (CRC ok) · pass 3/5`.

## Non-goals
No change to modem timing, FEC inside a block, or the acoustic receiver's chirp logic.

## Auto length adaptation (v3 header change, not yet released)
Block core becomes:
`MAGIC b"BS" | VERMODE | TYPE | MSGID | IDX | CNT | REPEATS(1) | TOTLEN(2 BE) | MSGCRC(2 BE) | LEN(1) | DATA(LEN) | CRC16(2 BE)`
- REPEATS = number of passes the sender will play (1..8).
- Sender: `repeats = clamp(floor(60 s / pass_airtime), 3, 8)` unless `--repeats`/REPEATS UI overrides. pass_airtime = sum over blocks of block airtime + inter-block gaps.
- airtime(mode, nbytes) = length in seconds of `modulate` for a frame of that size in that mode (memoised; exact, no formula).
- Listener budget (per message, from its first valid block): `budget = max(30 s, 1.3 × REPEATS × pass_airtime + 5 s)`, where REPEATS and pass_airtime come from the header. The manual budget setting is ignored when this is larger; it becomes a floor only if the user sets a larger value.
- Encode tab shows live: bytes, blocks, passes, estimated seconds per pass and total, for the selected mode. Updates as text or mode changes.
- CLI `encode` and `listen` keep their flags; no extra output.

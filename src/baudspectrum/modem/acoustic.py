"""Echo-proof acoustic modem: 64-tone MFSK blips with guard gaps, chirp sync, erasure-aware RS.

Burst layout (times in seconds from the burst start, see docs/protocol.md section 12)::

    arpeggio | silence | sync chirp | gap | 2 training | 3 header | S data | gap | end chirp | tail

Each symbol carries 4 nibbles (one per group of 16 tones) = 16 bits.  The receiver
locates the sync chirp by matched filtering, measures the sample-clock ratio from the
end chirp, equalises every tone from the training symbols, and turns low-confidence
nibbles into Reed-Solomon erasures.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from functools import lru_cache
from typing import Literal, cast

import numpy as np
import reedsolo
from numpy.typing import NDArray

from baudspectrum.codec import fec
from baudspectrum.codec.types import Mode

Speed = Literal["fast", "balanced", "robust", "ultra-fast", "ultra-robust"]

N_TONES = 64
N_GROUPS = 4
GROUP_SIZE = 16
PEAK = 0.8
CHIRP_F0 = 600.0
CHIRP_F1 = 6000.0
CHIRP_S = 0.15
CHIRP_TAPER_S = 0.01
CHIRP_AMP = 0.9
ULTRA_CHIRP_F0 = 18500.0
ULTRA_CHIRP_F1 = 21000.0
ARPEGGIO_HZ = (523.25, 659.25, 880.0, 1046.5, 1318.5, 1760.0)
ARPEGGIO_NOTE_S = 0.05
ARPEGGIO_AMP = 0.25
PRE_SILENCE_S = 0.05
GAP_S = 0.03
TAIL_S = 0.15
N_TRAIN = 2
N_HEADER = 3
TRAIN_AMP = 0.5  # per-tone amplitude of training symbols relative to data tones
TONE_AMP = 0.25
MAX_FRAME = 2047
DETECT_THRESHOLD = 0.2
END_THRESHOLD = 0.1
MAX_DRIFT = 0.005
# Header clock-ratio hypotheses (``Params.ratio_search``).  The tone comb repeats every
# df, i.e. every 0.2 % at 20 kHz, so the search must stay narrower than that.
RATIO_STEP = 0.0005
RATIO_RANGE = 0.0015
GOLDEN = 0.6180339887


@dataclass(frozen=True)
class Params:
    ts: float  # tone burst length (including ramps)
    tg: float  # guard silence after the burst
    ramp: float  # raised-cosine attack/decay
    delay: float  # receiver window start after symbol onset
    win: float  # receiver window length
    f0: float  # first tone
    df: float  # tone spacing
    chirp: str  # sync chirp kind, see ``_PARTS``
    mode: Mode
    arpeggio: bool = True  # audible preamble (False for the near-ultrasonic modes)
    ratio_search: bool = False  # estimate the clock ratio from the training symbols first


PARAMS: dict[str, Params] = {
    "fast": Params(0.022, 0.006, 0.002, 0.002, 0.020, 1000.0, 50.0, "up", Mode.ACOUSTIC_FAST),
    "balanced": Params(
        0.045, 0.012, 0.003, 0.005, 0.040, 1000.0, 75.0, "down", Mode.ACOUSTIC_BALANCED
    ),
    "robust": Params(
        0.090, 0.025, 0.004, 0.010, 0.080, 1000.0, 75.0, "updown", Mode.ACOUSTIC_ROBUST
    ),
    "ultra-fast": Params(
        0.030,
        0.006,
        0.005,
        0.005,
        0.025,
        18550.0,
        40.0,
        "uup",
        Mode.ACOUSTIC_ULTRA_FAST,
        False,
        True,
    ),
    "ultra-robust": Params(
        0.056,
        0.020,
        0.006,
        0.006,
        0.050,
        18550.0,
        40.0,
        "udown",
        Mode.ACOUSTIC_ULTRA_ROBUST,
        False,
        True,
    ),
}
_SPEED_BY_MODE = {p.mode: name for name, p in PARAMS.items()}
# Sync chirp kinds: sweeps they are made of, and the sweep definitions (Hz).  The audible
# modes sweep 600-6000 Hz, the near-ultrasonic ones 18.5-21 kHz, so a receiver never
# mistakes one family for the other.
_PARTS = {
    "up": ("up",),
    "down": ("down",),
    "updown": ("up", "down"),
    "uup": ("uup",),
    "udown": ("udown",),
}
_SWEEPS = {
    "up": (CHIRP_F0, CHIRP_F1),
    "down": (CHIRP_F1, CHIRP_F0),
    "uup": (ULTRA_CHIRP_F0, ULTRA_CHIRP_F1),
    "udown": (ULTRA_CHIRP_F1, ULTRA_CHIRP_F0),
}
_CHIRP_ORDER = tuple(p.chirp for p in PARAMS.values())


def speed_of(mode: Mode) -> Speed:
    """Speed name of an acoustic mode (``ValueError`` for other modes)."""
    try:
        return cast(Speed, _SPEED_BY_MODE[mode])
    except KeyError as exc:
        raise ValueError(f"not an acoustic mode: {mode!r}") from exc


def is_acoustic(mode: Mode) -> bool:
    return mode in _SPEED_BY_MODE


def tone_freq(p: Params) -> NDArray[np.float64]:
    return p.f0 + p.df * np.arange(N_TONES, dtype=np.float64)


_GRAY = np.array([v ^ (v >> 1) for v in range(16)], dtype=np.int64)
_GRAY_INV = np.argsort(_GRAY)


def interleave_stride(m: int) -> int:
    """Odd multiplier ~0.618*m coprime to ``m``: slot p carries frame nibble (p*a) mod m."""
    a = int(m * GOLDEN) | 1
    while math.gcd(a, m) != 1:
        a += 2
    return a


@lru_cache(maxsize=64)
def _slot_nibble_index(m: int) -> NDArray[np.int64]:
    a = interleave_stride(m)
    return (np.arange(m, dtype=np.int64) * a) % m


def _header_nibbles(nbytes: int) -> list[int]:
    n0, n1, n2 = (nbytes >> 8) & 7, (nbytes >> 4) & 15, nbytes & 15
    return [n0, n1, n2, (n0 + 3 * n1 + 5 * n2 + 10) & 15]


def _parse_header(n: list[int]) -> int | None:
    if n[0] > 7 or n[3] != (n[0] + 3 * n[1] + 5 * n[2] + 10) & 15:
        return None
    nbytes = (n[0] << 8) | (n[1] << 4) | n[2]
    return nbytes if nbytes >= 8 else None


# --------------------------------------------------------------------------- transmit


def _taper(n: int, taper: int) -> NDArray[np.float64]:
    env = np.ones(n)
    k = min(taper, n // 2)
    if k > 0:
        ramp = 0.5 - 0.5 * np.cos(np.pi * (np.arange(k) + 0.5) / k)
        env[:k] = ramp
        env[n - k :] = ramp[::-1]
    return env


def _sweep(part: str, sr: int) -> NDArray[np.complex128]:
    """Complex linear sweep over CHIRP_S with Tukey taper (analytic form)."""
    f_a, f_b = _SWEEPS[part]
    n = round(CHIRP_S * sr)
    t = np.arange(n) / sr
    phase = 2 * np.pi * (f_a * t + (f_b - f_a) * t * t / (2 * CHIRP_S))
    return np.asarray(
        np.exp(1j * phase) * _taper(n, round(CHIRP_TAPER_S * sr)), dtype=np.complex128
    )


@lru_cache(maxsize=8)
def _chirp_template(kind: str, sr: int) -> NDArray[np.complex128]:
    return np.concatenate([_sweep(part, sr) for part in _PARTS[kind]])


def _chirp(kind: str, sr: int) -> NDArray[np.float64]:
    return CHIRP_AMP * _chirp_template(kind, sr).real


def _arpeggio(sr: int) -> NDArray[np.float64]:
    out: list[NDArray[np.float64]] = []
    n = round(ARPEGGIO_NOTE_S * sr)
    t = np.arange(n) / sr
    for f in ARPEGGIO_HZ:
        sq = np.where(np.sin(2 * np.pi * f * t) >= 0.0, 1.0, -1.0)
        out.append(ARPEGGIO_AMP * sq * _taper(n, round(0.002 * sr)))
    return np.concatenate(out)


def _timeline(p: Params) -> tuple[float, float, float]:
    """(period, offset of first training symbol, chirp length) relative to chirp start."""
    chirp_len = CHIRP_S * len(_PARTS[p.chirp])
    return p.ts + p.tg, chirp_len + GAP_S, chirp_len


def n_symbols(nbytes: int) -> int:
    return (nbytes + 1) // 2


def modulate(frame: bytes, speed: Speed = "balanced", sr: int = 44100) -> NDArray[np.float32]:
    """Acoustic burst for an RS-protected ``frame`` (output of ``framing.build``)."""
    p = PARAMS[speed]
    if not 8 <= len(frame) <= MAX_FRAME:
        raise ValueError(f"frame length {len(frame)} outside 8..{MAX_FRAME}")
    period, t_train, chirp_len = _timeline(p)
    s = n_symbols(len(frame))
    m = 4 * s
    nibbles = np.zeros(m, dtype=np.int64)
    arr = np.frombuffer(frame, dtype=np.uint8).astype(np.int64)
    nibbles[0 : 2 * len(frame) : 2] = arr >> 4
    nibbles[1 : 2 * len(frame) : 2] = arr & 15
    slots = nibbles[_slot_nibble_index(m)].reshape(s, N_GROUPS)

    hdr = _header_nibbles(len(frame))
    # Symbol tone-index matrix: training rows are flagged with -1.
    rows = [[-1] * N_GROUPS] * N_TRAIN + [hdr] * N_HEADER + [list(map(int, r)) for r in slots]
    nib = np.array(rows, dtype=np.int64)
    n_sym = len(rows)

    ts_n = round(p.ts * sr)
    t = np.arange(ts_n) / sr
    env = _taper(ts_n, round(p.ramp * sr))
    freqs = tone_freq(p)
    table = np.sin(2 * np.pi * freqs[:, None] * t[None, :]) * env[None, :]  # (64, ts_n)
    k = np.arange(N_TONES)
    schroeder = np.pi * k * k / N_TONES
    train = TRAIN_AMP * np.sin(2 * np.pi * freqs[:, None] * t[None, :] + schroeder[:, None]) * env
    train_sym = train.sum(axis=0)
    idx = _GRAY[np.clip(nib, 0, 15)] + GROUP_SIZE * np.arange(N_GROUPS)[None, :]
    data_syms = TONE_AMP * table[idx].sum(axis=1)  # (n_sym, ts_n)
    data_syms[:N_TRAIN] = TONE_AMP * train_sym[None, :]

    chirp = _chirp(p.chirp, sr)
    pre = _arpeggio(sr) if p.arpeggio else np.zeros(0)
    start_chirp = len(pre) + round(PRE_SILENCE_S * sr)
    sym0 = start_chirp + round(t_train * sr)
    end_chirp = start_chirp + round((t_train + n_sym * period + GAP_S) * sr)
    total = end_chirp + len(chirp) + round(TAIL_S * sr)
    out = np.zeros(total)
    out[: len(pre)] = pre
    out[start_chirp : start_chirp + len(chirp)] = chirp
    out[end_chirp : end_chirp + len(chirp)] = chirp
    starts = sym0 + np.rint(np.arange(n_sym) * period * sr).astype(np.int64)
    for i in range(n_sym):
        out[starts[i] : starts[i] + ts_n] += data_syms[i]
    del chirp_len
    out *= PEAK / float(np.abs(out).max())
    return out.astype(np.float32)


# --------------------------------------------------------------------------- receive

_IDLE, _ACTIVE = 0, 1


def _fft_len(n: int) -> int:
    return 1 << max(10, (n - 1).bit_length())


class Demod:
    """Streaming acoustic demodulator (``feed``/``flush`` like the other demods)."""

    def __init__(self, sr: int = 44100) -> None:
        self.sr = sr
        self._reset_state()

    # ------------------------------------------------------------------ state
    def _reset_state(self) -> None:
        self._buf = np.zeros(0, dtype=np.float64)
        self._base = 0  # absolute index of _buf[0]
        self._state = _IDLE
        self._new = 0
        self._s0 = 0
        self._kind = "up"
        self._nbytes = 0
        self._wait_until = 0

    @property
    def active(self) -> bool:
        """True while a burst has been located and is being received."""
        return self._state == _ACTIVE

    @property
    def mode(self) -> Mode | None:
        return PARAMS[_speed_of_kind(self._kind)].mode if self._state == _ACTIVE else None

    def feed(self, chunk: NDArray[np.float32]) -> list[bytes]:
        x = np.asarray(chunk, dtype=np.float64).ravel()
        self._buf = np.concatenate([self._buf, x])
        self._new += x.size
        return self._advance(final=False)

    def flush(self) -> list[bytes]:
        out = self._advance(final=True)
        if self._state == _ACTIVE:
            out.extend(self._finish(final=True))
        self._reset_state()
        return out

    # ------------------------------------------------------------------ driver
    def _advance(self, final: bool) -> list[bytes]:
        out: list[bytes] = []
        while True:
            if self._state == _IDLE:
                if not self._search(final):
                    break
            else:
                got = self._active_step(final)
                if got is None:
                    break
                out.extend(got)
        return out

    def _abs_end(self) -> int:
        return self._base + self._buf.size

    def _drop_before(self, abs_idx: int) -> None:
        cut = abs_idx - self._base
        if cut > 0:
            cut = min(cut, self._buf.size)
            self._buf = self._buf[cut:]
            self._base += cut

    # ------------------------------------------------------------------ search
    def _search(self, final: bool) -> bool:
        sr = self.sr
        max_len = round(2 * CHIRP_S * sr)
        margin = round(0.03 * sr)
        if self._new < round(0.1 * sr) and not final:
            return False
        self._new = 0
        x = self._buf
        need = max_len + margin
        if x.size > need:
            found = self._locate(x)
            if found is not None:
                s, kind = found
                if s + need <= x.size:
                    self._kind = kind
                    self._s0 = self._base + s
                    self._state = _ACTIVE
                    self._nbytes = 0
                    self._drop_before(self._s0 - round(0.05 * sr))
                    return True
        keep = need + round(0.05 * sr)
        if x.size > keep:
            self._drop_before(self._abs_end() - keep)
        return False

    def _locate(self, x: NDArray[np.float64]) -> tuple[int, str] | None:
        """Best chirp (start index in ``x``, kind) with normalised score above threshold."""
        best_raw = 0.0
        best: tuple[int, str] | None = None
        mags = (
            _part_mags(x, self.sr, ("up", "down", "uup", "udown"))
            if x.size >= _chirp_template("up", self.sr).size
            else None
        )
        for kind in _CHIRP_ORDER:
            got = _chirp_scores(x, kind, self.sr, mags)
            if got is None:
                continue
            raw, score = got
            raw = np.where(score >= DETECT_THRESHOLD, raw, 0.0)
            i = int(np.argmax(raw))
            if raw[i] > best_raw:
                best_raw = float(raw[i])
                best = (i, kind)
        return best

    # ------------------------------------------------------------------ active
    def _timeline_samples(self) -> tuple[Params, float, float, float]:
        p = PARAMS[_speed_of_kind(self._kind)]
        period, t_train, _ = _timeline(p)
        return p, period * self.sr, t_train * self.sr, CHIRP_S * self.sr

    def _active_step(self, final: bool) -> list[bytes] | None:
        sr = self.sr
        p, period, t_train, _ = self._timeline_samples()
        if self._nbytes == 0:
            first_data = self._s0 + t_train + (N_TRAIN + N_HEADER) * period
            if self._abs_end() < first_data and not final:
                return None
            hdr = self._read_header(p)
            if hdr is None:
                # false trigger: skip past this chirp and keep searching
                self._state = _IDLE
                self._drop_before(self._s0 + round(0.5 * CHIRP_S * sr))
                self._new = round(0.1 * sr)
                return []
            self._nbytes = hdr
            n_sym = N_TRAIN + N_HEADER + n_symbols(hdr)
            end_nom = self._s0 + t_train + n_sym * period + GAP_S * sr
            chirp_n = _chirp_template(p.chirp, sr).size
            self._wait_until = int(end_nom * (1 + MAX_DRIFT) + chirp_n + 0.05 * sr)
        if self._abs_end() < self._wait_until and not final:
            return None
        return self._finish(final)

    def _finish(self, final: bool) -> list[bytes]:
        sr = self.sr
        p, period, t_train, _ = self._timeline_samples()
        nbytes = self._nbytes
        if nbytes == 0:
            return []
        n_sym = N_TRAIN + N_HEADER + n_symbols(nbytes)
        end_nom = t_train + n_sym * period + GAP_S * sr
        ratio = self._clock_ratio(p, end_nom)
        mags = self._tone_mags(p, ratio, 0, n_sym)
        self._consume(p, ratio, end_nom)
        frame = _decode_frame(mags, nbytes)
        return [] if frame is None else [frame]

    def _consume(self, p: Params, ratio: float, end_nom: float) -> None:
        chirp_n = _chirp_template(p.chirp, self.sr).size
        done = int(self._s0 + ratio * end_nom + chirp_n)
        self._state = _IDLE
        self._nbytes = 0
        self._drop_before(done)
        self._new = 0

    def _clock_ratio(self, p: Params, end_nom: float) -> float:
        """Rx samples per tx sample, from the end-chirp position (1.0 if not found)."""
        sr = self.sr
        tmpl = _chirp_template(p.chirp, sr)
        n = tmpl.size
        slack = int(MAX_DRIFT * end_nom) + round(0.02 * sr)
        lo = int(self._s0 + end_nom - slack) - self._base
        hi = int(self._s0 + end_nom + slack) + n - self._base
        lo_c = max(lo, 0)
        seg = self._buf[lo_c:hi]
        if seg.size < n + 8:
            return 1.0
        got = _chirp_scores(seg, p.chirp, sr)
        if got is None:
            return 1.0
        score = got[1]
        i = int(np.argmax(score))
        if score[i] < END_THRESHOLD:
            return 1.0
        pos = lo_c + i + self._base
        r = (pos - self._s0) / end_nom
        return r if abs(r - 1.0) <= MAX_DRIFT else 1.0

    def _tone_mags(
        self, p: Params, ratio: float, first: int, count: int, tones: slice = slice(None)
    ) -> NDArray[np.float64]:
        """|correlation| of the tones over each symbol window: shape (count, n_tones)."""
        sr = self.sr
        period, t_train, _ = _timeline(p)
        wn = max(8, round(p.win * sr * ratio))
        starts = self._s0 + ratio * sr * (t_train + (first + np.arange(count)) * period + p.delay)
        a = np.rint(starts).astype(np.int64) - self._base
        idx = a[:, None] + np.arange(wn)[None, :]
        ok = (idx >= 0) & (idx < self._buf.size)
        seg = np.where(ok, self._buf[np.clip(idx, 0, max(self._buf.size - 1, 0))], 0.0)
        n = np.arange(wn)
        freqs = tone_freq(p)[tones] / ratio
        basis = np.exp(-2j * np.pi * n[:, None] * freqs[None, :] / sr)
        return np.abs(seg @ basis)

    def _header_ratio(self, p: Params) -> float:
        """Clock-ratio hypothesis under which the header tones are sharpest.

        Near 21 kHz a 0.1 % clock error shifts tones by half their spacing, so the header
        cannot be read at ratio 1, and the sync chirp alone does not give the ratio.  The
        score of a hypothesis is the summed power of the strongest tone of each group in
        the three header symbols (a mistuned comb splits its power between two tones).
        """
        if not p.ratio_search:
            return 1.0
        steps = round(RATIO_RANGE / RATIO_STEP)
        cands = [1.0 + RATIO_STEP * i for i in range(-steps, steps + 1)]
        score = []
        for r in cands:
            mags = self._tone_mags(p, r, N_TRAIN, N_HEADER)
            top = (mags**2).reshape(N_HEADER, N_GROUPS, GROUP_SIZE).max(axis=2)
            score.append(float(top.sum()))
        return cands[int(np.argmax(score))]

    def _read_header(self, p: Params) -> int | None:
        mags = self._tone_mags(p, self._header_ratio(p), 0, N_TRAIN + N_HEADER)
        eq = _equalise(mags)
        hdr = eq[N_TRAIN:].sum(axis=0).reshape(N_GROUPS, GROUP_SIZE)
        nib = _GRAY_INV[np.argmax(hdr, axis=1)]
        return _parse_header([int(v) for v in nib])


def _speed_of_kind(kind: str) -> str:
    for name, p in PARAMS.items():
        if p.chirp == kind:
            return name
    raise ValueError(kind)


@lru_cache(maxsize=16)
def _template_spec(kind: str, sr: int, nfft: int) -> NDArray[np.complex128]:
    return np.conj(np.fft.fft(_chirp_template(kind, sr), nfft))


def _part_mags(
    x: NDArray[np.float64], sr: int, parts: tuple[str, ...]
) -> dict[str, NDArray[np.float64]]:
    """Unit-template correlation magnitude of each sweep in ``parts`` at every start of ``x``."""
    n1 = _chirp_template(parts[0], sr).size
    nfft = _fft_len(x.size + n1)
    spec = np.fft.fft(x, nfft)
    return {
        k: np.abs(np.fft.ifft(spec * _template_spec(k, sr, nfft)))[: x.size - n1 + 1]
        / math.sqrt(n1)
        for k in parts
    }


def _chirp_scores(
    x: NDArray[np.float64],
    kind: str,
    sr: int,
    mags: dict[str, NDArray[np.float64]] | None = None,
) -> tuple[NDArray[np.float64], NDArray[np.float64]] | None:
    """Matched-filter statistics for chirp ``kind`` at every start index of ``x``.

    Returns ``(raw, score)``: ``raw`` is the unit-template correlation magnitude (used to
    rank kinds), ``score`` is normalised by local energy (1.0 = perfect match).  The
    up-down chirps are correlated as the incoherent sum of their two sweeps, which tolerates
    sample-clock error.  ``mags`` may carry precomputed ``_part_mags`` (shared by kinds).
    """
    parts = _PARTS[kind]
    n1 = _chirp_template(parts[0], sr).size
    total = n1 * len(parts)
    if x.size < total:
        return None
    if mags is None:
        mags = _part_mags(x, sr, parts)
    m = x.size - total + 1
    if len(parts) == 2:
        raw = (mags[parts[0]][:m] + mags[parts[1]][n1 : n1 + m]) / math.sqrt(2.0)
    else:
        raw = mags[parts[0]]
    cs = np.concatenate([[0.0], np.cumsum(x * x)])
    energy = cs[total:] - cs[:m]
    score = raw * math.sqrt(2.0) / np.sqrt(energy + 1e-12)
    return raw, score


def _equalise(mags: NDArray[np.float64]) -> NDArray[np.float64]:
    """Divide data rows by the per-tone gain measured on the training symbols."""
    gain = mags[:N_TRAIN].mean(axis=0)
    floor = 0.25 * float(np.median(gain)) + 1e-12
    return mags / np.maximum(gain, floor)[None, :]


def _decode_frame(mags: NDArray[np.float64], nbytes: int) -> bytes | None:
    """Tone magnitudes (training, header, data rows) -> corrected RS-protected frame."""
    s = n_symbols(nbytes)
    m = 4 * s
    eq = _equalise(mags)[N_TRAIN + N_HEADER :].reshape(s, N_GROUPS, GROUP_SIZE)
    order = np.sort(eq, axis=2)
    conf = (order[:, :, -1] / (order[:, :, -2] + 1e-12)).reshape(m)
    nib = _GRAY_INV[np.argmax(eq, axis=2)].reshape(m)
    src = _slot_nibble_index(m)
    frame_nib = np.zeros(m, dtype=np.int64)
    frame_conf = np.full(m, 1e9)
    frame_nib[src] = nib
    frame_conf[src] = conf
    raw = ((frame_nib[0 : 2 * nbytes : 2] << 4) | frame_nib[1 : 2 * nbytes : 2]).astype(np.uint8)
    bconf = np.minimum(frame_conf[0 : 2 * nbytes : 2], frame_conf[1 : 2 * nbytes : 2])
    hard = raw.tobytes()
    fixed = _rs_correct(hard, bconf)
    return fixed if fixed is not None else hard


_CHUNK = 255
_ERASE_TRIES = (0, 6, 12, 18, 24, 30)


def _rs_correct(data: bytes, conf: NDArray[np.float64]) -> bytes | None:
    """Erasure-aware RS decode per 255-byte chunk; returns the re-encoded clean frame."""
    rsc = reedsolo.RSCodec(fec.NSYM)
    msgs: list[bytes] = []
    for c0 in range(0, len(data), _CHUNK):
        chunk = data[c0 : c0 + _CHUNK]
        cc = conf[c0 : c0 + _CHUNK]
        if len(chunk) <= fec.NSYM:
            return None
        ranked = np.argsort(cc)
        decoded: bytes | None = None
        tried: set[tuple[int, ...]] = set()
        for e in _ERASE_TRIES:
            pos = tuple(sorted(int(i) for i in ranked[:e] if cc[i] < 4.0))
            if pos in tried:
                continue
            tried.add(pos)
            try:
                msg = rsc.decode(chunk, erase_pos=list(pos))[0]
            except reedsolo.ReedSolomonError:
                continue
            decoded = bytes(msg)
            break
        if decoded is None:
            return None
        msgs.append(decoded)
    return fec.protect(b"".join(msgs))

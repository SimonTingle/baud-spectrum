/* baud-spectrum core: DSP + codec (protocol v1 decode, v2 encode/decode). No DOM access.
 * UMD: globalThis.BS in browsers, module.exports under node. */
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  root.BS = api;
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
'use strict';

/* ---------- small helpers ---------- */
// Python-style round(): half to even.
function pyRound(x) {
  const f = Math.floor(x), d = x - f;
  if (d < 0.5) return f;
  if (d > 0.5) return f + 1;
  return f % 2 === 0 ? f : f + 1;
}
const concatBytes = parts => {
  let n = 0; for (const p of parts) n += p.length;
  const o = new Uint8Array(n); let k = 0;
  for (const p of parts) { o.set(p, k); k += p.length; }
  return o;
};

/* ---------- Reed-Solomon (GF(2^8), prim 0x11d, fcr=0, generator 2, 32 parity) ---------- */
const EXP = new Uint8Array(512), LOG = new Uint8Array(256);
(function () {
  let x = 1;
  for (let i = 0; i < 255; i++) { EXP[i] = x; LOG[x] = i; x <<= 1; if (x & 0x100) x ^= 0x11d; }
  for (let i = 255; i < 512; i++) EXP[i] = EXP[i - 255];
})();
const gmul = (a, b) => (a === 0 || b === 0) ? 0 : EXP[LOG[a] + LOG[b]];
const gdiv = (a, b) => a === 0 ? 0 : EXP[(LOG[a] + 255 - LOG[b]) % 255];
const NSYM = 32;
const RS_GEN = (function () { // highest degree first, monic
  let g = [1];
  for (let i = 0; i < NSYM; i++) {
    const n = new Array(g.length + 1).fill(0);
    for (let j = 0; j < g.length; j++) { n[j] ^= g[j]; n[j + 1] ^= gmul(g[j], EXP[i]); }
    g = n;
  }
  return g;
})();

function rsEncodeChunk(msg) {
  const par = new Uint8Array(NSYM);
  for (let i = 0; i < msg.length; i++) {
    const fb = msg[i] ^ par[0];
    for (let j = 0; j < NSYM - 1; j++) par[j] = par[j + 1] ^ gmul(RS_GEN[j + 1], fb);
    par[NSYM - 1] = gmul(RS_GEN[NSYM], fb);
  }
  return concatBytes([msg, par]);
}
function rsProtect(bytes) {
  const parts = [], k = 255 - NSYM;
  for (let off = 0; off < bytes.length; off += k) parts.push(rsEncodeChunk(bytes.slice(off, off + k)));
  return concatBytes(parts);
}

// Berlekamp-Massey over a syndrome-like sequence; returns {C (low degree first), L}.
function rsBM(S) {
  let C = [1], B = [1], L = 0, m = 1, b = 1;
  for (let k = 0; k < S.length; k++) {
    let d = S[k];
    for (let i = 1; i <= L; i++) d ^= gmul(C[i] || 0, S[k - i]);
    if (d === 0) { m++; continue; }
    const T = C.slice();
    const coef = gdiv(d, b);
    while (C.length < B.length + m) C.push(0);
    for (let i = 0; i < B.length; i++) C[i + m] ^= gmul(coef, B[i]);
    if (2 * L <= k) { L = k + 1 - L; B = T; b = d; m = 1; } else m++;
  }
  while (C.length > 1 && C[C.length - 1] === 0) C.pop();
  return { C, L };
}
function polyMulTrunc(a, b, lim) { // low degree first, truncated to lim terms
  const o = new Array(Math.min(lim, a.length + b.length - 1)).fill(0);
  for (let i = 0; i < a.length; i++) {
    if (!a[i]) continue;
    for (let j = 0; j < b.length && i + j < o.length; j++) o[i + j] ^= gmul(a[i], b[j]);
  }
  return o;
}
function rsSyndromes(r) {
  const S = new Array(NSYM).fill(0);
  for (let j = 0; j < NSYM; j++) {
    let s = 0;
    for (let i = 0; i < r.length; i++) s = gmul(s, EXP[j]) ^ r[i];
    S[j] = s;
  }
  return S;
}
// Errors-and-erasures decode of one chunk (<= 255 bytes). `erase` = byte indices known bad.
// Same capability as reedsolo's decode(erase_pos=...): 2*errors + erasures <= 32.
function rsDecodeChunk(r, erase) {
  erase = erase || [];
  const n = r.length, f = erase.length;
  if (n <= NSYM || n > 255 || f > NSYM) return null;
  const S = rsSyndromes(r);
  if (!S.some(Boolean)) return r.slice(0, n - NSYM);
  let G = [1]; // erasure locator, prod(1 + X_e x)
  for (const i of erase) {
    const X = EXP[(n - 1 - i) % 255], ng = new Array(G.length + 1).fill(0);
    for (let j = 0; j < G.length; j++) { ng[j] ^= G[j]; ng[j + 1] ^= gmul(G[j], X); }
    G = ng;
  }
  const T = f ? polyMulTrunc(S, G, NSYM) : S;
  const { C, L } = rsBM(T.slice(f));
  if (2 * L > NSYM - f || C.length - 1 !== L) return null;
  const psi = polyMulTrunc(C, G, 255), omega = polyMulTrunc(S, psi, NSYM);
  const out = Uint8Array.from(r);
  let found = 0;
  for (let p = 0; p < n; p++) {
    const xi = EXP[(255 - p) % 255], xi2 = gmul(xi, xi);
    let lv = 0, xp = 1;
    for (let i = 0; i < psi.length; i++) { lv ^= gmul(psi[i], xp); xp = gmul(xp, xi); }
    if (lv !== 0) continue;
    let ov = 0; xp = 1;
    for (let i = 0; i < omega.length; i++) { ov ^= gmul(omega[i], xp); xp = gmul(xp, xi); }
    let dv = 0; xp = 1;
    for (let i = 1; i < psi.length; i += 2) { dv ^= gmul(psi[i], xp); xp = gmul(xp, xi2); }
    if (dv === 0) return null;
    out[n - 1 - p] ^= gmul(EXP[p], gdiv(ov, dv));
    found++;
  }
  if (found !== L + f) return null;
  if (rsSyndromes(out).some(Boolean)) return null;
  return out.slice(0, n - NSYM);
}
function rsRecover(bytes) {
  const parts = [];
  for (let off = 0; off < bytes.length; off += 255) {
    const d = rsDecodeChunk(bytes.slice(off, off + 255));
    if (!d) return null;
    parts.push(d);
  }
  return concatBytes(parts);
}

/* ---------- Frame (v1 parse, v2 build+parse) ---------- */
const MODES = { rom: 0, turbo: 1, hyper: 2, afsk: 3, ultrasonic: 4, acoustic_fast: 5, acoustic_balanced: 6, acoustic_robust: 7, acoustic_ultra_fast: 8, acoustic_ultra_robust: 9 };
const MODE_NAMES = ['rom', 'turbo', 'hyper', 'afsk', 'ultrasonic', 'acoustic_fast', 'acoustic_balanced', 'acoustic_robust', 'acoustic_ultra_fast', 'acoustic_ultra_robust'];
const TYPES = { url: 0, text: 1, wifi: 2, vcard: 3 };
const TYPE_NAMES = ['url', 'text', 'wifi', 'vcard'];
const MAX_URL = 256, MAX_OTHER = 1024;
const maxPayload = t => t === 0 ? MAX_URL : MAX_OTHER;

function crc16(b) {
  let crc = 0xFFFF;
  for (let i = 0; i < b.length; i++) {
    crc ^= b[i] << 8;
    for (let k = 0; k < 8; k++) crc = (crc & 0x8000) ? ((crc << 1) ^ 0x1021) & 0xFFFF : (crc << 1) & 0xFFFF;
  }
  return crc;
}

function buildFrame(payload, mode, ptype) {
  ptype = ptype || 0;
  if (!(ptype in TYPE_NAMES)) throw new Error('unknown payload type');
  if (payload.length > maxPayload(ptype)) throw new Error('payload too long: ' + payload.length + ' > ' + maxPayload(ptype));
  const body = concatBytes([Uint8Array.of((2 << 4) | mode, ptype, payload.length >> 8, payload.length & 255), payload]);
  const crc = crc16(body);
  return rsProtect(concatBytes([Uint8Array.of(0x42, 0x53), body, Uint8Array.of(crc >> 8, crc & 255)]));
}

function parseFrame(data) {
  const core = rsRecover(data);
  if (!core || core.length < 6 || core[0] !== 0x42 || core[1] !== 0x53) return null;
  const vm = core[2], ver = vm >> 4, mode = vm & 15;
  if (mode > 9) return null;
  let ptype, len, hdr;
  if (ver === 1) { ptype = 0; len = core[3]; hdr = 4; }
  else if (ver === 2) {
    if (core.length < 8) return null;
    ptype = core[3]; if (ptype > 3) return null;
    len = (core[4] << 8) | core[5]; hdr = 6;
  } else return null;
  if (core.length !== hdr + len + 2) return null;
  const crc = (core[core.length - 2] << 8) | core[core.length - 1];
  if (crc16(core.slice(2, core.length - 2)) !== crc) return null;
  return { mode, ptype, version: ver, payload: core.slice(hdr, hdr + len) };
}

/* ---------- Prefix table / URL ---------- */
const PREFIXES = {
  0x80: 'https://www.', 0x81: 'https://', 0x82: 'http://www.', 0x83: 'http://',
  0x84: '.com/', 0x85: '.com', 0x86: '.org/', 0x87: '.org', 0x88: '.net/', 0x89: '.net',
  0x8A: '.co.uk/', 0x8B: '.co.uk', 0x8C: '.io/', 0x8D: '.io',
  0x8E: 'youtube.com/watch?v=', 0x8F: 'github.com/', 0x90: 'index.html', 0x91: '?utm_source='
};
const ENC_TABLE = Object.keys(PREFIXES).map(k => [+k, PREFIXES[k]]).sort((a, b) => b[1].length - a[1].length);
function prefixDecode(b) {
  let s = '';
  for (const c of b) {
    if (c >= 0x20 && c <= 0x7E) s += String.fromCharCode(c);
    else if (PREFIXES[c] !== undefined) s += PREFIXES[c];
    else throw new Error('bad payload byte 0x' + c.toString(16));
  }
  return s;
}
function prefixEncode(url) {
  const out = []; let i = 0;
  while (i < url.length) {
    let hit = false;
    for (const [code, text] of ENC_TABLE) if (url.startsWith(text, i)) { out.push(code); i += text.length; hit = true; break; }
    if (hit) continue;
    const o = url.charCodeAt(i);
    if (o < 0x20 || o > 0x7E) throw new Error('cannot encode character at index ' + i);
    out.push(o); i++;
  }
  return Uint8Array.from(out);
}

const SAFE_CH = "/?:@!$&'()*+,;=%";
function quotePart(s) {
  s = s.replace(/%(?![0-9A-Fa-f]{2})/g, '%25');
  let o = '';
  for (const ch of s) {
    if (/[A-Za-z0-9_.\-~]/.test(ch) || SAFE_CH.includes(ch)) o += ch;
    else for (const b of new TextEncoder().encode(ch)) o += '%' + b.toString(16).toUpperCase().padStart(2, '0');
  }
  return o;
}
// Mirrors baudspectrum.rx.security.validate (returns sanitised ASCII URL or throws).
function validateUrl(u) {
  if (typeof u !== 'string') throw new Error('URL must be a string');
  const junk = ch => /[\s\p{C}]/u.test(ch);
  const chars = Array.from(u);
  let a = 0, z = chars.length;
  while (a < z && junk(chars[a])) a++;
  while (z > a && junk(chars[z - 1])) z--;
  const text = chars.slice(a, z).join('');
  if (!text) throw new Error('empty URL');
  if (/\p{C}/u.test(text)) throw new Error('control characters not allowed');
  const m = /^([A-Za-z][A-Za-z0-9+.\-]*):\/\/([^\/?#]*)([^?#]*)(?:\?([^#]*))?(?:#(.*))?$/s.exec(text);
  if (!m) throw new Error('only http and https URLs are allowed');
  const scheme = m[1].toLowerCase();
  if (scheme !== 'http' && scheme !== 'https') throw new Error('only http and https URLs are allowed');
  const netloc = m[2];
  if (netloc.includes('@')) throw new Error('userinfo not allowed');
  const pm = /^(.*?)(?::(\d*))?$/.exec(netloc);
  let host = pm[1], port = pm[2];
  if (!host) throw new Error('missing host');
  if (port !== undefined && port !== '' && +port > 65535) throw new Error('invalid port');
  try { host = new URL('http://' + host).hostname; } catch (e) { throw new Error('invalid host'); }
  if (!host.split('.').every(l => /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/.test(l))) throw new Error('invalid host');
  let out = scheme + '://' + host;
  if (port) out += ':' + (+port);
  out += quotePart(m[3]);
  if (m[4]) out += '?' + quotePart(m[4]);
  if (m[5]) out += '#' + quotePart(m[5]);
  if (out.length > 256) throw new Error('URL longer than 256 characters');
  return out;
}

/* ---------- Typed payloads ---------- */
const stripControl = s => Array.from(s).filter(ch => ch === '\n' || ch === '\t' || !/\p{C}/u.test(ch)).join('');
const hasBadControl = s => Array.from(s).some(ch => ch !== '\n' && ch !== '\t' && /\p{C}/u.test(ch));
const utf8 = s => new TextEncoder().encode(s);

function splitUnescaped(body) {
  const f = []; let cur = '', i = 0;
  while (i < body.length) {
    const ch = body[i];
    if (ch === '\\') { cur += body.slice(i, i + 2); i += 2; continue; }
    if (ch === ';') { f.push(cur); cur = ''; } else cur += ch;
    i++;
  }
  f.push(cur);
  return f;
}
function unescapeWifi(v) {
  let o = '';
  for (let i = 0; i < v.length; i++) {
    if (v[i] === '\\') {
      if (i + 1 >= v.length || !'\;,:"'.includes(v[i + 1])) throw new Error('invalid escape in WIFI field');
      o += v[i + 1]; i++;
    } else o += v[i];
  }
  return o;
}
function checkWifi(text) {
  if (!(text.startsWith('WIFI:') && text.endsWith(';;'))) throw new Error('WIFI payload must be WIFI:T:<auth>;S:<ssid>;P:<pass>;;');
  const f = splitUnescaped(text.slice(5, -2));
  if (f.length !== 3 || !f.every((x, i) => x.startsWith('TSP'[i] + ':'))) throw new Error('WIFI payload must have fields T, S, P in that order');
  const [auth, ssid, password] = f.map(x => unescapeWifi(x.slice(2)));
  if (!['WPA', 'WEP', 'nopass'].includes(auth)) throw new Error('unknown WIFI auth type');
  if (!ssid || utf8(ssid).length > 32) throw new Error('WIFI SSID must be 1-32 bytes');
  if (auth !== 'nopass' && !password) throw new Error('WIFI password is required unless T:nopass');
  return { auth, ssid, password };
}
const VCARD_PROPS = ['FN', 'TEL', 'EMAIL', 'ORG', 'URL', 'NOTE'];
function checkVcard(text) {
  const lines = text.split('\n');
  if (lines.length && lines[lines.length - 1] === '') lines.pop();
  if (lines.length < 4 || lines[0] !== 'BEGIN:VCARD' || lines[1] !== 'VERSION:3.0') throw new Error('VCARD must start with BEGIN:VCARD and VERSION:3.0');
  if (lines[lines.length - 1] !== 'END:VCARD') throw new Error('VCARD must end with END:VCARD');
  const fields = [];
  for (const line of lines.slice(2, -1)) {
    const m = /^([A-Z]+)((?:;[A-Z]+=[A-Za-z0-9._,-]+)*):(.+)$/.exec(line);
    if (!m || !VCARD_PROPS.includes(m[1])) throw new Error('VCARD property not allowed: ' + line.slice(0, 32));
    fields.push({ name: m[1], params: m[2], value: m[3] });
  }
  if (!fields.some(f => f.name === 'FN')) throw new Error('VCARD requires an FN line');
  return fields;
}
const typeId = t => typeof t === 'number' ? t : TYPES[String(t).toLowerCase()];

/** Payload bytes for (type, text); throws on invalid input. */
function encodePayload(type, text) {
  const t = typeId(type);
  if (!(t in TYPE_NAMES)) throw new Error('unknown payload type: ' + type);
  if (t === 0) {
    const p = prefixEncode(validateUrl(text));
    if (p.length > MAX_URL) throw new Error('URL too long after encoding');
    return p;
  }
  text = stripControl(text);
  if (t === 2) checkWifi(text);
  else if (t === 3) checkVcard(text);
  const d = utf8(text);
  if (d.length > MAX_OTHER) throw new Error('payload too long: ' + d.length + ' > ' + MAX_OTHER + ' bytes');
  return d;
}

/** r = decodeBuffer result -> {type, text, fields?}; throws on invalid payload. */
function decodeMessage(r) {
  const t = r.ptype | 0;
  if (!(t in TYPE_NAMES)) throw new Error('unknown payload type');
  if (t === 0) return { type: 'url', text: validateUrl(prefixDecode(r.payload)) };
  if (r.payload.length > MAX_OTHER) throw new Error('payload too long');
  const text = new TextDecoder('utf-8', { fatal: true }).decode(r.payload);
  if (hasBadControl(text)) throw new Error('control characters not allowed in payload');
  if (t === 1) return { type: 'text', text };
  if (t === 2) return { type: 'wifi', text, fields: checkWifi(text) };
  return { type: 'vcard', text, fields: checkVcard(text) };
}

/* ---------- Filters ---------- */
function biquad(x, type, f, q, sr) {
  const w0 = 2 * Math.PI * Math.min(f, sr * 0.45) / sr, c = Math.cos(w0), al = Math.sin(w0) / (2 * q);
  let b0, b1, b2;
  if (type === 'lp') { b0 = (1 - c) / 2; b1 = 1 - c; b2 = b0; } else { b0 = (1 + c) / 2; b1 = -(1 + c); b2 = b0; }
  const a0 = 1 + al, a1 = -2 * c / a0, a2 = (1 - al) / a0;
  b0 /= a0; b1 /= a0; b2 /= a0;
  const y = new Float32Array(x.length);
  let x1 = 0, x2 = 0, y1 = 0, y2 = 0;
  for (let i = 0; i < x.length; i++) {
    const xi = x[i], v = b0 * xi + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2;
    x2 = x1; x1 = xi; y2 = y1; y1 = v; y[i] = v;
  }
  return y;
}
const lp2 = (x, f, sr) => biquad(x, 'lp', f, 0.7071067811865476, sr);
const lp4 = (x, f, sr) => biquad(biquad(x, 'lp', f, 0.5411961, sr), 'lp', f, 1.3065630, sr);
const hp4 = (x, f, sr) => biquad(biquad(x, 'hp', f, 0.5411961, sr), 'hp', f, 1.3065630, sr);
const bandpass = (x, lo, hi, sr) => lp4(hp4(x, lo, sr), Math.min(hi, 0.45 * sr), sr);

// Block-wise peak-following AGC (port of modem/agc.py)
function agc(x, sr, target) {
  target = target || 0.5;
  const B = 32, n = x.length, y = new Float32Array(n);
  const aAtt = 1 - Math.exp(-B / (0.01 * sr)), aRel = 1 - Math.exp(-B / (0.5 * sr));
  let env = 0;
  for (let s = 0; s < n; s += B) {
    const e = Math.min(n, s + B);
    let p = 0; for (let i = s; i < e; i++) { const a = Math.abs(x[i]); if (a > p) p = a; }
    env += (p - env) * (p > env ? aAtt : aRel);
    const g = target / Math.max(env, p, 1e-3);
    for (let i = s; i < e; i++) y[i] = x[i] * g;
  }
  return y;
}

// Hysteresis zero-crossing times (sub-sample), as modem/spectrum.py
function crossings(x, h) {
  const t = []; let state = 0, cand = -1;
  for (let i = 1; i < x.length; i++) {
    const a = x[i - 1], b = x[i];
    if ((a > 0) !== (b > 0)) cand = i - 1 + a / (a - b + 1e-30);
    if (state !== 1 && b > h) { if (state !== 0 && cand >= 0) t.push(cand); state = 1; }
    else if (state !== -1 && b < -h) { if (state !== 0 && cand >= 0) t.push(cand); state = -1; }
  }
  return t;
}

/* ---------- Spectrum modem ---------- */
const TCLK = 3.5e6, PILOT_T = 2168, SYNC1_T = 667, SYNC2_T = 735, BIT0_T = 855, BIT1_T = 1710, END_T = 945;
const SPEED = { rom: 1, turbo: 2, hyper: 3 };
const BAND_HZ = [4000, 8000, 12000], WIDE_HZ = 16000, LOW_HZ = 100;

function spectrumModulate(frame, speed, sr) {
  const k = sr / TCLK / SPEED[speed], pilot = PILOT_T * k;
  const nPilot = Math.max(1, pyRound(0.5 * sr / pilot));
  const halves = [];
  for (let i = 0; i < nPilot; i++) halves.push(pilot);
  halves.push(SYNC1_T * k, SYNC2_T * k);
  for (const byte of frame) for (let b = 7; b >= 0; b--) { const h = (byte >> b & 1 ? BIT1_T : BIT0_T) * k; halves.push(h, h); }
  halves.push(END_T * k);
  const edges = new Float64Array(halves.length); let acc = 0;
  for (let i = 0; i < halves.length; i++) { acc += halves[i]; edges[i] = acc; }
  const nWave = Math.ceil(acc), tail = pyRound(0.1 * sr);
  const wave = new Float32Array(nWave + tail);
  let e = 0;
  for (let i = 0; i < nWave; i++) { while (e < edges.length && edges[e] <= i) e++; wave[i] = (e % 2 === 0) ? 0.8 : -0.8; }
  return lp2(wave, Math.min(12000, 0.45 * sr), sr);
}

function spectrumDemod(x, sr) { // x: bandpassed + AGC'd; returns raw frame byte arrays
  const t = crossings(x, 0.05), frames = [], sil = 0.005 * sr;
  let state = 0, count = 0, mean = 0, pend = null, bits = [], ref0 = 0;
  const reset = () => { state = 0; count = 0; mean = 0; pend = null; bits = []; ref0 = 0; };
  const finish = () => {
    const nb = bits.length >> 3;
    if (nb * 8 >= 32) {
      const o = new Uint8Array(nb);
      for (let i = 0; i < nb; i++) { let v = 0; for (let k = 0; k < 8; k++) v = (v << 1) | bits[i * 8 + k]; o[i] = v; }
      frames.push(o);
    }
    reset();
  };
  for (let i = 1; i < t.length; i++) {
    const d = t[i] - t[i - 1];
    if (d > sil) { if (state === 2) finish(); reset(); continue; }
    if (state === 0) {
      if (count === 0) { mean = d; count = 1; }
      else if (Math.abs(d - mean) < 0.25 * mean) { count++; mean += (d - mean) / Math.min(count, 64); }
      else if (count >= 200 && d < 0.55 * mean) state = 1;
      else { mean = d; count = 1; }
    } else if (state === 1) { state = 2; ref0 = mean * BIT0_T / PILOT_T; }
    else {
      const r = ref0;
      if (!(0.45 * r <= d && d <= 2.7 * r)) { finish(); continue; }
      if (pend === null) { pend = d; continue; }
      const s = pend + d; pend = null;
      const bit = s > 3.0 * r ? 1 : 0;
      bits.push(bit);
      ref0 = r + 0.05 * (s / (bit ? 4.0 : 2.0) - r);
    }
  }
  if (state === 2) finish();
  return frames;
}

/* ---------- FSK modem (AFSK + ultrasonic) ---------- */
const SYNC = [0x2D, 0xD4];
const AFSK = { mark: 1200, space: 2200, baud: 1200 };
const ULTRA = { mark: 18000, space: 19500, baud: 600 };

function fskModulate(frame, sr, p) {
  const bits = [];
  for (const byte of [...SYNC, ...frame]) { bits.push(0); for (let i = 0; i < 8; i++) bits.push((byte >> i) & 1); bits.push(1); }
  const sps = sr / p.baud, nP = pyRound(0.5 * sr), nT = pyRound(0.1 * sr);
  const edges = new Array(bits.length + 1);
  for (let i = 0; i <= bits.length; i++) edges[i] = pyRound(i * sps);
  const out = new Float32Array(nP + edges[bits.length] + nT);
  let cum = 0, o = 0;
  const put = f => { cum += f; out[o++] = 0.8 * Math.sin(2 * Math.PI * cum / sr); };
  for (let i = 0; i < nP; i++) put(p.mark);
  for (let b = 0; b < bits.length; b++) { const f = bits[b] ? p.mark : p.space, n = edges[b + 1] - edges[b]; for (let i = 0; i < n; i++) put(f); }
  for (let i = 0; i < nT; i++) put(p.mark);
  return out;
}

function afskMetrics(x, sr, p) {
  const n = x.length, win = Math.max(2, pyRound(sr / p.baud));
  const sums = f => {
    const c = new Float64Array(n + 1), s = new Float64Array(n + 1), w = f / sr;
    for (let i = 0; i < n; i++) {
      const ph = 2 * Math.PI * ((i * w) % 1.0);
      c[i + 1] = c[i] + x[i] * Math.cos(ph); s[i + 1] = s[i] + x[i] * Math.sin(ph);
    }
    const e = new Float64Array(n);
    for (let i = 0; i < n; i++) { const j = Math.max(0, i + 1 - win), a = c[i + 1] - c[j], b = s[i + 1] - s[j]; e[i] = a * a + b * b; }
    return e;
  };
  const em = sums(p.mark), es = sums(p.space), d = new Float64Array(n), e = new Float64Array(n);
  for (let i = 0; i < n; i++) { d[i] = em[i] - es[i]; e[i] = Math.max(em[i], es[i]); }
  return { d, e };
}

// Frequency-discriminator front end (port of modem/ultrasonic.py Demod._metrics)
function ultraMetrics(x, sr, p) {
  const n = x.length, win = Math.max(2, pyRound(sr / p.baud)), TAPS = 41;
  const centre = 0.5 * (p.mark + p.space);
  const taps = new Float64Array(TAPS); let ts = 0;
  for (let i = 0; i < TAPS; i++) {
    const k = i - (TAPS - 1) / 2, a = Math.PI * 2 * 2200 / sr * k;
    taps[i] = (k === 0 ? 1 : Math.sin(a) / a) * (0.54 - 0.46 * Math.cos(2 * Math.PI * i / (TAPS - 1)));
    ts += taps[i];
  }
  for (let i = 0; i < TAPS; i++) taps[i] /= ts;
  const mr = new Float64Array(n), mi = new Float64Array(n);
  for (let i = 0; i < n; i++) { const ph = 2 * Math.PI * ((i * (centre / sr)) % 1.0); mr[i] = x[i] * Math.cos(ph); mi[i] = -x[i] * Math.sin(ph); }
  const zr = new Float64Array(n), zi = new Float64Array(n);
  for (let i = 0; i < n; i++) {
    let a = 0, b = 0; const kmax = Math.min(TAPS - 1, i);
    for (let k = 0; k <= kmax; k++) { a += taps[k] * mr[i - k]; b += taps[k] * mi[i - k]; }
    zr[i] = a; zi[i] = b;
  }
  const pr = new Float64Array(n + 1), pi = new Float64Array(n + 1), pe = new Float64Array(n + 1);
  for (let i = 0; i < n; i++) { // prod = z[i]*conj(z[i-1]); z[-1] = 0
    const ar = i ? zr[i - 1] : 0, ai = i ? zi[i - 1] : 0;
    pr[i + 1] = pr[i] + zr[i] * ar + zi[i] * ai;
    pi[i + 1] = pi[i] + zi[i] * ar - zr[i] * ai;
    pe[i + 1] = pe[i] + zr[i] * zr[i] + zi[i] * zi[i];
  }
  const d = new Float64Array(n), energy = new Float64Array(n);
  const alpha = 1 / (0.015 * sr), pdecay = Math.exp(-1 / (1.0 * sr));
  let a = 1, peak = 0;
  for (let i = 0; i < n; i++) {
    const j = Math.max(0, i + 1 - win);
    const f = Math.atan2(pi[i + 1] - pi[j], pr[i + 1] - pr[j]) * (sr / (2 * Math.PI));
    const e = pe[i + 1] - pe[j];
    energy[i] = e;
    peak = e > peak * pdecay ? e : peak * pdecay;
    const fAbs = centre + f, mid = centre * a;
    d[i] = mid - fAbs;
    if (e > 0.5 * peak) {
      const est = fAbs / (fAbs < mid ? p.mark : p.space);
      a += alpha * (est - a);
      a = a < 0.96 ? 0.96 : a > 1.04 ? 1.04 : a;
    } else if (e <= 0.1 * peak) a += alpha * (1 - a);
  }
  return { d, e: energy };
}

// Port of afsk.FSKDemod.feed over a whole buffer. m = {d, e} per-sample metrics.
function fskDemod(m, sr, p, clockGain) {
  const { d, e } = m, n = d.length;
  const sps = sr / p.baud, lossN = Math.max(1, pyRound(0.010 * sr)), decay = Math.exp(-1 / sr), needMark = 16 * sps;
  const frames = [];
  let ref = 0, nocar = 0, prevMark = true;
  let state = 0, markRun = 0, syncPos = 0, inFrame = false, buf = [], bit = 0, acc = 0, nextT = 0;
  const reset = () => { state = 0; markRun = 0; syncPos = 0; inFrame = false; buf = []; bit = 0; acc = 0; nextT = 0; };
  const end = () => { if (inFrame && buf.length) frames.push(Uint8Array.from(buf)); reset(); };
  for (let i = 0; i < n; i++) {
    const ei = e[i], rd = ref * decay;
    ref = ei > rd ? ei : rd;
    const car = ei > 0.1 * ref, isMark = d[i] > 0;
    if (car) nocar = 0; else { nocar++; if (nocar === lossN) end(); }
    if (clockGain && isMark !== prevMark && state === 1) {
      const err = i - (nextT - sps / 2);
      if (err > -sps / 2 && err < sps / 2) nextT += clockGain * err;
    }
    prevMark = isMark;
    if (state === 0) {
      if (!car) markRun = 0;
      else if (isMark) markRun++;
      else {
        if (syncPos || inFrame || markRun >= needMark) { state = 1; bit = 0; acc = 0; nextT = i + sps / 2 - 1; }
        markRun = 0;
      }
    } else if (i >= nextT) {
      nextT += sps;
      let ok = car;
      if (ok) {
        if (bit === 0) ok = !isMark;
        else if (bit <= 8) acc |= (isMark ? 1 : 0) << (bit - 1);
        else ok = isMark;
      }
      if (!ok) end();
      else if (bit < 9) bit++;
      else { // byte done
        state = 0; markRun = 0;
        if (inFrame) buf.push(acc);
        else if (acc === SYNC[syncPos]) { syncPos++; if (syncPos === SYNC.length) inFrame = true; }
        else syncPos = 0;
      }
    }
  }
  end();
  return frames;
}

/* ---------- Pilot-based mode detection (port of modem/detect.py) ---------- */
function fftPow(re, im) { // in-place radix-2
  const n = re.length;
  for (let i = 1, j = 0; i < n; i++) {
    let bit = n >> 1;
    for (; j & bit; bit >>= 1) j ^= bit;
    j ^= bit;
    if (i < j) { let t = re[i]; re[i] = re[j]; re[j] = t; t = im[i]; im[i] = im[j]; im[j] = t; }
  }
  for (let len = 2; len <= n; len <<= 1) {
    const ang = -2 * Math.PI / len, wr = Math.cos(ang), wi = Math.sin(ang);
    for (let i = 0; i < n; i += len) {
      let cr = 1, ci = 0;
      for (let k = 0; k < len / 2; k++) {
        const a = i + k, b = a + len / 2;
        const tr = re[b] * cr - im[b] * ci, ti = re[b] * ci + im[b] * cr;
        re[b] = re[a] - tr; im[b] = im[a] - ti; re[a] += tr; im[a] += ti;
        const nr = cr * wr - ci * wi; ci = cr * wi + ci * wr; cr = nr;
      }
    }
  }
}
const pilotHz = f => TCLK * f / (2 * PILOT_T);
const CANDIDATES = [[pilotHz(1), 'rom'], [pilotHz(2), 'turbo'], [pilotHz(3), 'hyper'], [1200, 'afsk'], [18000, 'ultrasonic'], [19500, 'ultrasonic']];
function detectMode(x, sr) {
  const win = pyRound(0.3 * sr), hop = pyRound(0.05 * sr);
  let N = 1; while (N < win) N <<= 1;
  const re = new Float64Array(N), im = new Float64Array(N), han = new Float64Array(win);
  for (let i = 0; i < win; i++) han[i] = 0.5 - 0.5 * Math.cos(2 * Math.PI * i / (win - 1));
  const lim = Math.min(x.length, 10 * sr);
  for (let s = 0; s + win <= lim; s += hop) {
    let mean = 0; for (let i = 0; i < win; i++) mean += x[s + i]; mean /= win;
    let ss = 0; for (let i = 0; i < win; i++) { const v = x[s + i] - mean; ss += v * v; }
    if (Math.sqrt(ss / win) < 1e-3) continue;
    for (let i = 0; i < N; i++) { re[i] = i < win ? (x[s + i] - mean) * han[i] : 0; im[i] = 0; }
    fftPow(re, im);
    const half = N >> 1, pw = new Float64Array(half + 1), df = sr / N;
    let tot = 0, pk = 0;
    for (let i = 0; i <= half; i++) { pw[i] = i * df < 300 ? 0 : re[i] * re[i] + im[i] * im[i]; tot += pw[i]; if (pw[i] > pw[pk]) pk = i; }
    if (tot <= 0) continue;
    const f = pk * df; let near = 0;
    for (let i = 0; i <= half; i++) if (Math.abs(i * df - f) <= 0.04 * f) near += pw[i];
    if (near / tot < 0.3) continue;
    for (const [c, m] of CANDIDATES) if (Math.abs(f - c) <= 0.04 * c) return m;
  }
  return null;
}

/* ---------- Acoustic modem (port of modem/acoustic.py, docs/protocol.md section 12) ---------- */
const AC_TONES = 64, AC_GROUPS = 4, AC_GSIZE = 16, AC_PEAK = 0.8;
const AC_CHIRP_F0 = 600, AC_CHIRP_F1 = 6000, AC_ULTRA_F0 = 18500, AC_ULTRA_F1 = 21000, AC_CHIRP_S = 0.15, AC_CHIRP_TAPER_S = 0.01, AC_CHIRP_AMP = 0.9;
const AC_ARP_HZ = [523.25, 659.25, 880.0, 1046.5, 1318.5, 1760.0], AC_ARP_NOTE_S = 0.05, AC_ARP_AMP = 0.25;
const AC_PRE_S = 0.05, AC_GAP_S = 0.03, AC_TAIL_S = 0.15, AC_NTRAIN = 2, AC_NHEADER = 3;
const AC_TRAIN_AMP = 0.5, AC_TONE_AMP = 0.25, AC_MAX_FRAME = 2047;
const AC_DETECT = 0.2, AC_END_THRESHOLD = 0.1, AC_MAX_DRIFT = 0.005, AC_GOLDEN = 0.6180339887;
const AC_RATIO_STEP = 0.0005, AC_RATIO_RANGE = 0.0015; // header clock-ratio hypotheses of the ultra modes (comb repeats every df)
const AC_PARAMS = {
  fast: { ts: 0.022, tg: 0.006, ramp: 0.002, delay: 0.002, win: 0.020, f0: 1000, df: 50, chirp: 'up', mode: 5 },
  balanced: { ts: 0.045, tg: 0.012, ramp: 0.003, delay: 0.005, win: 0.040, f0: 1000, df: 75, chirp: 'down', mode: 6 },
  robust: { ts: 0.090, tg: 0.025, ramp: 0.004, delay: 0.010, win: 0.080, f0: 1000, df: 75, chirp: 'updown', mode: 7 },
  // near-ultrasonic: no arpeggio, header clock-ratio search (docs/protocol.md section 12.6)
  ultra_fast: { ts: 0.030, tg: 0.006, ramp: 0.005, delay: 0.005, win: 0.025, f0: 18550, df: 40, chirp: 'uup', mode: 8, ultra: true },
  ultra_robust: { ts: 0.056, tg: 0.020, ramp: 0.006, delay: 0.006, win: 0.050, f0: 18550, df: 40, chirp: 'udown', mode: 9, ultra: true }
};
const AC_SPEED_BY_MODE = { 5: 'fast', 6: 'balanced', 7: 'robust', 8: 'ultra_fast', 9: 'ultra_robust' };
const AC_SPEED_BY_CHIRP = { up: 'fast', down: 'balanced', updown: 'robust', uup: 'ultra_fast', udown: 'ultra_robust' };
const AC_CHIRP_ORDER = ['up', 'down', 'updown', 'uup', 'udown'];
const AC_PARTS = { up: ['up'], down: ['down'], updown: ['up', 'down'], uup: ['uup'], udown: ['udown'] };
const AC_SWEEPS = { up: [AC_CHIRP_F0, AC_CHIRP_F1], down: [AC_CHIRP_F1, AC_CHIRP_F0], uup: [AC_ULTRA_F0, AC_ULTRA_F1], udown: [AC_ULTRA_F1, AC_ULTRA_F0] };
const AC_PART_IDX = { up: 0, down: 1, uup: 2, udown: 3 }; // ChirpCorrelator template order
const AC_GRAY = Array.from({ length: 16 }, (_, v) => v ^ (v >> 1));
const AC_GRAY_INV = (function () { const g = new Array(16); for (let v = 0; v < 16; v++) g[AC_GRAY[v]] = v; return g; })();
const isAcousticMode = m => m in AC_SPEED_BY_MODE;

function acStride(m) {
  let a = Math.floor(m * AC_GOLDEN) | 1;
  const gcd = (x, y) => { while (y) { const t = x % y; x = y; y = t; } return x; };
  while (gcd(a, m) !== 1) a += 2;
  return a;
}
function acSlotIndex(m) { const a = acStride(m), o = new Int32Array(m); for (let p = 0; p < m; p++) o[p] = (p * a) % m; return o; }
function acHeaderNibbles(nbytes) {
  const n0 = (nbytes >> 8) & 7, n1 = (nbytes >> 4) & 15, n2 = nbytes & 15;
  return [n0, n1, n2, (n0 + 3 * n1 + 5 * n2 + 10) & 15];
}
function acParseHeader(n) {
  if (n[0] > 7 || n[3] !== ((n[0] + 3 * n[1] + 5 * n[2] + 10) & 15)) return 0;
  const nb = (n[0] << 8) | (n[1] << 4) | n[2];
  return nb >= 8 ? nb : 0;
}
const acNSymbols = nbytes => (nbytes + 1) >> 1;
const acTimeline = p => { // [period, t_train, chirp_len] in seconds, relative to chirp start
  const chirpLen = AC_CHIRP_S * AC_PARTS[p.chirp].length;
  return [p.ts + p.tg, chirpLen + AC_GAP_S, chirpLen];
};

function acTaper(n, taper) {
  const env = new Float64Array(n).fill(1), k = Math.min(taper, n >> 1);
  for (let i = 0; i < k; i++) { const r = 0.5 - 0.5 * Math.cos(Math.PI * (i + 0.5) / k); env[i] = r; env[n - 1 - i] = r; }
  return env;
}
function acSweep(part, sr) { // complex sweep with Tukey taper
  const [fa, fb] = AC_SWEEPS[part], n = pyRound(AC_CHIRP_S * sr), env = acTaper(n, pyRound(AC_CHIRP_TAPER_S * sr));
  const re = new Float64Array(n), im = new Float64Array(n);
  for (let i = 0; i < n; i++) {
    const t = i / sr, ph = 2 * Math.PI * (fa * t + (fb - fa) * t * t / (2 * AC_CHIRP_S));
    re[i] = Math.cos(ph) * env[i]; im[i] = Math.sin(ph) * env[i];
  }
  return { re, im, n };
}
const acTemplateCache = new Map();
function acTemplates(sr) {
  let t = acTemplateCache.get(sr);
  if (!t) { t = {}; for (const k of Object.keys(AC_SWEEPS)) t[k] = acSweep(k, sr); acTemplateCache.set(sr, t); }
  return t;
}
function acChirpWave(kind, sr) {
  const t = acTemplates(sr), parts = AC_PARTS[kind].map(k => t[k]);
  const out = new Float64Array(parts.reduce((a, p) => a + p.n, 0)); let o = 0;
  for (const p of parts) { for (let i = 0; i < p.n; i++) out[o + i] = AC_CHIRP_AMP * p.re[i]; o += p.n; }
  return out;
}
function acArpeggio(sr) {
  const n = pyRound(AC_ARP_NOTE_S * sr), env = acTaper(n, pyRound(0.002 * sr)), out = new Float64Array(n * AC_ARP_HZ.length);
  AC_ARP_HZ.forEach((f, k) => {
    for (let i = 0; i < n; i++) out[k * n + i] = AC_ARP_AMP * (Math.sin(2 * Math.PI * f * (i / sr)) >= 0 ? 1 : -1) * env[i];
  });
  return out;
}

/** Acoustic burst (Float32Array) for an RS-protected frame. */
function acModulate(frame, speed, sr) {
  const p = AC_PARAMS[speed];
  if (!(frame.length >= 8 && frame.length <= AC_MAX_FRAME)) throw new Error('frame length ' + frame.length + ' outside 8..' + AC_MAX_FRAME);
  const [period, tTrain] = acTimeline(p), s = acNSymbols(frame.length), m = 4 * s;
  const nibbles = new Int32Array(m);
  for (let i = 0; i < frame.length; i++) { nibbles[2 * i] = frame[i] >> 4; nibbles[2 * i + 1] = frame[i] & 15; }
  const slot = acSlotIndex(m), hdr = acHeaderNibbles(frame.length), nSym = AC_NTRAIN + AC_NHEADER + s;
  const tsN = pyRound(p.ts * sr), env = acTaper(tsN, pyRound(p.ramp * sr));
  const freqs = Array.from({ length: AC_TONES }, (_, k) => p.f0 + p.df * k);
  const table = freqs.map(f => { const a = new Float64Array(tsN); for (let i = 0; i < tsN; i++) a[i] = Math.sin(2 * Math.PI * f * (i / sr)) * env[i]; return a; });
  const trainSym = new Float64Array(tsN);
  for (let k = 0; k < AC_TONES; k++) {
    const sch = Math.PI * k * k / AC_TONES;
    for (let i = 0; i < tsN; i++) trainSym[i] += AC_TRAIN_AMP * Math.sin(2 * Math.PI * freqs[k] * (i / sr) + sch) * env[i];
  }
  const chirp = acChirpWave(p.chirp, sr), pre = p.ultra ? new Float64Array(0) : acArpeggio(sr);
  const startChirp = pre.length + pyRound(AC_PRE_S * sr), sym0 = startChirp + pyRound(tTrain * sr);
  const endChirp = startChirp + pyRound((tTrain + nSym * period + AC_GAP_S) * sr);
  const out = new Float64Array(endChirp + chirp.length + pyRound(AC_TAIL_S * sr));
  out.set(pre); out.set(chirp, startChirp); out.set(chirp, endChirp);
  for (let i = 0; i < nSym; i++) {
    const st = sym0 + pyRound(i * period * sr);
    if (i < AC_NTRAIN) { for (let j = 0; j < tsN; j++) out[st + j] += AC_TONE_AMP * trainSym[j]; continue; }
    for (let g = 0; g < AC_GROUPS; g++) {
      let nib;
      if (i < AC_NTRAIN + AC_NHEADER) nib = hdr[g]; else nib = nibbles[slot[(i - AC_NTRAIN - AC_NHEADER) * 4 + g]];
      const tone = table[AC_GRAY[nib] + AC_GSIZE * g];
      for (let j = 0; j < tsN; j++) out[st + j] += AC_TONE_AMP * tone[j];
    }
  }
  let peak = 0; for (let i = 0; i < out.length; i++) { const a = Math.abs(out[i]); if (a > peak) peak = a; }
  const sc = AC_PEAK / peak, res = new Float32Array(out.length);
  for (let i = 0; i < out.length; i++) res[i] = out[i] * sc;
  return res;
}

/* ---- FFT + chirp correlator (overlap-save blocks so work can be sliced) ---- */
class FFT {
  constructor(n) {
    this.n = n; this.rev = new Uint32Array(n); this.cos = new Float64Array(n >> 1); this.sin = new Float64Array(n >> 1);
    let bits = 0; while ((1 << bits) < n) bits++;
    for (let i = 0; i < n; i++) { let r = 0; for (let b = 0; b < bits; b++) if (i & (1 << b)) r |= 1 << (bits - 1 - b); this.rev[i] = r; }
    for (let i = 0; i < n >> 1; i++) { this.cos[i] = Math.cos(2 * Math.PI * i / n); this.sin[i] = -Math.sin(2 * Math.PI * i / n); }
  }
  run(re, im) { // forward, in place
    const n = this.n, rev = this.rev, cs = this.cos, sn = this.sin;
    for (let i = 0; i < n; i++) { const j = rev[i]; if (i < j) { let t = re[i]; re[i] = re[j]; re[j] = t; t = im[i]; im[i] = im[j]; im[j] = t; } }
    for (let size = 2; size <= n; size <<= 1) {
      const half = size >> 1, step = n / size;
      for (let i = 0; i < n; i += size) {
        for (let j = 0, k = 0; j < half; j++, k += step) {
          const a = i + j, b = a + half, wr = cs[k], wi = sn[k];
          const tr = re[b] * wr - im[b] * wi, ti = re[b] * wi + im[b] * wr;
          re[b] = re[a] - tr; im[b] = im[a] - ti; re[a] += tr; im[a] += ti;
        }
      }
    }
  }
}
const acCorrelators = new Map();
class ChirpCorrelator {
  static get(sr) { let c = acCorrelators.get(sr); if (!c) { c = new ChirpCorrelator(sr); acCorrelators.set(sr, c); } return c; }
  constructor(sr) {
    const t = acTemplates(sr); this.n1 = t.up.n;
    let nfft = 1024; while (nfft < 2 * this.n1) nfft <<= 1;
    this.nfft = nfft; this.hop = nfft - this.n1 + 1; this.fft = new FFT(nfft);
    this.xr = new Float64Array(nfft); this.xi = new Float64Array(nfft);
    this.yr = new Float64Array(nfft); this.yi = new Float64Array(nfft);
    this.spec = [t.up, t.down, t.uup, t.udown].map(tp => {
      const re = new Float64Array(nfft), im = new Float64Array(nfft);
      re.set(tp.re); im.set(tp.im); this.fft.run(re, im);
      for (let i = 0; i < nfft; i++) im[i] = -im[i]; // conj
      return { re, im };
    });
    this.scale = 1 / (nfft * Math.sqrt(this.n1));
  }
  /** FFT of x[start .. start+m+n1-1) (zero beyond `avail`), ready for inverse(). */
  forward(x, start, avail, m) {
    const xr = this.xr, xi = this.xi, cnt = Math.max(0, Math.min(m + this.n1 - 1, avail - start));
    for (let i = 0; i < cnt; i++) xr[i] = x[start + i];
    xr.fill(0, cnt); xi.fill(0); this.fft.run(xr, xi);
  }
  /** |corr| / sqrt(n1) of template `which` (0 up, 1 down, 2 uup, 3 udown) for starts start..start+m-1 into out[off..]. */
  inverse(which, out, off, m) {
    const { xr, xi, yr, yi, nfft, scale } = this, T = this.spec[which];
    for (let i = 0; i < nfft; i++) { // Y = X * conj(T), swapped re/im so a forward FFT inverts
      const r = xr[i] * T.re[i] - xi[i] * T.im[i], q = xr[i] * T.im[i] + xi[i] * T.re[i];
      yr[i] = q; yi[i] = r;
    }
    this.fft.run(yr, yi);
    for (let j = 0; j < m; j++) out[off + j] = Math.sqrt(yr[j] * yr[j] + yi[j] * yi[j]) * scale;
  }
}

/** Chirp match statistics from correlation arrays cc[template]; {raw, score} (length m) or null. */
function acScores(cc, cs, cn, kind, n1) {
  const parts = AC_PARTS[kind], total = n1 * parts.length, m = cn - (total - n1);
  if (m <= 0) return null;
  const a = cc[AC_PART_IDX[parts[0]]], b = parts.length === 2 ? cc[AC_PART_IDX[parts[1]]] : null;
  const raw = new Float64Array(m), score = new Float64Array(m), r2 = Math.SQRT2;
  for (let i = 0; i < m; i++) {
    const r = b ? (a[i] + b[i + n1]) / r2 : a[i];
    raw[i] = r; score[i] = r * r2 / Math.sqrt(cs[i + total] - cs[i] + 1e-12);
  }
  return { raw, score };
}
function acCorrAll(cor, x, len, which) { // correlations of the `which` templates at every start of x[0..len)
  const cn = len - cor.n1 + 1, cc = [0, 1, 2, 3].map(() => new Float32Array(Math.max(cn, 0)));
  for (let s = 0; s < cn; s += cor.hop) {
    const m = Math.min(cor.hop, cn - s);
    cor.forward(x, s, len, m); for (const w of which) cor.inverse(w, cc[w], s, m);
  }
  return { cc, cn };
}

const AC_WAIT = 0, AC_MORE = 1;
const acNow = () => (typeof performance !== 'undefined' ? performance : Date).now();

/** Streaming acoustic receiver: feed(chunk) does a bounded amount of work; frames() yields RS-protected frames. */
class AcousticRx {
  constructor(sr) { this.sr = sr; this.cor = ChirpCorrelator.get(sr); this.cap = 0; this.out = []; this._init(); }
  _init() {
    this.buf = new Float32Array(1 << 16); this.cs = new Float64Array((1 << 16) + 1);
    this.cc = [0, 1, 2, 3].map(() => new Float32Array(1 << 16));
    this.n = 0; this.base = 0; this.cn = 0; this.lastSearch = 0; this.force = false; this.final = false;
    this.confirmed = false; this.kind = 'up'; this.s0 = 0; this.nbytes = 0;
    this.gen = this._run();
  }
  get active() { return this.confirmed; }
  _grow(need) {
    if (need <= this.buf.length) return;
    let cap = this.buf.length; while (cap < need) cap *= 2;
    const cp = (A, T, len) => { const a = new T(len); a.set(A.subarray(0, Math.min(A.length, len))); return a; };
    this.buf = cp(this.buf, Float32Array, cap); this.cs = cp(this.cs, Float64Array, cap + 1);
    this.cc = this.cc.map(a => cp(a, Float32Array, cap));
  }
  _drop(cut) { // discard the first `cut` buffered samples
    cut = Math.min(cut, this.n); if (cut <= 0) return;
    const { buf, cs, n } = this, c0 = cs[cut];
    buf.copyWithin(0, cut, n);
    for (let i = 0; i <= n - cut; i++) cs[i] = cs[i + cut] - c0;
    const valid = Math.min(this.cn, n);
    for (const a of this.cc) a.copyWithin(0, cut, Math.max(cut, valid));
    this.cn = Math.max(0, this.cn - cut); this.lastSearch = Math.max(0, this.lastSearch - cut);
    this.base += cut; this.n -= cut;
  }
  /** Append samples and run up to `budgetMs` of receiver work (default: unlimited). Returns new frames. */
  feed(chunk, budgetMs) {
    this._grow(this.n + chunk.length);
    const buf = this.buf, cs = this.cs; let n = this.n, e = cs[n];
    for (let i = 0; i < chunk.length; i++) { const v = chunk[i]; buf[n++] = v; e += v * v; cs[n] = e; }
    this.n = n;
    return this.pump(budgetMs);
  }
  pump(budgetMs) {
    const t0 = budgetMs === undefined ? 0 : acNow();
    for (;;) {
      const r = this.gen.next().value;
      if (r === AC_WAIT) break;
      if (budgetMs !== undefined && acNow() - t0 >= budgetMs) break;
    }
    const o = this.out; this.out = []; return o;
  }
  /** Finish whatever is buffered (end of input) and reset. */
  flush() {
    this.final = true; const o = this.pump(); this._init(); return o;
  }
  _locate() {
    const n1 = this.cor.n1, cn = this.cn;
    let bestRaw = 0, best = null;
    for (const kind of AC_CHIRP_ORDER) {
      const got = acScores(this.cc, this.cs, cn, kind, n1);
      if (!got) continue;
      let bi = 0, bv = -1;
      for (let i = 0; i < got.raw.length; i++) {
        const v = got.score[i] >= AC_DETECT ? got.raw[i] : 0;
        if (v > bv) { bv = v; bi = i; }
      }
      if (bv > bestRaw) { bestRaw = bv; best = { s: bi, kind }; }
    }
    return best;
  }
  _tables(p, ratio) { // |correlation| basis for the 64 tones over one receive window: cos/sin rows
    const sr = this.sr, wn = Math.max(8, pyRound(p.win * sr * ratio));
    return { wn, c: new Float64Array(AC_TONES * wn), s: new Float64Array(AC_TONES * wn), done: 0, p, ratio };
  }
  _fillTables(t, upto) {
    const sr = this.sr, { wn, p, ratio } = t;
    for (; t.done < upto; t.done++) {
      const k = t.done, f = (p.f0 + p.df * k) / ratio, o = k * wn;
      for (let i = 0; i < wn; i++) { const th = 2 * Math.PI * i * f / sr; t.c[o + i] = Math.cos(th); t.s[o + i] = Math.sin(th); }
    }
  }
  _symbolMags(t, p, ratio, row, out, outRow) {
    const sr = this.sr, [period, tTrain] = acTimeline(p), { wn } = t, buf = this.buf, n = this.n;
    const a = pyRound(this.s0 + ratio * sr * (tTrain + row * period + p.delay)) - this.base;
    const lo = Math.max(0, -a), hi = Math.min(wn, n - a);
    for (let k = 0; k < AC_TONES; k++) {
      const o = k * wn; let re = 0, im = 0;
      for (let i = lo; i < hi; i++) { const v = buf[a + i]; re += v * t.c[o + i]; im += v * t.s[o + i]; }
      out[outRow * AC_TONES + k] = Math.sqrt(re * re + im * im);
    }
  }
  _headerScore(p, ratio) { // summed power of the strongest tone per group in the header symbols
    const t = this._tables(p, ratio); this._fillTables(t, AC_TONES);
    const mags = new Float64Array(AC_NHEADER * AC_TONES); let sc = 0;
    for (let r = 0; r < AC_NHEADER; r++) this._symbolMags(t, p, ratio, AC_NTRAIN + r, mags, r);
    for (let r = 0; r < AC_NHEADER; r++) for (let g = 0; g < AC_GROUPS; g++) {
      let m = 0; for (let k = 0; k < AC_GSIZE; k++) { const v = mags[r * AC_TONES + g * AC_GSIZE + k]; if (v > m) m = v; }
      sc += m * m;
    }
    return sc;
  }
  _readHeader(p, ratio) {
    const t = this._tables(p, ratio); this._fillTables(t, AC_TONES);
    const mags = new Float64Array((AC_NTRAIN + AC_NHEADER) * AC_TONES);
    for (let r = 0; r < AC_NTRAIN + AC_NHEADER; r++) this._symbolMags(t, p, ratio, r, mags, r);
    const eq = acEqualise(mags), tone = new Float64Array(AC_TONES);
    for (let r = AC_NTRAIN; r < AC_NTRAIN + AC_NHEADER; r++) for (let k = 0; k < AC_TONES; k++) tone[k] += eq[r * AC_TONES + k];
    const nib = [];
    for (let g = 0; g < AC_GROUPS; g++) {
      let bi = 0; for (let k = 1; k < AC_GSIZE; k++) if (tone[g * AC_GSIZE + k] > tone[g * AC_GSIZE + bi]) bi = k;
      nib.push(AC_GRAY_INV[bi]);
    }
    return acParseHeader(nib);
  }
  _clockRatio(p, endNom) { // rx samples per tx sample from the end chirp (1 if not found)
    const sr = this.sr, n1 = this.cor.n1, n = n1 * AC_PARTS[p.chirp].length;
    const slack = Math.floor(AC_MAX_DRIFT * endNom) + pyRound(0.02 * sr);
    const lo = Math.floor(this.s0 + endNom - slack) - this.base, hi = Math.min(Math.floor(this.s0 + endNom + slack) + n - this.base, this.n);
    const loC = Math.max(lo, 0), len = hi - loC;
    if (len < n + 8) return 1;
    const seg = this.buf.subarray(loC, hi), cs = new Float64Array(len + 1);
    for (let i = 0; i < len; i++) cs[i + 1] = cs[i] + seg[i] * seg[i];
    const { cc, cn } = acCorrAll(this.cor, seg, len, AC_PARTS[p.chirp].map(k => AC_PART_IDX[k])), got = acScores(cc, cs, cn, p.chirp, n1);
    if (!got) return 1;
    let bi = 0; for (let i = 1; i < got.score.length; i++) if (got.score[i] > got.score[bi]) bi = i;
    if (got.score[bi] < AC_END_THRESHOLD) return 1;
    const r = (loC + bi + this.base - this.s0) / endNom;
    return Math.abs(r - 1) <= AC_MAX_DRIFT ? r : 1;
  }
  *_run() {
    const sr = this.sr, cor = this.cor, n1 = cor.n1;
    const need = pyRound(2 * AC_CHIRP_S * sr) + pyRound(0.03 * sr), keep = need + pyRound(0.05 * sr);
    const minNew = pyRound(0.1 * sr);
    for (;;) {
      // ---- idle: correlate incoming audio, search for a sync chirp ----
      for (;;) {
        const avail = this.n - n1 + 1 - this.cn;
        if (avail >= cor.hop || (this.final && avail > 0)) {
          const m = Math.min(cor.hop, avail), s = this.cn;
          cor.forward(this.buf, s, this.n, m); yield AC_MORE;
          for (let w = 0; w < 4; w++) { cor.inverse(w, this.cc[w], s, m); if (w < 3) yield AC_MORE; }
          this.cn += m; yield AC_MORE;
          continue;
        }
        if (this.force || this.cn - this.lastSearch >= minNew || (this.final && this.cn > this.lastSearch)) {
          this.force = false;
          const xsize = this.cn > 0 ? this.cn + n1 - 1 : 0;
          let hit = false;
          if (xsize > need) {
            const f = this._locate();
            if (f && f.s + need <= xsize) {
              this.kind = f.kind; this.s0 = this.base + f.s; this.nbytes = 0; hit = true;
              this._drop(f.s - pyRound(0.05 * sr));
            }
          }
          if (!hit && xsize > keep) this._drop(xsize - keep);
          this.lastSearch = this.cn;
          if (hit) break;
          continue;
        }
        yield AC_WAIT;
      }
      // ---- active: header, wait for end chirp, demodulate ----
      const p = AC_PARAMS[AC_SPEED_BY_CHIRP[this.kind]], [per, tTr] = acTimeline(p);
      const periodS = per * sr, tTrainS = tTr * sr;
      while (this.base + this.n < this.s0 + tTrainS + (AC_NTRAIN + AC_NHEADER) * periodS && !this.final) yield AC_WAIT;
      let hr = 1; // ultra modes: the tone comb is too tight to read the header at the wrong clock ratio
      if (p.ultra) {
        let best = -1; const steps = Math.round(AC_RATIO_RANGE / AC_RATIO_STEP);
        for (let i = -steps; i <= steps; i++) {
          const r = 1 + AC_RATIO_STEP * i, sc = this._headerScore(p, r);
          if (sc > best) { best = sc; hr = r; }
          yield AC_MORE;
        }
      }
      const nbytes = this._readHeader(p, hr);
      if (!nbytes) { // false trigger: skip this chirp and keep searching
        this._drop(this.s0 + pyRound(0.5 * AC_CHIRP_S * sr) - this.base);
        this.force = true; yield AC_MORE; continue;
      }
      this.nbytes = nbytes; this.confirmed = true;
      const nSym = AC_NTRAIN + AC_NHEADER + acNSymbols(nbytes);
      const endNom = tTrainS + nSym * periodS + AC_GAP_S * sr;
      const chirpN = n1 * AC_PARTS[p.chirp].length;
      const waitUntil = this.s0 + Math.floor(endNom * (1 + AC_MAX_DRIFT) + chirpN + 0.05 * sr);
      while (this.base + this.n < waitUntil && !this.final) yield AC_WAIT;
      const ratio = this._clockRatio(p, endNom); yield AC_MORE;
      const t = this._tables(p, ratio), mags = new Float64Array(nSym * AC_TONES);
      for (let k = 0; k < AC_TONES; k += 8) { this._fillTables(t, Math.min(AC_TONES, k + 8)); yield AC_MORE; }
      for (let r = 0; r < nSym; r++) { this._symbolMags(t, p, ratio, r, mags, r); if ((r & 7) === 7) yield AC_MORE; }
      const done = Math.floor(this.s0 + ratio * endNom + chirpN);
      this.confirmed = false; this.nbytes = 0; this.cn = 0; this.lastSearch = 0;
      this._drop(done - this.base);
      const { hard, bconf } = acNibbles(mags, nbytes);
      yield AC_MORE;
      const msgs = [];
      let ok = true;
      for (let c0 = 0; c0 < hard.length && ok; c0 += 255) {
        const m = rsDecodeErased(hard.subarray(c0, c0 + 255), bconf.subarray(c0, c0 + 255));
        if (!m) ok = false; else msgs.push(m);
        yield AC_MORE;
      }
      this.out.push(ok ? rsProtect(concatBytes(msgs)) : hard);
    }
  }
}

function acEqualise(mags) { // divide rows by the per-tone gain from the two training symbols
  const rows = mags.length / AC_TONES, gain = new Float64Array(AC_TONES), eq = new Float64Array(mags.length);
  for (let k = 0; k < AC_TONES; k++) gain[k] = (mags[k] + mags[AC_TONES + k]) / 2;
  const sorted = Array.from(gain).sort((a, b) => a - b), med = (sorted[31] + sorted[32]) / 2;
  const floor = 0.25 * med + 1e-12;
  for (let r = 0; r < rows; r++) for (let k = 0; k < AC_TONES; k++) eq[r * AC_TONES + k] = mags[r * AC_TONES + k] / Math.max(gain[k], floor);
  return eq;
}
function acNibbles(mags, nbytes) { // tone magnitudes -> hard bytes + per-byte confidence
  const s = acNSymbols(nbytes), m = 4 * s, eq = acEqualise(mags), off = (AC_NTRAIN + AC_NHEADER) * AC_TONES;
  const nib = new Int32Array(m), conf = new Float64Array(m);
  for (let sy = 0; sy < s; sy++) for (let g = 0; g < AC_GROUPS; g++) {
    const o = off + sy * AC_TONES + g * AC_GSIZE;
    let bi = 0; for (let k = 1; k < AC_GSIZE; k++) if (eq[o + k] > eq[o + bi]) bi = k;
    let second = 0; for (let k = 0; k < AC_GSIZE; k++) if (k !== bi && eq[o + k] > second) second = eq[o + k];
    nib[sy * 4 + g] = AC_GRAY_INV[bi]; conf[sy * 4 + g] = eq[o + bi] / (second + 1e-12);
  }
  const src = acSlotIndex(m), fn = new Int32Array(m), fc = new Float64Array(m).fill(1e9);
  for (let p = 0; p < m; p++) { fn[src[p]] = nib[p]; fc[src[p]] = conf[p]; }
  const hard = new Uint8Array(nbytes), bconf = new Float64Array(nbytes);
  for (let i = 0; i < nbytes; i++) { hard[i] = (fn[2 * i] << 4) | fn[2 * i + 1]; bconf[i] = Math.min(fc[2 * i], fc[2 * i + 1]); }
  return { hard, bconf };
}
const AC_ERASE_TRIES = [0, 6, 12, 18, 24, 30];
function rsDecodeErased(chunk, conf) { // erasure-aware decode of one chunk (mirrors acoustic._rs_correct)
  if (chunk.length <= NSYM) return null;
  const ranked = Array.from(conf, (c, i) => i).sort((a, b) => conf[a] - conf[b] || a - b), tried = new Set();
  for (const e of AC_ERASE_TRIES) {
    const pos = ranked.slice(0, e).filter(i => conf[i] < 4).sort((a, b) => a - b), key = pos.join(',');
    if (tried.has(key)) continue;
    tried.add(key);
    const m = rsDecodeChunk(chunk, pos);
    if (m) return m;
  }
  return null;
}

/** Decode the first valid acoustic frame in a recording, or null. */
function acousticDecode(x, sr, log) {
  const rx = new AcousticRx(sr), step = 4096;
  const tryFrames = frames => {
    for (const f of frames) {
      const fr = parseFrame(f);
      if (fr) return { kind: 'acoustic', mode: fr.mode, modeName: MODE_NAMES[fr.mode], ptype: fr.ptype, version: fr.version, payload: fr.payload };
    }
    return null;
  };
  for (let i = 0; i < x.length; i += step) {
    const r = tryFrames(rx.feed(x.subarray(i, Math.min(x.length, i + step))));
    if (r) return r;
  }
  const r = tryFrames(rx.flush());
  log('acoustic: ' + (r ? 'frame decoded' : 'no valid burst'));
  return r;
}

/* ---------- Offline decode of a whole recording ---------- */
// Runs the legacy demodulators over x in priority order. onRaw(bytes, kind, hi) gets each
// RS-protected candidate burst and returns true to stop the scan.
function legacyScan(x, sr, log, onRaw) {
  log = log || function () {};
  const det = detectMode(x, sr);
  log('detect: ' + (det || 'unknown, trying all'));
  const cache = {};
  const bpAgc = hi => cache[hi] || (cache[hi] = agc(bandpass(x, LOW_HZ, hi, sr), sr));
  let spectrumPlans;
  const matched = det && SPEED[det] ? BAND_HZ[SPEED[det] - 1] : null;
  if (matched) spectrumPlans = [matched, WIDE_HZ, ...BAND_HZ.filter(b => b !== matched)];
  else spectrumPlans = [WIDE_HZ, 8000, 12000, 4000];
  const plans = spectrumPlans.map(hi => ['spectrum', hi]);
  const rest = [['afsk'], ['ultrasonic']];
  if (det === 'afsk') rest.reverse();
  if (det === 'afsk' || det === 'ultrasonic') {
    const first = rest.find(r => r[0] === det);
    plans.unshift(first);
    plans.push(...rest.filter(r => r !== first));
  } else plans.push(...rest);
  for (const [kind, hi] of plans) {
    let frames;
    if (kind === 'spectrum') frames = spectrumDemod(bpAgc(hi), sr);
    else if (kind === 'afsk') frames = fskDemod(afskMetrics(x, sr, AFSK), sr, AFSK, 0);
    else frames = fskDemod(ultraMetrics(x, sr, ULTRA), sr, ULTRA, 0.2);
    log(kind + (hi ? '/' + hi : '') + ': ' + frames.length + ' candidate burst(s)');
    for (const f of frames) if (onRaw(f, kind, hi)) return;
  }
}

function decodeBuffer(x, sr, log, opts) {
  log = log || function () {};
  if (!(x instanceof Float32Array)) x = Float32Array.from(x);
  if (x.length < sr * 0.3) return null;
  // Acoustic first: its chirp search rejects other audio cheaply, while the legacy demods are slow on long input.
  if (!(opts && opts.acoustic === false)) { const a = acousticDecode(x, sr, log); if (a) return a; }
  let out = null;
  legacyScan(x, sr, log, (f, kind) => {
    const fr = parseFrame(f);
    if (!fr) { log('  burst of ' + f.length + ' bytes failed RS/magic/CRC'); return false; }
    out = { kind, mode: fr.mode, modeName: MODE_NAMES[fr.mode], ptype: fr.ptype, version: fr.version, payload: fr.payload };
    return true;
  });
  return out;
}

/* ---------- Encode ---------- */
function resolveMode(name) {
  if (typeof name === 'number') return name;
  name = String(name || 'turbo').toLowerCase().replace(/^spectrum[-_ ]?/, '');
  if (name === 'spectrum' || name === '') name = 'turbo';
  if (name === 'acoustic') name = 'acoustic_balanced';
  if (!(name in MODES)) throw new Error('unknown mode: ' + name);
  return MODES[name];
}
function encodeMessage(type, text, modeName, sr) {
  sr = sr || 44100;
  const mode = resolveMode(modeName), t = typeId(type);
  const frame = buildFrame(encodePayload(t, text), mode, t);
  if (isAcousticMode(mode)) return acModulate(frame, AC_SPEED_BY_MODE[mode], sr); // single burst
  let burst;
  if (mode <= 2) burst = spectrumModulate(frame, MODE_NAMES[mode], sr);
  else burst = fskModulate(frame, sr, mode === 3 ? AFSK : ULTRA);
  const gap = pyRound(0.2 * sr), out = new Float32Array(burst.length * 2 + gap);
  out.set(burst); out.set(burst, burst.length + gap);
  return out;
}

function toWav(x, sr) {
  const n = x.length, out = new Uint8Array(44 + n * 2), v = new DataView(out.buffer);
  const str = (o, s) => { for (let i = 0; i < s.length; i++) out[o + i] = s.charCodeAt(i); };
  str(0, 'RIFF'); v.setUint32(4, 36 + n * 2, true); str(8, 'WAVEfmt ');
  v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true);
  v.setUint32(24, sr, true); v.setUint32(28, sr * 2, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true);
  str(36, 'data'); v.setUint32(40, n * 2, true);
  for (let i = 0; i < n; i++) { const s = Math.max(-1, Math.min(1, x[i])); v.setInt16(44 + i * 2, Math.round(s < 0 ? s * 32768 : s * 32767), true); }
  return out;
}

/* ---------- Multi-pass blocks (protocol v3, docs/FILL_IN_SPEC.md) ---------- */
const BLOCK_DATA = 32, BLOCK_MAX_CNT = 32, BLOCK_VER = 3, BLOCK_HDR = 13, BLOCK_MAX_REPEATS = 8;
const blockLen = (idx, cnt, totlen) => idx === cnt - 1 ? totlen - BLOCK_DATA * (cnt - 1) : BLOCK_DATA;

function modulateFrame(frame, mode, sr) {
  if (isAcousticMode(mode)) return acModulate(frame, AC_SPEED_BY_MODE[mode], sr);
  let burst;
  if (mode <= 2) burst = spectrumModulate(frame, MODE_NAMES[mode], sr);
  else burst = fskModulate(frame, sr, mode === 3 ? AFSK : ULTRA);
  const gap = pyRound(0.2 * sr), out = new Float32Array(burst.length + gap);
  out.set(burst);
  return out;
}

// airtime(mode, nbytes): seconds of modulateFrame output for one frame of nbytes, memoised per (mode, nbytes, sr).
// Acoustic lengths depend only on nbytes. Cable (spectrum/FSK) lengths also depend on content, so the probe is a
// fixed pseudo-random frame of that size, which gives a typical value (an all-zero frame is about 10% short).
const AIRTIME_MEMO = new Map();
function frameAirtime(mode, nbytes, sr) {
  const key = mode + ':' + nbytes + ':' + sr;
  let s = AIRTIME_MEMO.get(key);
  if (s === undefined) {
    const probe = new Uint8Array(nbytes);
    let x = 0x2545F491;
    for (let i = 0; i < nbytes; i++) { x = (Math.imul(x, 1664525) + 1013904223) >>> 0; probe[i] = x >>> 24; }
    s = modulateFrame(probe, mode, sr).length / sr;
    AIRTIME_MEMO.set(key, s);
  }
  return s;
}

/** Seconds for one pass (every block once, inter-block gaps included) of a message with totlen payload bytes. */
function passAirtime(totlen, modeName, sr) {
  sr = sr || 44100;
  const mode = resolveMode(modeName), cnt = Math.ceil(totlen / BLOCK_DATA);
  let s = 0;
  for (let idx = 0; idx < cnt; idx++) s += frameAirtime(mode, rsProtect(new Uint8Array(BLOCK_HDR + blockLen(idx, cnt, totlen) + 2)).length, sr);
  return s;
}

/** Automatic REPEATS: clamp(floor(60 s / pass_airtime), 3, 8). */
function autoRepeats(totlen, modeName, sr) {
  return Math.min(BLOCK_MAX_REPEATS, Math.max(3, Math.floor(60 / passAirtime(totlen, modeName, sr))));
}

/** RS-protected v3 frame bytes, one per 32-byte block (the modem input). repeats = REPEATS header field (1..8). */
function blockFrames(payloadBytes, ptype, modeName, msgid, repeats) {
  const t = typeId(ptype), mode = resolveMode(modeName);
  if (!(t in TYPE_NAMES)) throw new Error('unknown payload type');
  if (mode > 9) throw new Error('unknown mode');
  const p = payloadBytes;
  if (p.length < 1 || p.length > maxPayload(t)) throw new Error('payload length out of range: ' + p.length);
  if (msgid === undefined) msgid = Math.floor(Math.random() * 256);
  if (!Number.isInteger(msgid) || msgid < 0 || msgid > 255) throw new Error('msgid must be 0..255');
  if (repeats === undefined) repeats = 5;
  if (!Number.isInteger(repeats) || repeats < 1 || repeats > BLOCK_MAX_REPEATS) throw new Error('repeats must be 1..8');
  const cnt = Math.ceil(p.length / BLOCK_DATA), msgcrc = crc16(p), out = [];
  for (let idx = 0; idx < cnt; idx++) {
    const data = p.subarray(idx * BLOCK_DATA, Math.min(p.length, (idx + 1) * BLOCK_DATA));
    const hdr = Uint8Array.of(0x42, 0x53, (BLOCK_VER << 4) | mode, t, msgid, idx, cnt, repeats,
      p.length >> 8, p.length & 255, msgcrc >> 8, msgcrc & 255, data.length);
    const body = concatBytes([hdr.subarray(2), data]);
    const crc = crc16(body);
    out.push(rsProtect(concatBytes([hdr, data, Uint8Array.of(crc >> 8, crc & 255)])));
  }
  return out;
}

/** One burst per block (Float32Array each); msgid random 0-255 when omitted.
 *  repeats (REPEATS, the passes the caller will play) defaults to autoRepeats(). */
function buildBlocks(payloadBytes, ptype, modeName, msgid, sr, repeats) {
  sr = sr || 44100;
  const mode = resolveMode(modeName);
  if (repeats === undefined) repeats = autoRepeats(payloadBytes.length, mode, sr);
  return blockFrames(payloadBytes, ptype, mode, msgid, repeats).map(f => modulateFrame(f, mode, sr));
}

/** Concatenates blocks into `repeats` passes with 0.5 s of silence between passes. */
function buildPasses(blocks, repeats, sr) {
  sr = sr || 44100;
  const pass = blocks.reduce((a, b) => a + b.length, 0), gap = pyRound(0.5 * sr);
  const out = new Float32Array(pass * repeats + gap * Math.max(0, repeats - 1));
  let o = 0;
  for (let r = 0; r < repeats; r++) {
    if (r > 0) o += gap;
    for (const b of blocks) { out.set(b, o); o += b.length; }
  }
  return out;
}

/** RS-protected bytes of one v3 block -> Block record, or null (magic, version, CRC, layout). */
function parseBlock(data) {
  const core = rsRecover(data);
  if (!core || core.length < BLOCK_HDR + 2) return null;
  if (core[0] !== 0x42 || core[1] !== 0x53 || core[2] >> 4 !== BLOCK_VER) return null;
  const mode = core[2] & 15, ptype = core[3];
  if (mode > 9 || !(ptype in TYPE_NAMES)) return null;
  const msgid = core[4], idx = core[5], cnt = core[6], repeats = core[7];
  const totlen = (core[8] << 8) | core[9], msgcrc = (core[10] << 8) | core[11], len = core[12];
  if (cnt < 1 || cnt > BLOCK_MAX_CNT || idx >= cnt) return null;
  if (repeats < 1 || repeats > BLOCK_MAX_REPEATS) return null;
  if (totlen < 1 || totlen > maxPayload(ptype) || Math.ceil(totlen / BLOCK_DATA) !== cnt) return null;
  if (len !== blockLen(idx, cnt, totlen) || core.length !== BLOCK_HDR + len + 2) return null;
  const crc = (core[core.length - 2] << 8) | core[core.length - 1];
  if (crc16(core.subarray(2, core.length - 2)) !== crc) return null;
  return { mode, ptype, msgid, idx, cnt, repeats, totlen, msgcrc, data: core.slice(BLOCK_HDR, BLOCK_HDR + len) };
}

// Displays bytes as UTF-8 without replacement: each byte of an invalid run becomes '_'.
function utf8Display(b) {
  let out = '';
  for (let i = 0; i < b.length;) {
    const c = b[i];
    const n = c < 0x80 ? 1 : (c >= 0xC2 && c < 0xE0) ? 2 : (c >= 0xE0 && c < 0xF0) ? 3 : (c >= 0xF0 && c <= 0xF4) ? 4 : 0;
    let ok = n > 0 && i + n <= b.length;
    let cp = n === 1 ? c : n === 2 ? c & 0x1F : n === 3 ? c & 0x0F : c & 0x07;
    for (let k = 1; ok && k < n; k++) {
      const cc = b[i + k];
      if ((cc & 0xC0) !== 0x80) ok = false; else cp = (cp << 6) | (cc & 0x3F);
    }
    if (ok && ((n === 3 && (cp < 0x800 || (cp >= 0xD800 && cp <= 0xDFFF))) || (n === 4 && (cp < 0x10000 || cp > 0x10FFFF)))) ok = false;
    if (ok) { out += String.fromCodePoint(cp); i += n; } else { out += '_'; i++; }
  }
  return out;
}

/** Reassembles v3 blocks keyed by (MSGID, TYPE, MSGCRC). feed() and flush() return events:
 *  {kind:'message', type, ptype, msgid, pass, payload} once per complete CRC-verified message, and
 *  {kind:'progress', type, ptype, msgid, pass, have, total, text, final} after each new block and on timeout.
 *  A key with no new block for `budget` seconds is abandoned (final progress, then dropped). */
class Assembler {
  // opts.budget: manual BUDGET in s (a floor). opts.sr: sample rate for the pass airtime in the budget.
  constructor(opts) {
    opts = opts || {};
    this.budget = opts.budget || 60;
    this.sr = opts.sr || 44100;
    this.now = opts.now || (() => Date.now() / 1000);
    this.pending = new Map(); // key -> entry
    this.done = new Map();    // key -> {t: last seen, b: budget}, for completed messages (repeat passes are not re-emitted)
  }
  feed(b) {
    const now = this.now(), events = [];
    const key = b.msgid + ':' + b.ptype + ':' + b.msgcrc;
    if (this.done.has(key)) { this.done.get(key).t = now; return events; }
    let e = this.pending.get(key);
    if (!e) {
      // Per-message budget from the header: max(30, 1.3 x REPEATS x pass_airtime + 5), never below the manual setting.
      const air = passAirtime(b.totlen, b.mode, this.sr);
      const budget = Math.max(30, 1.3 * b.repeats * air + 5, this.budget);
      e = { key, ptype: b.ptype, msgid: b.msgid, cnt: b.cnt, totlen: b.totlen, msgcrc: b.msgcrc, mode: b.mode,
        repeats: b.repeats, budget, blocks: new Map(), counts: new Array(b.cnt).fill(0), last: now };
      this.pending.set(key, e);
    }
    if (e.cnt !== b.cnt || e.totlen !== b.totlen) return events;
    e.counts[b.idx]++;
    e.last = now;
    if (e.blocks.has(b.idx)) return events;
    e.blocks.set(b.idx, b.data);
    if (e.blocks.size === e.cnt) {
      const payload = concatBytes(Array.from({ length: e.cnt }, (_, i) => e.blocks.get(i)));
      if (crc16(payload) === e.msgcrc) {
        this.pending.delete(key);
        this.done.set(key, { t: now, b: e.budget });
        events.push({ kind: 'message', key, type: TYPE_NAMES[e.ptype], ptype: e.ptype, msgid: e.msgid, modeName: MODE_NAMES[e.mode],
          pass: Math.max(...e.counts), payload });
        return events;
      }
    }
    events.push(this._progress(e, false));
    return events;
  }
  flush(now) {
    if (now === undefined) now = this.now();
    const events = [];
    for (const [key, e] of this.pending) {
      if (now - e.last >= e.budget) { this.pending.delete(key); events.push(this._progress(e, true)); }
    }
    for (const [key, d] of this.done) if (now - d.t >= d.b) this.done.delete(key);
    return events;
  }
  _progress(e, final) {
    const bytes = new Uint8Array(e.totlen);
    let have = 0;
    for (let i = 0; i < e.cnt; i++) {
      const d = e.blocks.get(i), off = i * BLOCK_DATA;
      if (d) { bytes.set(d, off); have += d.length; } else bytes.fill(0xFF, off, off + blockLen(i, e.cnt, e.totlen));
    }
    return { kind: 'progress', key: e.key, type: TYPE_NAMES[e.ptype], ptype: e.ptype, msgid: e.msgid, modeName: MODE_NAMES[e.mode],
      pass: Math.max(...e.counts), have, total: e.totlen, text: utf8Display(bytes), final };
  }
}

/* ---------- Incremental decoder for live audio ---------- */
class StreamDecoder {
  // opts: {budget (s, default 60), onEvent(ev)} where ev is an Assembler message or progress event.
  constructor(sr, onMessage, onState, opts) {
    this.sr = sr; this.onMessage = onMessage || function () {}; this.onState = onState || function () {};
    this.opts = opts || {}; this.onEvent = this.opts.onEvent || function () {};
    this.asm = new Assembler({ budget: this.opts.budget, sr: this.sr, now: () => this.t });
    this.reset();
  }
  setBudget(s) { this.asm.budget = s; }
  reset() {
    this.pre = []; this.seg = null; this.len = 0; this.floor = null; this.t = 0;
    this.lastActive = 0; this.lastTry = 0; this.recent = new Map();
    this.ac = new AcousticRx(this.sr); this.acBudget = 3; this.acOn = false; this.lastSweep = 0;
  }
  feed(chunk) {
    const sr = this.sr;
    let s = 0; for (let i = 0; i < chunk.length; i++) s += chunk[i] * chunk[i];
    const r = Math.sqrt(s / chunk.length);
    if (this.floor === null) this.floor = r;
    const active = r > Math.max(0.004, this.floor * 4);
    this.t += chunk.length / sr;
    if (this.t - this.lastSweep >= 0.5) { this.lastSweep = this.t; this._emit(this.asm.flush(this.t)); }
    // Acoustic bursts: chirp search + incremental decode, a few ms of work per call.
    for (const f of this.ac.feed(chunk, this.acBudget)) this._acousticFrame(f);
    if (this.ac.active !== this.acOn) {
      this.acOn = this.ac.active;
      if (this.acOn) { this.seg = null; this.len = 0; this.pre = []; }
      this.onState(this.acOn);
    }
    if (this.acOn) return r; // legacy segmenter idles while an acoustic burst is received
    const copy = Float32Array.from(chunk);
    if (!this.seg) {
      if (r < this.floor) this.floor = r; else this.floor += (r - this.floor) * 0.002;
      this.pre.push(copy); if (this.pre.length > Math.ceil(0.3 * sr / chunk.length)) this.pre.shift();
      if (active) {
        this.seg = this.pre.slice(); this.len = this.seg.reduce((a, c) => a + c.length, 0);
        this.pre = []; this.lastActive = this.t; this.lastTry = 0; this.onState(true);
      }
      return r;
    }
    this.seg.push(copy); this.len += copy.length;
    if (active) { this.lastActive = this.t; return r; }
    const quiet = this.t - this.lastActive;
    if (quiet >= 0.25 && this.lastTry < this.lastActive) { this.lastTry = this.t; this._attempt(); }
    if (this.seg && (quiet > 3 || this.len > 60 * sr)) this._drop();
    return r;
  }
  flush() {
    for (const f of this.ac.flush()) this._acousticFrame(f);
    if (this.acOn) { this.acOn = false; this.onState(false); }
    if (this.seg) { this._attempt(); this._drop(); }
    this._emit(this.asm.flush(Infinity));
  }
  _emit(events) { for (const ev of events) this.onEvent(ev); }
  _acousticFrame(raw) {
    const fr = parseFrame(raw);
    if (fr) this._deliver({ kind: 'acoustic', mode: fr.mode, modeName: MODE_NAMES[fr.mode], ptype: fr.ptype, version: fr.version, payload: fr.payload }, 0);
    else { const b = parseBlock(raw); if (b) this._emit(this.asm.feed(b)); }
  }
  _drop() { this.seg = null; this.len = 0; this.pre = []; this.onState(false); }
  _audio() {
    const out = new Float32Array(this.len); let o = 0;
    for (const c of this.seg) { out.set(c, o); o += c.length; }
    return out;
  }
  _attempt() {
    const audio = this._audio(), dur = audio.length / this.sr;
    let res = null, blocks = false;
    legacyScan(audio, this.sr, undefined, (raw, kind) => {
      const fr = parseFrame(raw);
      if (fr) { res = { kind, mode: fr.mode, modeName: MODE_NAMES[fr.mode], ptype: fr.ptype, version: fr.version, payload: fr.payload }; return true; }
      const b = parseBlock(raw);
      if (b) { blocks = true; this._emit(this.asm.feed(b)); }
      return false;
    });
    if (!res && !blocks) return;
    this._drop();
    if (res) this._deliver(res, dur);
  }
  _deliver(res, dur) {
    const key = res.mode + ':' + res.ptype + ':' + Array.from(res.payload).join(',');
    const until = this.recent.get(key);
    if (until !== undefined && this.t < until) { this.recent.set(key, this.t + 2 + dur); return; }
    this.recent.set(key, this.t + 2 + dur);
    for (const [k, v] of this.recent) if (v < this.t) this.recent.delete(k);
    let msg = null;
    try { msg = decodeMessage(res); } catch (e) { return; }
    this.onMessage(msg, res);
  }
}

return { crc16, rsProtect, rsRecover, buildFrame, parseFrame, prefixEncode, prefixDecode, validateUrl,
  encodePayload, decodeMessage, decodeBuffer, encodeMessage, toWav, StreamDecoder,
  buildBlocks, blockFrames, buildPasses, parseBlock, Assembler, blockLen, utf8Display, frameAirtime, passAirtime, autoRepeats,
  acModulate, AcousticRx, rsDecodeChunk, spectrumModulate, spectrumDemod, fskModulate, bandpass, agc, lp2, crossings, detectMode, pyRound,
  MODES, MODE_NAMES, TYPES };
});

// Run: node web/test_core.mjs   (needs python3 with baudspectrum installed for cross-checks)
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { execFileSync, spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const BS = createRequire(import.meta.url)(path.join(here, 'core.js'));
let n = 0; const ok = name => console.log('ok', ++n, name);
const SR = 44100;
const MODES = ['rom', 'turbo', 'hyper', 'afsk', 'ultrasonic'];
const SAMPLES = {
  url: 'https://www.example.com/hi?x=1',
  text: 'Hello, éè world!\nline two\ttab',
  wifi: 'WIFI:T:WPA;S:MyNet;P:s3cr\\;et;;',
  vcard: 'BEGIN:VCARD\nVERSION:3.0\nFN:Ada Lovelace\nTEL:+441234567\nEMAIL:ada@example.com\nEND:VCARD',
};
const check = (r, type, text) => {
  assert.ok(r, 'no decode');
  const m = BS.decodeMessage(r);
  assert.equal(m.type, type); assert.equal(m.text, type === 'url' ? BS.validateUrl(text) : text);
  return m;
};

// ---- codec ----
{
  const p = BS.encodePayload('url', SAMPLES.url);
  assert.equal(BS.prefixDecode(p), SAMPLES.url);
  const f = BS.buildFrame(p, 1, 0), fr = BS.parseFrame(f);
  assert.equal(fr.version, 2); assert.equal(fr.mode, 1); assert.equal(fr.ptype, 0);
  const bad = Uint8Array.from(f); for (const i of [3, 10, 20, 30, 41]) bad[i] ^= 0x55;
  assert.equal(BS.parseFrame(bad).payload.length, p.length);
  const big = BS.buildFrame(new TextEncoder().encode('x'.repeat(1000)), 2, 1); // multi-chunk RS
  assert.equal(BS.parseFrame(big).payload.length, 1000);
  assert.throws(() => BS.encodePayload('wifi', 'WIFI:T:XYZ;S:a;P:b;;'));
  assert.throws(() => BS.encodePayload('vcard', 'BEGIN:VCARD\nVERSION:3.0\nFN:a\nADR:x\nEND:VCARD'));
  assert.throws(() => BS.encodePayload('url', 'javascript:alert(1)'));
  assert.throws(() => BS.encodePayload('text', 'x'.repeat(1025)));
  ok('codec v2 build/parse, RS chunking, validation');
}

// ---- JS encode -> JS decode, all modes x types ----
for (const mode of MODES) for (const type of Object.keys(SAMPLES)) {
  const x = BS.encodeMessage(type, SAMPLES[type], mode, SR);
  const r = BS.decodeBuffer(x, SR);
  check(r, type, SAMPLES[type]);
  assert.equal(r.modeName, mode); assert.equal(r.version, 2);
  ok(`js roundtrip ${mode}/${type}`);
}
for (const sr of [48000, 22050 * 2]) for (const mode of ['turbo', 'afsk', 'ultrasonic']) {
  check(BS.decodeBuffer(BS.encodeMessage('url', SAMPLES.url, mode, sr), sr), 'url', SAMPLES.url);
  ok(`js roundtrip ${mode} @${sr}`);
}

// ---- Python cross-checks ----
const py = (code, args = []) => spawnSync('python3', ['-c', code, ...args], { encoding: 'utf8', maxBuffer: 1 << 28 });
const have = py('from baudspectrum.codec import payload').status === 0;
const readWav = file => {
  const b = fs.readFileSync(file), v = new DataView(b.buffer, b.byteOffset, b.byteLength);
  let o = 12, fmt = 1, bits = 16, sr = SR;
  while (o + 8 <= b.length) {
    const id = b.toString('ascii', o, o + 4), sz = v.getUint32(o + 4, true);
    if (id === 'fmt ') { fmt = v.getUint16(o + 8, true); sr = v.getUint32(o + 12, true); bits = v.getUint16(o + 22, true); }
    if (id === 'data') {
      const cnt = Math.min(sz, b.length - o - 8) / (bits / 8), x = new Float32Array(cnt);
      for (let i = 0; i < cnt; i++) x[i] = fmt === 3 ? v.getFloat32(o + 8 + i * 4, true) : v.getInt16(o + 8 + i * 2, true) / 32768;
      return { x, sr };
    }
    o += 8 + sz + (sz & 1);
  }
  throw new Error('no data chunk');
};
if (!have) console.log('SKIP python cross-checks (baudspectrum not importable)');
else {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'bscore-'));
  const gen = `
import sys, json, numpy as np, soundfile as sf
from baudspectrum import modem
from baudspectrum.codec import framing, fec, payload as pl
from baudspectrum.codec.types import Mode, PayloadType
from baudspectrum.modem import spectrum, sim
d = sys.argv[1]; S = json.loads(sys.argv[2]); out = {}
M = {'rom': Mode.SPECTRUM_ROM, 'turbo': Mode.SPECTRUM_TURBO, 'hyper': Mode.SPECTRUM_HYPER, 'afsk': Mode.AFSK, 'ultrasonic': Mode.ULTRASONIC}
for m, mode in M.items():
    for t, text in S.items():
        pt = PayloadType[t.upper()]
        x = modem.transmit(pl.encode(pl.Payload(pt, text)), mode, pt)
        sf.write(f'{d}/{m}_{t}.wav', x, 44100)
        if t == 'url': np.asarray(x, dtype='<f4').tofile(f'{d}/{m}_{t}.f32')
# v1 frame (turbo) by hand
p = pl.encode(pl.Payload(PayloadType.URL, S['url']))
core = b'BS' + bytes([0x11, len(p)]) + p
core += framing.crc16(core[2:]).to_bytes(2, 'big')
b = spectrum.modulate(fec.protect(core), 'turbo', 44100)
sf.write(f'{d}/v1.wav', np.concatenate([b, np.zeros(8820, np.float32), b]), 44100)
x = modem.transmit(pl.encode(pl.Payload(PayloadType.URL, S['url'])), Mode.SPECTRUM_TURBO)
sf.write(f'{d}/noise14.wav', sim.degrade(x, snr_db=14, seed=3), 44100)
sf.write(f'{d}/wow.wav', sim.degrade(modem.transmit(pl.encode(pl.Payload(PayloadType.URL, S['url'])), Mode.ULTRASONIC), snr_db=30, wow_pct=0.5, seed=1), 44100)
`;
  execFileSync('python3', ['-c', gen, dir, JSON.stringify(SAMPLES)], { stdio: ['ignore', 'inherit', 'inherit'] });
  for (const mode of MODES) for (const type of Object.keys(SAMPLES)) {
    const { x, sr } = readWav(path.join(dir, `${mode}_${type}.wav`));
    const r = BS.decodeBuffer(x, sr);
    check(r, type, SAMPLES[type]); assert.equal(r.modeName, mode);
    ok(`python wav ${mode}/${type} decodes in JS`);
  }
  for (const mode of MODES) { // byte-compatible timing/waveform
    const ref = new Float32Array(new Uint8Array(fs.readFileSync(path.join(dir, `${mode}_url.f32`))).buffer);
    const mine = BS.encodeMessage('url', SAMPLES.url, mode, SR);
    assert.equal(mine.length, ref.length, mode + ' length');
    let md = 0; for (let i = 0; i < ref.length; i++) md = Math.max(md, Math.abs(ref[i] - mine[i]));
    assert.ok(md < 2e-3, `${mode} max diff ${md}`);
    ok(`js encode matches python waveform ${mode} (max diff ${md.toExponential(1)})`);
  }
  { const { x, sr } = readWav(path.join(dir, 'v1.wav')); const r = BS.decodeBuffer(x, sr);
    assert.equal(r.version, 1); check(r, 'url', SAMPLES.url); ok('python v1 frame decodes'); }
  { const { x, sr } = readWav(path.join(dir, 'noise14.wav')); check(BS.decodeBuffer(x, sr), 'url', SAMPLES.url); ok('spectrum turbo @ 14 dB SNR'); }
  { const { x, sr } = readWav(path.join(dir, 'wow.wav')); check(BS.decodeBuffer(x, sr), 'url', SAMPLES.url); ok('ultrasonic with 0.5% wow + 30 dB SNR'); }
  // JS-encoded WAV decoded by python modem.receive
  const rx = `
import sys, soundfile as sf
from baudspectrum import modem
from baudspectrum.codec import payload as pl
x, sr = sf.read(sys.argv[1], dtype='float32')
f = modem.receive(x, sr)
print(f.mode.name, f.ptype, pl.decode(f.ptype, f.payload).text.replace('\\n', '|'))
`;
  for (const mode of MODES) for (const type of Object.keys(SAMPLES)) {
    const file = path.join(dir, `js_${mode}_${type}.wav`);
    fs.writeFileSync(file, BS.toWav(BS.encodeMessage(type, SAMPLES[type], mode, SR), SR));
    const out = execFileSync('python3', ['-c', rx, file], { encoding: 'utf8' }).trim();
    const want = (type === 'url' ? BS.validateUrl(SAMPLES[type]) : SAMPLES[type]).replace(/\n/g, '|');
    assert.ok(out.endsWith(' ' + want), `${mode}/${type}: ${out}`);
    ok(`python decodes js wav ${mode}/${type}`);
  }
  fs.rmSync(dir, { recursive: true, force: true });
}

// ---- acoustic modes (docs/protocol.md section 12) ----
const AC = ['fast', 'balanced', 'robust', 'ultra_fast', 'ultra_robust'];
const AC_ID = { fast: 5, balanced: 6, robust: 7, ultra_fast: 8, ultra_robust: 9 };
const AC_TEXT = 'Acoustic modem test: the quick brown fox jumps over the lazy dog 0123456789.';
{
  for (const sp of AC) for (const sr of [44100, 48000]) {
    const r = BS.decodeBuffer(BS.encodeMessage('text', AC_TEXT, 'acoustic_' + sp, sr), sr);
    check(r, 'text', AC_TEXT); assert.equal(r.modeName, 'acoustic_' + sp); assert.equal(r.mode, AC_ID[sp]);
    ok(`js roundtrip acoustic_${sp} @${sr}`);
  }
  for (const type of Object.keys(SAMPLES)) {
    check(BS.decodeBuffer(BS.encodeMessage(type, SAMPLES[type], 'acoustic_fast', SR), SR), type, SAMPLES[type]);
    ok(`js roundtrip acoustic_fast/${type}`);
  }
  assert.equal(BS.encodeMessage('text', 'x', 'acoustic', SR).length, BS.encodeMessage('text', 'x', 'acoustic_balanced', SR).length);
  // erasure-aware RS: 32 erasures + 0 errors, and 10 erasures + 11 errors, are correctable
  const msg = Uint8Array.from({ length: 100 }, (_, i) => (i * 37 + 5) & 255), enc = BS.rsProtect(msg);
  const bad = Uint8Array.from(enc), er = []; for (let i = 0; i < 32; i++) { er.push(i * 4); bad[i * 4] ^= 0xA5; }
  assert.deepEqual(Array.from(BS.rsDecodeChunk(bad, er)), Array.from(msg));
  assert.equal(BS.rsDecodeChunk(bad, []), null);
  const bad2 = Uint8Array.from(enc), er2 = [];
  for (let i = 0; i < 10; i++) { er2.push(3 + i * 7); bad2[3 + i * 7] ^= 0x3C; }
  for (let i = 0; i < 11; i++) bad2[1 + i * 7 + 1] ^= 0x81;
  assert.deepEqual(Array.from(BS.rsDecodeChunk(bad2, er2)), Array.from(msg));
  ok('RS erasure decode (32 erasures; 10 erasures + 11 errors)');
  // 20 s robust message decodes in < 3 s
  const long = 'The quick brown fox jumps over the lazy dog. '.repeat(6).slice(0, 260);
  const x = BS.encodeMessage('text', long, 'acoustic_robust', SR);
  assert.ok(x.length / SR > 19.5 && x.length / SR < 22, 'long burst ' + x.length / SR);
  const t0 = performance.now(), r = BS.decodeBuffer(x, SR), dt = performance.now() - t0;
  check(r, 'text', long); assert.ok(dt < 3000, `decode took ${dt.toFixed(0)} ms`);
  ok(`20 s robust message decodes in ${dt.toFixed(0)} ms`);
}
if (have) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'bsac-'));
  const gen = `
import sys, numpy as np, soundfile as sf
from scipy import signal
import room_sim
from baudspectrum import modem
from baudspectrum.codec import framing, payload as pl
from baudspectrum.codec.types import Mode, PayloadType
from baudspectrum.modem import acoustic
d, text = sys.argv[1], sys.argv[2]
M = {'fast': Mode.ACOUSTIC_FAST, 'balanced': Mode.ACOUSTIC_BALANCED, 'robust': Mode.ACOUSTIC_ROBUST,
     'ultra_fast': Mode.ACOUSTIC_ULTRA_FAST, 'ultra_robust': Mode.ACOUSTIC_ULTRA_ROBUST}
pay = pl.encode(pl.Payload(PayloadType.TEXT, text))
lead = np.zeros(int(0.4 * 44100), np.float32)
for s, mode in M.items():
    x = modem.transmit(pay, mode, PayloadType.TEXT)
    sf.write(f'{d}/ac_{s}.wav', x, 44100)
    np.asarray(x, dtype='<f4').tofile(f'{d}/ac_{s}.f32')
    rt, drr = (0.2, 10) if s in ('fast', 'ultra_fast') else (0.3, 6)
    hf = s.startswith('ultra')
    sf.write(f'{d}/ac_{s}_room.wav', room_sim.room(np.concatenate([lead, x]), rt, drr, snr_db=20, seed=1, hf=hf), 44100)
    if s != 'fast':
        sf.write(f'{d}/ac_{s}_48k.wav', signal.resample_poly(x, 160, 147).astype(np.float32), 48000)
    if hf:
        for tag, ppm in (('clock', 1000), ('clockneg', -1000)):
            sf.write(f'{d}/ac_{s}_{tag}.wav', room_sim.room(np.concatenate([lead, x]), 0.1, 10, snr_db=30, seed=2, clock_ppm=ppm, hf=True), 44100)
for s, speed in (('balanced', 'balanced'), ('ultra_fast', 'ultra-fast'), ('ultra_robust', 'ultra-robust')):
    fr = framing.build(pay, acoustic.PARAMS[speed].mode, PayloadType.TEXT)
    np.asarray(acoustic.modulate(fr, speed, 48000), dtype='<f4').tofile(f'{d}/ac_{s}_48k_enc.f32')
x = modem.transmit(pay, Mode.ACOUSTIC_BALANCED, PayloadType.TEXT)
sf.write(f'{d}/ac_balanced_clock.wav', room_sim.room(np.concatenate([lead, x]), 0.1, 10, snr_db=30, seed=2, clock_ppm=1000), 44100)
`;
  execFileSync('python3', ['-c', gen, dir, AC_TEXT], { stdio: ['ignore', 'inherit', 'inherit'], env: { ...process.env, PYTHONPATH: path.join(here, '..', 'tools') + path.delimiter + (process.env.PYTHONPATH || '') } });
  const f32 = f => new Float32Array(new Uint8Array(fs.readFileSync(f)).buffer);
  for (const sp of AC) {
    const ref = f32(path.join(dir, `ac_${sp}.f32`)), mine = BS.encodeMessage('text', AC_TEXT, 'acoustic_' + sp, SR);
    assert.equal(mine.length, ref.length, sp + ' length');
    let md = 0; for (let i = 0; i < ref.length; i++) md = Math.max(md, Math.abs(ref[i] - mine[i]));
    assert.ok(md < 1e-4, `acoustic_${sp} max diff ${md}`);
    ok(`js encode matches python waveform acoustic_${sp} (max diff ${md.toExponential(1)})`);
  }
  for (const sp of ['balanced', 'ultra_fast', 'ultra_robust']) {
    const ref = f32(path.join(dir, `ac_${sp}_48k_enc.f32`)), mine = BS.encodeMessage('text', AC_TEXT, 'acoustic_' + sp, 48000);
    assert.equal(mine.length, ref.length);
    let md = 0; for (let i = 0; i < ref.length; i++) md = Math.max(md, Math.abs(ref[i] - mine[i]));
    assert.ok(md < 1e-4, `48k max diff ${md}`); ok(`js encode matches python waveform acoustic_${sp} @48000`);
  }
  for (const sp of AC) {
    const { x, sr } = readWav(path.join(dir, `ac_${sp}.wav`));
    const r = BS.decodeBuffer(x, sr); check(r, 'text', AC_TEXT); assert.equal(r.modeName, 'acoustic_' + sp);
    ok(`python wav acoustic_${sp} decodes in JS`);
  }
  for (const [sp, name] of [['fast', 'room RT60 0.2 / DRR +10 / SNR 20'], ['balanced', 'room RT60 0.3 / DRR +6 / SNR 20'], ['robust', 'room RT60 0.3 / DRR +6 / SNR 20'],
    ['ultra_fast', 'hf room RT60 0.2 / DRR +10 / SNR 20'], ['ultra_robust', 'hf room RT60 0.3 / DRR +6 / SNR 20']]) {
    const { x, sr } = readWav(path.join(dir, `ac_${sp}_room.wav`));
    check(BS.decodeBuffer(x, sr), 'text', AC_TEXT); ok(`acoustic_${sp} under ${name}`);
  }
  for (const sp of ['balanced', 'robust', 'ultra_fast', 'ultra_robust']) {
    const { x, sr } = readWav(path.join(dir, `ac_${sp}_48k.wav`)); assert.equal(sr, 48000);
    check(BS.decodeBuffer(x, sr), 'text', AC_TEXT); ok(`acoustic_${sp} python wav resampled to 48 kHz`);
  }
  { const { x, sr } = readWav(path.join(dir, 'ac_balanced_clock.wav'));
    check(BS.decodeBuffer(x, sr), 'text', AC_TEXT); ok('acoustic_balanced with +1000 ppm clock error (end-chirp ratio)'); }
  for (const sp of ['ultra_fast', 'ultra_robust']) for (const tag of ['clock', 'clockneg']) {
    const { x, sr } = readWav(path.join(dir, `ac_${sp}_${tag}.wav`));
    check(BS.decodeBuffer(x, sr), 'text', AC_TEXT); ok(`acoustic_${sp} with ${tag === 'clock' ? '+' : '-'}1000 ppm clock error (header ratio search)`);
  }
  const rx2 = `
import sys, soundfile as sf
from baudspectrum import modem
from baudspectrum.codec import payload as pl
x, sr = sf.read(sys.argv[1], dtype='float32')
f = modem.receive(x, sr)
print(f.mode.name, pl.decode(f.ptype, f.payload).text)
`;
  for (const sp of AC) {
    const file = path.join(dir, `js_ac_${sp}.wav`);
    fs.writeFileSync(file, BS.toWav(BS.encodeMessage('text', AC_TEXT, 'acoustic_' + sp, SR), SR));
    const out = execFileSync('python3', ['-c', rx2, file], { encoding: 'utf8' }).trim();
    assert.equal(out, 'ACOUSTIC_' + sp.toUpperCase() + ' ' + AC_TEXT); ok(`python decodes js wav acoustic_${sp}`);
  }
  fs.rmSync(dir, { recursive: true, force: true });
}

// ---- noise / negative ----
{
  let seed = 7; const rnd = () => (seed = (seed * 1664525 + 1013904223) >>> 0) / 4294967296;
  assert.equal(BS.decodeBuffer(new Float32Array(SR * 2).map(() => rnd() - 0.5), SR), null); ok('noise gives no frame');
  assert.equal(BS.decodeBuffer(new Float32Array(SR), SR), null); ok('silence gives no frame');
}

// ---- StreamDecoder ----
{
  let seed = 99; const rnd = () => (seed = (seed * 1664525 + 1013904223) >>> 0) / 4294967296;
  for (const [mode, type] of [['turbo', 'url'], ['hyper', 'text'], ['afsk', 'wifi'], ['ultrasonic', 'url'], ['rom', 'vcard']]) {
    const x = BS.encodeMessage(type, SAMPLES[type], mode, SR);
    const lead = SR * 1, tail = SR * 2, all = new Float32Array(lead + x.length + tail);
    all.set(x, lead);
    for (let i = 0; i < all.length; i++) all[i] += (rnd() - 0.5) * 0.002;
    const got = [], sd = new BS.StreamDecoder(SR, (m, r) => got.push([m, r]));
    for (let i = 0; i + 1024 <= all.length; i += 1024) sd.feed(all.subarray(i, i + 1024));
    sd.flush();
    assert.equal(got.length, 1, `${mode}/${type} fired ${got.length}x`);
    assert.equal(got[0][0].type, type); assert.equal(got[0][0].text, type === 'url' ? BS.validateUrl(SAMPLES[type]) : SAMPLES[type]);
    ok(`StreamDecoder 1024-chunks ${mode}/${type} fires once`);
  }
  { // acoustic bursts through the live decoder: 1024- and 128-sample chunks, 44.1 and 48 kHz
    for (const [sp, chunk, sr] of [['fast', 1024, SR], ['balanced', 1024, SR], ['robust', 1024, SR], ['balanced', 128, SR], ['balanced', 1024, 48000], ['robust', 128, 48000],
      ['ultra_fast', 1024, SR], ['ultra_robust', 1024, SR], ['ultra_fast', 128, 48000], ['ultra_robust', 1024, 48000]]) {
      const x = BS.encodeMessage('text', AC_TEXT, 'acoustic_' + sp, sr);
      const lead = sr * 1, all = new Float32Array(lead + x.length + sr * 2);
      all.set(x, lead);
      for (let i = 0; i < all.length; i++) all[i] += (rnd() - 0.5) * 0.002;
      const got = [], sd = new BS.StreamDecoder(sr, (m, r) => got.push([m, r]));
      let worst = 0;
      for (let i = 0; i + chunk <= all.length; i += chunk) {
        const t0 = performance.now(); sd.feed(all.subarray(i, i + chunk)); worst = Math.max(worst, performance.now() - t0);
      }
      assert.equal(got.length, 1, `acoustic_${sp} fired ${got.length}x before flush`);
      sd.flush();
      assert.equal(got.length, 1, `acoustic_${sp} fired ${got.length}x`);
      assert.equal(got[0][0].type, 'text'); assert.equal(got[0][0].text, AC_TEXT); assert.equal(got[0][1].modeName, 'acoustic_' + sp);
      assert.ok(worst < 40, `worst feed ${worst.toFixed(1)} ms`);
      ok(`StreamDecoder acoustic_${sp} ${chunk}-chunks @${sr} fires once (worst feed ${worst.toFixed(1)} ms)`);
    }
  }
  { // two different messages back to back are both reported
    const a = BS.encodeMessage('text', 'first', 'turbo', SR), b = BS.encodeMessage('text', 'second', 'turbo', SR);
    const all = new Float32Array(SR * 6 + a.length + b.length); all.set(a, SR); all.set(b, SR * 3 + a.length);
    const got = [], sd = new BS.StreamDecoder(SR, m => got.push(m.text));
    for (let i = 0; i + 1024 <= all.length; i += 1024) sd.feed(all.subarray(i, i + 1024));
    assert.deepEqual(got, ['first', 'second']); ok('StreamDecoder distinct messages');
  }
}
// ---- protocol v3: multi-pass blocks ----
{
  const T = 'Fill-in test: two 32-byte blocks of ASCII text, sent twice over.';
  const pay = BS.encodePayload('text', T);
  const decodeAll = (x) => {
    const msgs = [];
    const d = new BS.StreamDecoder(SR, () => {}, () => {}, { budget: 60, onEvent: e => { if (e.kind === 'message') msgs.push(e); } });
    for (let i = 0; i < x.length; i += 4096) d.feed(x.subarray(i, i + 4096));
    d.flush();
    return msgs;
  };
  const textOf = m => BS.decodeMessage({ ptype: m.ptype, payload: m.payload }).text;

  // Block layout and CRC checks.
  const frames = BS.blockFrames(pay, 1, 'turbo', 42);
  assert.equal(frames.length, 2);
  const b0 = BS.parseBlock(frames[0]), b1 = BS.parseBlock(frames[1]);
  assert.equal(b0.idx, 0); assert.equal(b0.cnt, 2); assert.equal(b0.data.length, 32);
  assert.equal(b1.idx, 1); assert.equal(b1.data.length, pay.length - 32); assert.equal(b1.msgid, 42);
  assert.equal(b0.repeats, 5); assert.equal(BS.parseBlock(BS.blockFrames(pay, 1, 'turbo', 42, 8)[1]).repeats, 8);
  assert.throws(() => BS.blockFrames(pay, 1, 'turbo', 42, 9));
  const corrupt = Uint8Array.from(frames[0]); corrupt[5] ^= 0x10; // RS can absorb a few bytes, so flip many
  for (let i = 0; i < corrupt.length; i++) corrupt[i] ^= 0xA5;
  assert.equal(BS.parseBlock(corrupt), null);
  ok('v3 block layout parses (REPEATS in header); corrupted block rejected');

  // Assembler: out-of-order, duplicate, progress text, completion.
  let clock = 0;
  const asm = new BS.Assembler({ budget: 30, now: () => clock });
  let ev = asm.feed(b1);
  assert.equal(ev.length, 1); assert.equal(ev[0].kind, 'progress'); assert.equal(ev[0].final, false);
  assert.equal(ev[0].have, b1.data.length); assert.equal(ev[0].total, pay.length);
  assert.equal(ev[0].text, '_'.repeat(32) + T.slice(32));
  assert.equal(asm.feed(b1).length, 0, 'duplicate block emits nothing');
  ev = asm.feed(b0);
  assert.equal(ev.length, 1); assert.equal(ev[0].kind, 'message'); assert.equal(ev[0].type, 'text');
  // pass = max receipts of one IDX; the duplicate above was a second receipt of block 1.
  assert.equal(textOf(ev[0]), T); assert.equal(ev[0].pass, 2);
  assert.equal(asm.feed(b0).length, 0, 'repeat pass of a completed message is not re-emitted');
  ok('Assembler: out-of-order, duplicates, "_" for missing bytes, one message');

  // Assembler: timeout abandons a partial message with a final progress event.
  clock = 100;
  const other = BS.parseBlock(BS.blockFrames(pay, 1, 'turbo', 7)[0]);
  asm.feed(other);
  assert.equal(asm.flush(120).length, 0);
  ev = asm.flush(131);
  assert.equal(ev.length, 1); assert.equal(ev[0].kind, 'progress'); assert.equal(ev[0].final, true);
  assert.equal(ev[0].msgid, 7); assert.equal(asm.flush(200).length, 0);
  ok('Assembler: silent key abandoned after budget with final progress');

  // JS encode -> JS decode for every cable and acoustic mode; two passes, one COMPLETE each.
  for (const mode of ['rom', 'turbo', 'afsk', 'ultrasonic', 'acoustic_balanced']) {
    const blocks = BS.buildBlocks(pay, 1, mode, 42, SR);
    assert.equal(blocks.length, 2);
    const msgs = decodeAll(BS.buildPasses(blocks, 2, SR));
    assert.equal(msgs.length, 1, mode + ' messages');
    assert.equal(textOf(msgs[0]), T); assert.equal(msgs[0].msgid, 42);
    ok(`v3 js roundtrip ${mode}: 2 blocks x 2 passes -> one message`);
  }
}

// ---- protocol v3: automatic REPEATS, per-message budget ----
{
  const shortUrl = BS.encodePayload('url', 'https://www.example.com/hi');
  const long260 = 'The quick brown fox jumps over the lazy dog. '.repeat(6).slice(0, 260);
  const longPay = BS.encodePayload('text', long260);
  assert.equal(BS.autoRepeats(shortUrl.length, 'rom', SR), 8);
  assert.equal(BS.autoRepeats(shortUrl.length, 'acoustic_balanced', SR), 8);
  assert.equal(BS.autoRepeats(longPay.length, 'acoustic_balanced', SR), 3);
  const bal = BS.buildBlocks(longPay, 'text', 'acoustic_balanced', 5, SR);
  assert.equal(bal.length, 9);
  assert.equal(BS.parseBlock(BS.blockFrames(longPay, 'text', 'acoustic_balanced', 5, 3)[0]).repeats, 3);
  const airBal = bal.reduce((a, b) => a + b.length, 0) / SR;
  assert.ok(Math.abs(airBal - BS.passAirtime(longPay.length, 'acoustic_balanced', SR)) < 1e-6, 'passAirtime matches the modulated blocks');
  const romBlocks = BS.buildBlocks(longPay, 'text', 'rom', 5, SR);
  const airRom = romBlocks.reduce((a, b) => a + b.length, 0) / SR;
  assert.ok(Math.abs(airRom - BS.passAirtime(longPay.length, 'rom', SR)) / airRom < 0.05, 'cable pass estimate within 5% of actual');
  ok(`auto REPEATS: short URL -> 8, 260-char balanced -> 3 (pass ${airBal.toFixed(2)} s), cable estimate ${airRom.toFixed(2)} s`);

  // Budget per message = max(30, 1.3 x REPEATS x pass + 5, manual). Header-driven: manual 30 s is overridden.
  const frames = BS.blockFrames(longPay, 'text', 'acoustic_balanced', 5, 3).map(f => BS.parseBlock(f));
  let clock = 0;
  const asm = new BS.Assembler({ budget: 30, sr: SR, now: () => clock });
  asm.feed(frames[0]);
  const want = Math.max(30, 1.3 * 3 * airBal + 5);
  assert.equal(asm.flush(want - 1).length, 0, 'no abandon before the header budget');
  assert.equal(asm.flush(want + 0.01)[0].final, true, 'abandoned after the header budget');
  ok(`Assembler budget from header: ${want.toFixed(1)} s (manual 30 s overridden)`);
}

// ---- protocol v3: Python cross-check (skipped when baudspectrum is not importable) ----
{
  const pyEnv = { ...process.env, PYTHONPATH: path.join(here, '..', 'src') + path.delimiter + (process.env.PYTHONPATH || '') };
  const havePy = spawnSync('python3', ['-c', 'import baudspectrum'], { env: pyEnv }).status === 0;
  if (!havePy) console.log('skip v3 python cross-check: python3 cannot import baudspectrum');
  else {
    const T = 'Python and JS agree on v3 blocks: two blocks, ASCII.';
    const pay = BS.encodePayload('text', T);
    const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'bs-v3py-'));
    // Python writes a 2-block, 2-pass WAV per mode (framing/fec from src, modulators from src).
    const gen = `
import sys, struct, wave
import numpy as np
from baudspectrum.codec import fec, framing
from baudspectrum.modem import spectrum, afsk, acoustic
d, msg = sys.argv[1], sys.argv[2].encode('utf-8')
SR = 44100
def frames(payload, mode, msgid):
    cnt = (len(payload) + 31) // 32; crc = framing.crc16(payload); out = []
    for idx in range(cnt):
        data = payload[idx * 32:(idx + 1) * 32]
        body = bytes([0x30 | mode, 1, msgid, idx, cnt, 2]) + struct.pack('>HH', len(payload), crc) + bytes([len(data)]) + data
        out.append(fec.protect(b'BS' + body + struct.pack('>H', framing.crc16(body))))
    return out
def burst(frame, mode):
    if mode == 1: return spectrum.modulate(frame, 'turbo', SR)
    if mode == 3: return afsk.modulate(frame, SR)
    return acoustic.modulate(frame, 'balanced', SR)
for mode in (1, 3, 6):
    bursts = [np.concatenate([burst(f, mode), np.zeros(int(0.2 * SR), np.float32)]) for f in frames(msg, mode, 42)]
    gap = np.zeros(int(0.5 * SR), np.float32)
    one = np.concatenate(bursts)
    x = np.concatenate([one, gap, one])
    pcm = (np.clip(x, -1, 1) * 32767).astype('<i2')
    with wave.open(f'{d}/py_{mode}.wav', 'wb') as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR); w.writeframes(pcm.tobytes())
`;
    execFileSync('python3', ['-c', gen, dir, T], { env: pyEnv, stdio: ['ignore', 'inherit', 'inherit'] });
    for (const mode of [1, 3, 6]) {
      const b = fs.readFileSync(path.join(dir, `py_${mode}.wav`));
      const x = new Float32Array(Math.floor((b.length - 44) / 2));
      for (let i = 0; i < x.length; i++) x[i] = b.readInt16LE(44 + 2 * i) / 32768;
      const msgs = [];
      const d = new BS.StreamDecoder(SR, () => {}, () => {}, { budget: 60, onEvent: e => { if (e.kind === 'message') msgs.push(e); } });
      for (let i = 0; i < x.length; i += 4096) d.feed(x.subarray(i, i + 4096));
      d.flush();
      assert.equal(msgs.length, 1, `python mode ${mode}: one message`);
      assert.equal(BS.decodeMessage({ ptype: msgs[0].ptype, payload: msgs[0].payload }).text, T);
      ok(`v3 python wav -> js decode (mode ${mode})`);
    }

    // JS blocks -> Python parses the frames (fec + CRCs) and reassembles the payload.
    const hex = BS.blockFrames(pay, 1, 'turbo', 9, 2).map(f => Array.from(f, v => v.toString(16).padStart(2, '0')).join(''));
    const check = `
import sys, json, struct
from baudspectrum.codec import fec, framing
parts = {}; cnt = None; totlen = msgcrc = None
for h in json.loads(sys.stdin.read()):
    core = fec.recover(bytes.fromhex(h))
    assert core is not None and core[:2] == b'BS' and core[2] >> 4 == 3
    assert framing.crc16(core[2:-2]) == struct.unpack('>H', core[-2:])[0]
    cnt = core[6]; assert core[7] == 2; totlen, msgcrc = struct.unpack('>HH', core[8:12]); ln = core[12]
    assert len(core) == 13 + ln + 2
    parts[core[5]] = core[13:13 + ln]
payload = b''.join(parts[i] for i in sorted(parts))
assert len(parts) == cnt and len(payload) == totlen and framing.crc16(payload) == msgcrc
sys.stdout.write(payload.decode('utf-8'))
`;
    const out = execFileSync('python3', ['-c', check], { env: pyEnv, input: JSON.stringify(hex), encoding: 'utf8' });
    assert.equal(out, T); ok('v3 js blocks -> python parse + reassemble (fec, block CRC, payload CRC)');
  }
}
console.log('all passed');

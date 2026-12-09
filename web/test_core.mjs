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
  { // two different messages back to back are both reported
    const a = BS.encodeMessage('text', 'first', 'turbo', SR), b = BS.encodeMessage('text', 'second', 'turbo', SR);
    const all = new Float32Array(SR * 6 + a.length + b.length); all.set(a, SR); all.set(b, SR * 3 + a.length);
    const got = [], sd = new BS.StreamDecoder(SR, m => got.push(m.text));
    for (let i = 0; i + 1024 <= all.length; i += 1024) sd.feed(all.subarray(i, i + 1024));
    assert.deepEqual(got, ['first', 'second']); ok('StreamDecoder distinct messages');
  }
}
console.log('all passed');

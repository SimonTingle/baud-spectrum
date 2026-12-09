// Run: node web/test_decoder.mjs  (evaluates the <script id="core"> block of index.html)
import fs from 'node:fs';
import assert from 'node:assert/strict';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const html = fs.readFileSync(path.join(path.dirname(fileURLToPath(import.meta.url)), 'index.html'), 'utf8');
const src = /<script id="core">([\s\S]*?)<\/script>/.exec(html)[1];
const BS = new Function(src + '\nreturn BS;')();

// Vectors generated with python baudspectrum.codec.framing/prefix and reedsolo.RSCodec(32).
const V = {"short": {"url": "https://www.example.com/hi", "payload": "806578616d706c65846869", "frame": "4253110b806578616d706c65846869de14d353154ff926401cce00628068d965f1fc8083b0c4d190b8d4446fd203da017b"}, "long": {"url": "https://github.com/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa?utm_source=bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb.org/", "payload": "818f616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161916262626262626262626262626262626262626262626262626262626262626262626262626262626262626262626262626262626262626262626262626262626262626262626262626262626262626262626262626262626262626262626262626262626286", "frame": "425311e0818f616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161616161916262626262626262626262626262626262626262626262626262626262626262626262626262626262626262626262626262626262626262626262626262626262626262626262626262626262626262626262626262626262626262626262627616a8bcce10ce42ce09614153477373c2d13114a64490e5a036b19750cf9db96262626286208cf4d9cefeff6f4db9459d0f08810c4efc65a79b955018f7ab8676853e1ffe68a9"}, "rsraw": "68656c6c6f20776f726c642c207265656420736f6c6f6d6f6e21642114c222060569a38ac95fae8368311cac7a079f126f4578573a673b8317ef"};
const hex = h => Uint8Array.from(Buffer.from(h, 'hex'));

// ---- tiny reference modulators per docs/PLAN.md ----
function spectrumMod(frame, speed, sr) {
  const tS = sr / 3.5e6, out = []; let level = 0.8, frac = 0;
  const half = T => { const n = T * tS + frac, k = Math.floor(n); frac = n - k; for (let i = 0; i < k; i++) out.push(level); level = -level; };
  const pT = 2168 / speed, np = Math.round(0.5 * sr / (pT * tS));
  for (let i = 0; i < np; i++) half(pT);
  half(667 / speed); half(735 / speed);
  for (const b of frame) for (let k = 7; k >= 0; k--) { const T = (b >> k & 1 ? 1710 : 855) / speed; half(T); half(T); }
  half(945 / speed);
  for (let i = 0; i < 0.1 * sr; i++) out.push(0);
  return BS.lp2(Float32Array.from(out), 12000, sr);
}
function afskMod(frame, sr) {
  const bits = []; const bl = sr / 1200; let phase = 0; const out = [];
  const tone = (f, n) => { for (let i = 0; i < n; i++) { out.push(0.8 * Math.sin(phase)); phase += 2 * Math.PI * f / sr; } };
  let acc = 0;
  const bit = v => { acc += bl; const n = Math.round(acc); acc -= n; tone(v ? 1200 : 2200, n); };
  tone(1200, Math.round(0.5 * sr));
  for (const b of [0x2D, 0xD4, ...frame]) { bit(0); for (let k = 0; k < 8; k++) bit(b >> k & 1); bit(1); }
  tone(1200, Math.round(0.1 * sr));
  for (let i = 0; i < 0.1 * sr; i++) out.push(0);
  return Float32Array.from(out);
}
const twice = (f, sr) => { const a = f(), g = new Float32Array(Math.round(0.2 * sr)); const o = new Float32Array(a.length * 2 + g.length); o.set(a); o.set(g, a.length); o.set(a, a.length + g.length); return o; };
let seed = 12345; const rnd = () => (seed = (seed * 1664525 + 1013904223) >>> 0) / 4294967296;
const degrade = (x, gain, noise, dc) => x.map(v => v * gain + (rnd() - 0.5) * 2 * noise + dc);

let n = 0; const ok = name => console.log('ok', ++n, name);

// RS / frame vs python
assert.deepEqual([...BS.rsRecover(hex(V.rsraw))], [...Buffer.from('hello world, reed solomon!')]); ok('RS decode python vector');
{ const b = hex(V.rsraw); for (const p of [0, 5, 17, 30, 40, 55]) b[p] ^= 0x5a; // 6 errors <= 16
  assert.equal(Buffer.from(BS.rsRecover(b)).toString(), 'hello world, reed solomon!'); ok('RS corrects 6 errors'); }
{ const b = hex(V.rsraw); for (let p = 0; p < 20; p++) b[p] ^= 0xff; assert.equal(BS.rsRecover(b), null); ok('RS rejects 20 errors'); }
for (const k of ['short', 'long']) {
  const f = hex(V[k].frame), fr = BS.parseFrame(f);
  assert.equal(Buffer.from(fr.payload).toString('hex'), V[k].payload); assert.equal(fr.mode, 1);
  assert.equal(BS.prefixDecode(fr.payload), V[k].url);
  const bad = Uint8Array.from(f); for (const p of [1, 100 % f.length, 200 % f.length, f.length - 3, f.length - 40]) bad[p] ^= 0x33;
  assert.equal(BS.parseFrame(bad).payload.length, fr.payload.length); ok('frame ' + k + ' (RS chunked ' + f.length + ' bytes) + corruption');
}
assert.throws(() => BS.validateUrl('javascript:alert(1)')); assert.throws(() => BS.validateUrl('ftp://x.com'));
assert.throws(() => BS.validateUrl('https://a.com/' + 'x'.repeat(260))); assert.throws(() => BS.prefixDecode(Uint8Array.of(0x92)));
assert.equal(BS.validateUrl('http://a.org/x'), 'http://a.org/x'); ok('url validation');

// Audio round trips
const frame = hex(V.short.frame), want = V.short.url;
const mk = (kind, sr, speed) => twice(() => kind === 'afsk' ? afskMod(frame, sr) : spectrumMod(frame, speed, sr), sr);
for (const sp of [1, 2, 3]) {
  const r = BS.decodeToUrl(mk("s", 44100, sp), 44100); assert.equal(r && r.url, want); assert.equal(r.kind, 'spectrum'); ok('spectrum speed x' + sp);
}
{ const r = BS.decodeToUrl(mk('afsk', 44100), 44100); assert.equal(r && r.url, want); assert.equal(r.kind, 'afsk'); ok('afsk'); }
for (const sp of [1, 2, 3]) { const r = BS.decodeToUrl(degrade(mk('s', 44100, sp), 0.05, 0.004, 0.02), 44100); assert.equal(r && r.url, want); ok('spectrum x' + sp + ' quiet+noise+dc'); }
{ const r = BS.decodeToUrl(degrade(mk('afsk', 44100), 0.1, 0.01, 0.01), 44100); assert.equal(r && r.url, want); ok('afsk quiet+noise'); }
{ const r = BS.decodeToUrl(mk('s', 48000, 2), 48000); assert.equal(r && r.url, want); ok('spectrum turbo @48000 resampled'); }
{ const r = BS.decodeToUrl(mk('afsk', 48000), 48000); assert.equal(r && r.url, want); ok('afsk @48000 resampled'); }
{ const f = hex(V.long.frame); const x = twice(() => spectrumMod(f, 2, 44100), 44100); const r = BS.decodeToUrl(x, 44100); assert.equal(r && r.url, V.long.url); ok('long (chunked RS) spectrum turbo'); }
{ // first copy damaged (wipe pilot-sized chunk of the first burst's data): second copy used
  const x = mk('s', 44100, 2); for (let i = 30000; i < 33000; i++) x[i] = 0;
  const r = BS.decodeToUrl(x, 44100); assert.equal(r && r.url, want); ok('damaged first copy, second copy decodes'); }
// streaming segmenter
{ const sr = 44100, got = []; const sg = new BS.Segmenter(sr, s => got.push(s));
  const sil = new Float32Array(sr), x = mk('s', 44100, 3); const all = new Float32Array(sil.length * 2 + x.length); all.set(x, sil.length);
  for (let i = 0; i < all.length; i += 2048) sg.push(all.subarray(i, Math.min(all.length, i + 2048)));
  assert.equal(got.length, 1); assert.equal(BS.decodeToUrl(got[0], sr).url, want); ok('segmenter + decode'); }
assert.equal(BS.decodeToUrl(new Float32Array(44100 * 2).map(() => rnd() - 0.5), 44100), null); ok('noise gives no frame');
console.log('all passed');

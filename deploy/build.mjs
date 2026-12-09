// Usage: node deploy/build.mjs <outDir>
// Copies web/ runtime files, adds SRI (sha384) + ?v=<hash8> cache-busting to index.html. Idempotent.
import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import { fileURLToPath } from 'node:url';

const src = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', 'web');
const out = process.argv[2];
if (!out) { console.error('usage: node deploy/build.mjs <outDir>'); process.exit(2); }
const dst = path.resolve(out);
fs.mkdirSync(dst, { recursive: true });

const required = ['index.html', 'app.js', 'core.js', 'qr.js', 'style.css', 'nojs.css'];
const extra = /\.(png|svg|webmanifest|txt|xml|ico)$/;
const files = new Set(required);
for (const f of fs.readdirSync(src)) if (extra.test(f)) files.add(f);
for (const f of files) {
  if (!fs.existsSync(path.join(src, f))) throw new Error('missing runtime file: web/' + f);
  fs.copyFileSync(path.join(src, f), path.join(dst, f));
}
// Well-known files (security.txt) live in a dot-directory; copy it whole.
if (fs.existsSync(path.join(src, '.well-known'))) fs.cpSync(path.join(src, '.well-known'), path.join(dst, '.well-known'), { recursive: true });

const hashes = {};
function hashOf(name) {
  const file = path.join(dst, name);
  if (!fs.existsSync(file)) throw new Error('index.html references missing file: ' + name);
  return hashes[name] ??= crypto.createHash('sha384').update(fs.readFileSync(file)).digest();
}
function rewrite(tag, attr) {
  const m = new RegExp('\\s' + attr + '="([^"]+)"').exec(tag);
  if (!m) return tag;
  const url = m[1];
  if (/^(?:[a-z][a-z0-9+.-]*:|\/\/)/i.test(url)) return tag; // external: leave alone
  const name = url.split(/[?#]/)[0].replace(/^\.?\//, '');
  const digest = hashOf(name);
  const v = digest.toString('hex').slice(0, 8);
  tag = tag.replace(m[0], ` ${attr}="${name}?v=${v}"`);
  tag = tag.replace(/\s(?:integrity|crossorigin)="[^"]*"/g, '');
  return tag.replace(/\s*\/?>$/, (e) => ` integrity="sha384-${digest.toString('base64')}" crossorigin="anonymous"` + (e.includes('/') ? ' />' : '>'));
}

let html = fs.readFileSync(path.join(dst, 'index.html'), 'utf8');
html = html.replace(/<script\b[^>]*\ssrc="[^"]+"[^>]*>/g, (t) => rewrite(t, 'src'));
html = html.replace(/<link\b[^>]*>/g, (t) => /rel="stylesheet"/.test(t) ? rewrite(t, 'href') : t);
fs.writeFileSync(path.join(dst, 'index.html'), html);
console.log('built ' + dst + ' (' + files.size + ' files + .well-known/)');

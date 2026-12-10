// Browser tests for web/ (Playwright + Chromium with a fake microphone).
// Run: node tests_web/test_web.mjs
// Each decode case launches its own browser, because the fake-capture WAV is a launch flag.
import { createRequire } from 'node:module';
import http from 'node:http';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { execFileSync } from 'node:child_process';

const require = createRequire(import.meta.url);
const { chromium } = require('playwright');
const BS = require('../web/core.js');

const here = path.dirname(fileURLToPath(import.meta.url));
const srcWebDir = path.resolve(here, '..', 'web');
// Serve the output of deploy/build.mjs (SRI + cache-busting), built into a temp dir.
const webDir = fs.mkdtempSync(path.join(os.tmpdir(), 'bs-build-'));
execFileSync(process.execPath, [path.join(here, '..', 'deploy', 'build.mjs'), webDir], { stdio: 'inherit' });
const STRICT_CSP = "default-src 'none'; script-src 'self' blob:; style-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; worker-src 'self' blob:; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'; manifest-src 'self'";
const outDir = path.join(here, 'out');
const SR = 44100;
const MIME = { '.html': 'text/html', '.js': 'text/javascript', '.mjs': 'text/javascript',
  '.css': 'text/css', '.png': 'image/png', '.svg': 'image/svg+xml' };

const CASES = [
  { type: 'url', text: 'https://www.simontingle.com', expect: 'https://www.simontingle.com' },
  { type: 'text', text: 'hello tape', expect: 'hello tape' },
  { type: 'wifi', text: 'WIFI:T:WPA;S:TESTNET;P:hunter2;;', expect: 'TESTNET' },
  { type: 'vcard', text: 'BEGIN:VCARD\nVERSION:3.0\nFN:ADA LOVELACE\nEND:VCARD', expect: 'ADA LOVELACE' },
  // Acoustic burst (chirp sync, 64-tone MFSK) played with 1 s of silence around it.
  { type: 'text', key: 'acoustic', mode: 'acoustic_balanced', text: 'hello acoustic', expect: 'hello acoustic' },
  // Near-ultrasonic acoustic burst (18.5-21 kHz).
  { type: 'text', key: 'acoustic_ultra', mode: 'acoustic_ultra_fast', text: 'hello ultra', expect: 'hello ultra' }
];

const failures = [];
function check(cond, msg) {
  if (cond) console.log('  ok   ' + msg);
  else { console.log('  FAIL ' + msg); failures.push(msg); }
}

// Tiny static server for web/, bound to a free port on loopback.
function serve() {
  // Apply the same security headers as the production nginx config.
  const prodHeaders = {};
  for (const m of fs.readFileSync(path.join(srcWebDir, '..', 'deploy', 'nginx.conf'), 'utf8').matchAll(/add_header\s+(\S+)\s+"([^"]*)"/g)) {
    if (m[1] !== 'Cache-Control') prodHeaders[m[1]] = m[2];
  }
  // Fallback until nginx.conf carries the strict CSP.
  const csp = prodHeaders['Content-Security-Policy'];
  if (!csp || /unsafe-inline|unsafe-eval/.test(csp)) prodHeaders['Content-Security-Policy'] = STRICT_CSP;
  const server = http.createServer((req, res) => {
    const urlPath = decodeURIComponent(new URL(req.url, 'http://x').pathname);
    if (urlPath === '/favicon.ico') { res.writeHead(204).end(); return; }
    let file = path.join(webDir, urlPath === '/' ? 'index.html' : urlPath);
    if (!file.startsWith(webDir + path.sep) || !fs.existsSync(file) || fs.statSync(file).isDirectory()) {
      res.writeHead(404).end('not found'); return;
    }
    res.writeHead(200, { ...prodHeaders, 'Content-Type': MIME[path.extname(file)] || 'application/octet-stream' });
    fs.createReadStream(file).pipe(res);
  });
  return new Promise((resolve) => server.listen(0, '127.0.0.1', () => resolve(server)));
}

function generateWavs(dir) {
  const files = {};
  for (const c of CASES) {
    let samples = BS.encodeMessage(c.type, c.text, c.mode || 'turbo', SR);
    if (c.mode) { // silence around the burst so the looped capture has a clean gap
      const padded = new Float32Array(samples.length + 2 * SR);
      padded.set(samples, SR);
      samples = padded;
    }
    const file = path.join(dir, (c.key || c.type) + '.wav');
    fs.writeFileSync(file, BS.toWav(samples, SR));
    files[c.key || c.type] = file;
  }
  return files;
}

// Shared per-page wiring: errors, blocked popups, and no outside network.
async function instrument(context, origin, errors) {
  await context.addInitScript(() => {
    window.__csp = [];
    document.addEventListener('securitypolicyviolation', (e) => window.__csp.push(e.violatedDirective + ' ' + e.blockedURI));
    window.__opened = [];
    window.open = (u) => { window.__opened.push(String(u)); return null; };
  });
  await context.route('**/*', (route) => {
    const u = new URL(route.request().url());
    if (u.origin === origin || u.protocol === 'data:' || u.protocol === 'blob:') route.continue();
    else { errors.push('blocked outside request: ' + u.href); route.abort(); }
  });
}

function attachErrorCollectors(page, errors) {
  page.on('pageerror', (e) => errors.push('pageerror: ' + e.message));
  page.on('console', (m) => { if (m.type() === 'error') errors.push('console: ' + m.text()); });
}

async function cspViolations(page) {
  return page.evaluate(() => window.__csp || []);
}

async function skipBoot(page) {
  await page.click('#boot').catch(() => {});
  await page.waitForFunction(() => document.body.dataset.boot === 'off', null, { timeout: 5000 });
}

async function decodeCase(browser, origin, c, wavFile, shot) {
  console.log(`decode ${c.key || c.type}`);
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 1 });
  await context.grantPermissions(['microphone'], { origin });
  const errors = [];
  await instrument(context, origin, errors);
  const page = await context.newPage();
  attachErrorCollectors(page, errors);
  const dialogs = [];
  page.on('dialog', async (d) => { dialogs.push(d.message()); await d.accept(); });

  await page.goto(origin + '/', { waitUntil: 'load' });
  await skipBoot(page);
  await page.click('#listen-btn');
  await page.waitForFunction(() => document.getElementById('status').textContent === 'LISTENING',
    null, { timeout: 10000 });

  await page.waitForFunction((needle) => document.getElementById('log').textContent.includes(needle),
    c.expect, { timeout: 20000 }).catch(() => {});
  const logText = await page.textContent('#log');
  check(logText.includes(c.expect), `${c.key || c.type}: #log shows "${c.expect}"`);

  if (c.type === 'url') {
    // Clicking the decoded link runs the confirm flow; the accepted dialog reaches the stubbed window.open.
    await page.click('#log a.log-link');
    await page.waitForFunction(() => window.__opened.length > 0, null, { timeout: 5000 }).catch(() => {});
    const opened = await page.evaluate(() => window.__opened);
    check(dialogs.length === 1 && opened.length === 1 && opened[0] === new URL(c.text).href,
      'url: confirm shown once and window.open called with the URL (stubbed)');
  }

  if (shot) {
    fs.mkdirSync(outDir, { recursive: true });
    await page.screenshot({ path: path.join(outDir, 'listening.png'), fullPage: false });
    console.log('  shot ' + path.join(outDir, 'listening.png'));
  }

  const v = await cspViolations(page);
  check(v.length === 0, `${c.key || c.type}: no CSP violations${v.length ? ' -> ' + v.join(' | ') : ''}`);
  check(errors.length === 0, `${c.key || c.type}: no page errors${errors.length ? ' -> ' + errors.join(' | ') : ''}`);
  await context.close();
}

async function encodeSmoke(browser, origin) {
  console.log('encode tab');
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 1 });
  const errors = [];
  await instrument(context, origin, errors);
  const page = await context.newPage();
  attachErrorCollectors(page, errors);
  await page.goto(origin + '/', { waitUntil: 'load' });
  await skipBoot(page);
  await page.click('#tab-encode');
  check(await page.inputValue('#enc-repeats') === 'auto', 'encode: REPEATS defaults to AUTO');
  check(JSON.stringify(await page.$$eval('#enc-repeats option', (o) => o.map((x) => x.value))) === '["auto","1","3","5","8"]',
    'encode: REPEATS offers AUTO, 1, 3, 5, 8');

  // Estimate line: short URL -> AUTO 8 passes; 260-char balanced text -> AUTO 3 passes (9 blocks).
  const estimate = () => page.textContent('#enc-estimate');
  await page.fill('#enc-text', 'https://www.example.com/hi');
  await page.waitForFunction(() => /8 PASSES/.test(document.getElementById('enc-estimate').textContent));
  const urlLine = await estimate();
  check(/^\d+ BYTES · 1 BLOCKS · 8 PASSES · [\d.]+ S PER PASS · [\d.]+ S TOTAL$/.test(urlLine),
    `encode: estimate line for a short URL "${urlLine}"`);
  await page.fill('#enc-text', '');
  check(await estimate() === '', 'encode: estimate line is empty without a message');

  await page.selectOption('#enc-type', 'text');
  await page.selectOption('#enc-mode', 'acoustic_balanced');
  await page.fill('#enc-text', 'The quick brown fox jumps over the lazy dog. '.repeat(6).slice(0, 260));
  await page.waitForFunction(() => /3 PASSES/.test(document.getElementById('enc-estimate').textContent));
  const balLine = await estimate();
  check(/^260 BYTES · 9 BLOCKS · 3 PASSES · [\d.]+ S PER PASS · [\d.]+ S TOTAL$/.test(balLine),
    `encode: estimate line for 260 chars, balanced, AUTO "${balLine}"`);
  await page.selectOption('#enc-repeats', '8');
  await page.waitForFunction(() => /8 PASSES/.test(document.getElementById('enc-estimate').textContent));
  check(/ 8 PASSES /.test(await estimate()), 'encode: estimate follows the REPEATS select');
  await page.selectOption('#enc-repeats', 'auto');
  await page.selectOption('#enc-mode', 'rom');
  await page.waitForFunction(() => !/3 PASSES/.test(document.getElementById('enc-estimate').textContent));
  check(/ 5 PASSES /.test(await estimate()), 'encode: estimate follows the MODE select (rom, AUTO 5 passes)');
  await page.selectOption('#enc-mode', 'acoustic_balanced');
  await page.fill('#enc-text', 'hello tape');
  await page.fill('#enc-text', 'hello tape');
  await page.waitForFunction(() => document.getElementById('enc-count').textContent.startsWith('10 /'));

  await page.click('#enc-play');
  const status = await page.textContent('#status');
  check(status === 'PLAYING', 'encode: PLAY sets status PLAYING');

  const [dl] = await Promise.all([page.waitForEvent('download', { timeout: 10000 }), page.click('#enc-wav')]);
  const dlPath = path.join(fs.mkdtempSync(path.join(os.tmpdir(), 'bs-dl-')), dl.suggestedFilename());
  await dl.saveAs(dlPath);
  const head = fs.readFileSync(dlPath).subarray(0, 4).toString('ascii');
  check(dl.suggestedFilename() === 'baud-spectrum-text.wav' && head === 'RIFF' && fs.statSync(dlPath).size > 44,
    'encode: DOWNLOAD WAV produces a RIFF file');

  const v = await cspViolations(page);
  check(v.length === 0, `encode: no CSP violations${v.length ? ' -> ' + v.join(' | ') : ''}`);
  check(errors.length === 0, `encode: no page errors${errors.length ? ' -> ' + errors.join(' | ') : ''}`);
  await context.close();
}

// Encode mode select: acoustic options appear only when core.js exports them, and the default follows.
async function modeSelectCheck(page) {
  const got = await page.evaluate(() => ({
    values: Array.from(document.querySelectorAll('#enc-mode option')).map((o) => o.value),
    value: document.getElementById('enc-mode').value
  }));
  const modes = BS.MODES || {};
  const acoustic = ['acoustic_fast', 'acoustic_balanced', 'acoustic_robust', 'acoustic_ultra_fast', 'acoustic_ultra_robust'];
  const expectValues = ['rom', 'turbo', 'hyper', 'afsk', 'ultrasonic'].concat(acoustic.filter((m) => m in modes));
  const expectDefault = 'acoustic_balanced' in modes ? 'acoustic_balanced' : 'rom';
  check(JSON.stringify([...got.values].sort()) === JSON.stringify([...expectValues].sort()),
    `mode select: options ${got.values.join(',')} match core.js MODES`);
  check(got.value === expectDefault, `mode select: default is ${expectDefault} (got ${got.value})`);
}

// RECORD MIC: buffer while listening, save the last 20 s as a 16-bit mono WAV, and show diagnostics.
async function recordCase(browser, origin, wavFile) {
  console.log('record mic');
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 1 });
  await context.grantPermissions(['microphone'], { origin });
  const errors = [];
  await instrument(context, origin, errors);
  const page = await context.newPage();
  attachErrorCollectors(page, errors);
  await page.goto(origin + '/', { waitUntil: 'load' });
  await skipBoot(page);
  await modeSelectCheck(page);
  check(await page.isDisabled('#rec-btn'), 'record: RECORD MIC disabled before listening');

  await page.click('#listen-btn');
  await page.waitForFunction(() => document.getElementById('status').textContent === 'LISTENING',
    null, { timeout: 10000 });
  await page.waitForFunction(() => /^DIAG: CTX \d+ HZ/.test(document.getElementById('diag').textContent),
    null, { timeout: 5000 });
  const diag = await page.textContent('#diag');
  const m = /^DIAG: CTX (\d+) HZ \| MIC (\S+(?: HZ)?) \| EC (\S+) \| NS (\S+) \| AGC (\S+)$/.exec(diag);
  check(!!m, `record: diag line populated ("${diag}")`);
  const ctxRate = m ? Number(m[1]) : 0;

  await page.waitForTimeout(3000);
  const [dl] = await Promise.all([page.waitForEvent('download', { timeout: 10000 }), page.click('#rec-btn')]);
  const name = dl.suggestedFilename();
  const dlPath = path.join(fs.mkdtempSync(path.join(os.tmpdir(), 'bs-rec-')), name);
  await dl.saveAs(dlPath);
  const buf = fs.readFileSync(dlPath);
  const riff = buf.subarray(0, 4).toString('ascii') === 'RIFF' && buf.subarray(8, 12).toString('ascii') === 'WAVE';
  const rate = buf.readUInt32LE(24), bits = buf.readUInt16LE(34), chans = buf.readUInt16LE(22);
  const dataBytes = buf.readUInt32LE(40);
  const seconds = dataBytes / (rate * 2);
  check(/^baud-capture-\d{8}-\d{6}\.wav$/.test(name), `record: download named ${name}`);
  check(riff && chans === 1 && bits === 16, 'record: RIFF/WAVE, 16-bit mono');
  check(rate === ctxRate && rate > 0, `record: WAV rate ${rate} matches AudioContext rate ${ctxRate}`);
  check(seconds >= 1.5 && seconds <= 20.05 && buf.length === 44 + dataBytes,
    `record: plausible length ${seconds.toFixed(2)} s (rolling 20 s cap)`);
  const status = await page.textContent('#rec-status');
  check(status.startsWith('SAVED baud-capture-'), 'record: status reports the saved file');

  const v = await cspViolations(page);
  check(v.length === 0, `record: no CSP violations${v.length ? ' -> ' + v.join(' | ') : ''}`);
  check(errors.length === 0, `record: no page errors${errors.length ? ' -> ' + errors.join(' | ') : ''}`);
  await context.close();
}

// Protocol v3: a 2-block ASCII message (50+ bytes, 32-byte blocks) sent as 2 passes over the fake mic.
const BLOCK_TEXT = 'Multi-pass fill-in: two blocks of ASCII text, 2 passes.';
function generateBlockWav(dir) {
  const samples = BS.buildPasses(BS.buildBlocks(BS.encodePayload('text', BLOCK_TEXT), 'text', 'turbo', 99, SR, 2), 2, SR);
  const padded = new Float32Array(samples.length + 2 * SR);
  padded.set(samples, SR);
  const file = path.join(dir, 'blocks.wav');
  fs.writeFileSync(file, BS.toWav(padded, SR));
  return file;
}

async function blockCase(browser, origin, wavFile) {
  console.log('multi-pass blocks');
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 1 });
  await context.grantPermissions(['microphone'], { origin });
  const errors = [];
  await instrument(context, origin, errors);
  const page = await context.newPage();
  attachErrorCollectors(page, errors);
  await page.goto(origin + '/', { waitUntil: 'load' });
  await skipBoot(page);

  check(await page.$('#progress') !== null, 'blocks: #progress element exists under the log header');
  check(await page.inputValue('#budget-select') === '60', 'settings: BUDGET defaults to 60 s');
  await page.click('#tab-settings');
  await page.selectOption('#budget-select', '120');
  check(await page.evaluate(() => localStorage.getItem('baud.budget')) === '120', 'settings: BUDGET stored as baud.budget');
  await page.selectOption('#budget-select', '60');
  await page.click('#tab-listen');

  // Record every text the progress line shows while the message is received.
  await page.evaluate(() => {
    window.__progress = [];
    new MutationObserver(() => window.__progress.push(document.getElementById('progress').textContent))
      .observe(document.getElementById('progress'), { childList: true, characterData: true, subtree: true });
  });

  await page.click('#listen-btn');
  await page.waitForFunction(() => document.getElementById('status').textContent === 'LISTENING', null, { timeout: 10000 });
  await page.waitForFunction(() => document.getElementById('log').textContent.includes('COMPLETE (CRC ok)'),
    null, { timeout: 30000 }).catch(() => {});
  const logText = await page.textContent('#log');
  check(logText.includes('COMPLETE (CRC ok)') && logText.includes(BLOCK_TEXT), 'blocks: #log shows COMPLETE (CRC ok) and the text');
  const seen = await page.evaluate(() => window.__progress);
  check(seen.some((t) => /^pass \d+ \u00b7 \d+\/\d+ bytes \u00b7 /.test(t)), 'blocks: progress line showed "pass k · x/y bytes · text"');
  const cnt = await page.textContent('#log');
  check(cnt.split(BLOCK_TEXT).length - 1 === 1, 'blocks: message logged once across repeat passes');

  const v = await cspViolations(page);
  check(v.length === 0, `blocks: no CSP violations${v.length ? ' -> ' + v.join(' | ') : ''}`);
  check(errors.length === 0, `blocks: no page errors${errors.length ? ' -> ' + errors.join(' | ') : ''}`);
  await context.close();
}

async function main() {
  const server = await serve();
  const origin = `http://127.0.0.1:${server.address().port}`;
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'bs-wav-'));
  const wavs = generateWavs(tmp);
  const html = fs.readFileSync(path.join(webDir, 'index.html'), 'utf8');
  const tags = html.match(/<script\b[^>]*\ssrc=[^>]*>|<link\b[^>]*rel="stylesheet"[^>]*>/g) || [];
  check(tags.length >= 4 && tags.every((t) => /integrity="sha384-[A-Za-z0-9+/=]+"/.test(t) && /crossorigin="anonymous"/.test(t)),
    'served HTML: every script/stylesheet has SRI + crossorigin');
  check(!/\sstyle=|<style\b/i.test(html) && !/<script(?![^>]*(?:\ssrc=|application\/ld\+json))[^>]*>/i.test(html),
    'served HTML: no inline style/script');
  console.log('origin ' + origin + '  wavs in ' + tmp);

  const launchArgs = ['--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream'];
  try {
    for (let i = 0; i < CASES.length; i++) {
      const c = CASES[i];
      const browser = await chromium.launch({
        headless: true,
        args: [...launchArgs, `--use-file-for-fake-audio-capture=${wavs[c.key || c.type]}`]
      });
      try { await decodeCase(browser, origin, c, wavs[c.key || c.type], i === 1); }
      finally { await browser.close(); }
    }
    const blocksWav = generateBlockWav(tmp);
    const blocksBrowser = await chromium.launch({
      headless: true,
      args: [...launchArgs, `--use-file-for-fake-audio-capture=${blocksWav}`]
    });
    try { await blockCase(blocksBrowser, origin, blocksWav); }
    finally { await blocksBrowser.close(); }
    const recBrowser = await chromium.launch({
      headless: true,
      args: [...launchArgs, `--use-file-for-fake-audio-capture=${wavs.text}`]
    });
    try { await recordCase(recBrowser, origin, wavs.text); }
    finally { await recBrowser.close(); }
    const browser = await chromium.launch({ headless: true, args: launchArgs });
    try { await encodeSmoke(browser, origin); }
    finally { await browser.close(); }
  } finally {
    server.close();
  }

  if (failures.length) {
    console.log(`\n${failures.length} check(s) failed`);
    process.exit(1);
  }
  console.log('\nall web checks passed');
}

main().catch((e) => { console.error(e); process.exit(1); });

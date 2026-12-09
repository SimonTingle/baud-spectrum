// SEO, metadata and static-asset checks on the built site (no dependencies).
// Run: node tests_web/test_seo.mjs
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { execFileSync } from 'node:child_process';

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(here, '..');
const out = fs.mkdtempSync(path.join(os.tmpdir(), 'bs-seo-'));
execFileSync(process.execPath, [path.join(root, 'deploy', 'build.mjs'), out], { stdio: 'inherit' });

const HOST = 'https://baud.simontingle.com';
const GITHUB = 'https://github.com/SimonTingle/baud-spectrum';
const failures = [];
function check(cond, msg) {
  if (cond) console.log('  ok   ' + msg);
  else { console.log('  FAIL ' + msg); failures.push(msg); }
}
const read = (f) => fs.readFileSync(path.join(out, f), 'utf8');
const decode = (s) => s.replace(/&amp;/g, '&').replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&quot;/g, '"').replace(/&#39;/g, "'")
  .replace(/\s+/g, ' ').trim();
const strip = (s) => decode(s.replace(/<[^>]+>/g, ' '));
function meta(html, attr, name) {
  const re = new RegExp('<meta\\s+' + attr + '="' + name + '"\\s+content="([^"]*)"', 'i');
  const m = re.exec(html);
  return m ? decode(m[1]) : null;
}
function pngSize(file) {
  const b = fs.readFileSync(path.join(out, file));
  if (b.readUInt32BE(0) !== 0x89504e47) return null;
  return [b.readUInt32BE(16), b.readUInt32BE(20)];
}

const html = read('index.html');

console.log('[head]');
const title = strip((/<title>([\s\S]*?)<\/title>/.exec(html) || [])[1] || '');
check(title.length > 0 && title.length <= 60, `title length ${title.length} <= 60 ("${title}")`);
for (const kw of ['URL', 'tape loader', 'ZX Spectrum', 'modem']) check(title.toLowerCase().includes(kw.toLowerCase()), `title has keyword "${kw}"`);
const desc = meta(html, 'name', 'description') || '';
check(desc.length >= 70 && desc.length <= 155, `meta description length ${desc.length} in 70..155`);
check(/^<html lang="en"/m.test(html), 'html has lang="en"');
check(/<meta name="viewport" content="width=device-width/.test(html), 'viewport meta present');
check(/<meta name="theme-color" content="#[0-9a-f]{6}">/i.test(html), 'theme-color present');
check(/<meta name="color-scheme" content="[^"]+">/.test(html), 'color-scheme present');
check(meta(html, 'name', 'robots') === 'index,follow,max-image-preview:large', 'robots meta is index,follow,max-image-preview:large');
check(meta(html, 'name', 'referrer') === 'no-referrer', 'referrer meta is no-referrer');
const canonical = (/<link rel="canonical" href="([^"]+)">/.exec(html) || [])[1];
check(canonical && canonical.startsWith(HOST + '/'), `canonical is on canonical host (${canonical})`);

console.log('[open graph / twitter]');
for (const p of ['og:title', 'og:description', 'og:url', 'og:image', 'og:image:alt', 'og:image:width', 'og:image:height', 'og:type', 'og:site_name']) {
  check(!!meta(html, 'property', p), `${p} present`);
}
check(meta(html, 'property', 'og:image') === HOST + '/og-image.png', 'og:image is the canonical og-image.png');
check(meta(html, 'property', 'og:image:width') === '1200' && meta(html, 'property', 'og:image:height') === '630', 'og:image is 1200x630 (declared)');
check(meta(html, 'name', 'twitter:card') === 'summary_large_image', 'twitter:card summary_large_image');
check(!!meta(html, 'name', 'twitter:image:alt'), 'twitter:image:alt present');
check(meta(html, 'name', 'twitter:image') === HOST + '/og-image.png', 'twitter:image is canonical og-image.png');
const ogSize = pngSize('og-image.png');
check(ogSize && ogSize[0] === 1200 && ogSize[1] === 630, `og-image.png is 1200x630 (${ogSize})`);
check(fs.statSync(path.join(out, 'og-image.png')).size < 60 * 1024, 'og-image.png under 60 KB');

console.log('[structure]');
const bodyHtml = html.slice(html.indexOf('<body'));
check((bodyHtml.match(/<h1\b/g) || []).length === 1, 'exactly one h1');
check((bodyHtml.match(/<main\b/g) || []).length === 1, 'exactly one main');
check(/<header\b/.test(bodyHtml) && /<nav\b/.test(bodyHtml) && /<footer\b/.test(bodyHtml), 'header, nav and footer elements present');
const h2s = (bodyHtml.match(/<h2\b/g) || []).length;
check(h2s >= 6, `at least 6 h2 headings (${h2s})`);
const landingStart = html.indexOf('<section class="landing"');
check(landingStart > html.indexOf('<main') && landingStart > 0, 'landing content sits outside #app (visible without JS)');
const landing = html.slice(landingStart);
for (const h of ['What it is', 'How it works', 'Modes', 'Privacy', 'Open source', 'FAQ']) {
  check(new RegExp('<h2[^>]*>' + h + '</h2>').test(landing), `landing has h2 "${h}"`);
}
check(/<noscript>[\s\S]*JavaScript[\s\S]*<\/noscript>/.test(html), 'noscript message present');
check(/<noscript><link rel="stylesheet" href="nojs\.css/.test(html) && /#boot/.test(read('nojs.css')), 'no-JS stylesheet hides the boot overlay');

console.log('[app ids still exist]');
const appJs = read('app.js');
const ids = new Set();
for (const m of appJs.matchAll(/\$\('([^']+)'\)|getElementById\('([^']+)'\)/g)) ids.add(m[1] || m[2]);
const missing = [...ids].filter((id) => !new RegExp('\\sid="' + id + '"').test(html));
check(ids.size > 10 && missing.length === 0, `every id app.js uses exists in index.html (${ids.size} checked${missing.length ? ', missing: ' + missing.join(',') : ''})`);

console.log('[FAQ and JSON-LD]');
const faqSection = (/<section id="faq"[\s\S]*?<\/section>/.exec(html) || [''])[0];
const visibleQA = [...faqSection.matchAll(/<h3[^>]*>([\s\S]*?)<\/h3>\s*<p>([\s\S]*?)<\/p>/g)].map((m) => [strip(m[1]), strip(m[2])]);
check(visibleQA.length >= 6 && visibleQA.length <= 8, `visible FAQ has 6..8 questions (${visibleQA.length})`);
const ldMatch = /<script type="application\/ld\+json">([\s\S]*?)<\/script>/.exec(html);
let ld = null;
try { ld = JSON.parse(ldMatch[1]); check(true, 'JSON-LD parses'); } catch (e) { check(false, 'JSON-LD parses: ' + e.message); }
const graph = ld && ld['@graph'] || [];
const webApp = graph.find((n) => n['@type'] === 'WebApplication');
const faq = graph.find((n) => n['@type'] === 'FAQPage');
check(!!webApp, 'WebApplication node present');
check(webApp && webApp.name === 'Baud Spectrum' && webApp.url === HOST + '/', 'WebApplication name and url');
check(webApp && webApp.applicationCategory === 'UtilitiesApplication' && webApp.operatingSystem === 'Any', 'WebApplication category and OS');
check(webApp && String(webApp.offers && webApp.offers.price) === '0' && webApp.isAccessibleForFree === true, 'WebApplication is free');
check(webApp && Array.isArray(webApp.featureList) && webApp.featureList.length >= 3, 'WebApplication featureList');
check(!!faq, 'FAQPage node present');
const ldQA = faq ? faq.mainEntity.map((q) => [decode(q.name), decode(q.acceptedAnswer.text)]) : [];
check(ldQA.length === visibleQA.length, `FAQPage question count (${ldQA.length}) equals visible FAQ count (${visibleQA.length})`);
check(JSON.stringify(ldQA) === JSON.stringify(visibleQA), 'FAQPage questions and answers match the visible FAQ exactly');

console.log('[robots, sitemap, security.txt, manifest]');
const robots = read('robots.txt');
check(/^Sitemap: https:\/\/baud\.simontingle\.com\/sitemap\.xml$/m.test(robots), 'robots.txt has Sitemap line on canonical host');
check(!/^Disallow:\s*\S/mi.test(robots), 'robots.txt disallows nothing');
const uaBlocks = robots.split(/^User-agent:/m).slice(1);
check(uaBlocks.length >= 10 && uaBlocks.every((b) => /^\s*\S+\s*\n[\s\S]*Allow: \//m.test(b)), `every robots User-agent block allows / (${uaBlocks.length} blocks)`);
for (const bot of ['GPTBot', 'ClaudeBot', 'Google-Extended', 'PerplexityBot', 'Bingbot']) check(robots.includes('User-agent: ' + bot), `robots names ${bot}`);
const sitemap = read('sitemap.xml');
const locs = [...sitemap.matchAll(/<loc>([^<]+)<\/loc>/g)].map((m) => m[1]);
check(locs.length === 1 && locs[0] === HOST + '/', 'sitemap has the single canonical URL');
const lastmod = (/<lastmod>([^<]+)<\/lastmod>/.exec(sitemap) || [])[1];
check(/^\d{4}-\d{2}-\d{2}$/.test(lastmod || '') && !Number.isNaN(Date.parse(lastmod)), `sitemap lastmod is a W3C date (${lastmod})`);
check(/<urlset xmlns="http:\/\/www\.sitemaps\.org\/schemas\/sitemap\/0\.9">/.test(sitemap), 'sitemap namespace correct');
const sec = read('.well-known/security.txt');
const expires = (/^Expires:\s*(\S+)/m.exec(sec) || [])[1];
check(expires && !Number.isNaN(Date.parse(expires)) && Date.parse(expires) > Date.now(), `security.txt Expires is in the future (${expires})`);
check(/^Contact: https:\/\/github\.com\/SimonTingle\/baud-spectrum\/security\/advisories\/new$/m.test(sec), 'security.txt Contact is the advisory page');
check(/^Canonical: https:\/\/baud\.simontingle\.com\/\.well-known\/security\.txt$/m.test(sec), 'security.txt Canonical on canonical host');
check(/^Preferred-Languages: en$/m.test(sec), 'security.txt Preferred-Languages');
const manifest = JSON.parse(read('manifest.webmanifest'));
check(manifest.name && manifest.short_name && manifest.short_name.length <= 12, 'manifest has name and short_name <= 12');
check(manifest.display === 'standalone' && /^#[0-9a-f]{6}$/i.test(manifest.background_color) && /^#[0-9a-f]{6}$/i.test(manifest.theme_color), 'manifest display and colours');
for (const ic of manifest.icons) {
  const f = ic.src.replace(/^\//, '');
  const size = ic.sizes === 'any' ? null : ic.sizes.split('x').map(Number);
  if (f.endsWith('.png') && size) {
    const s = pngSize(f);
    check(s && s[0] === size[0] && s[1] === size[1], `manifest icon ${f} is ${ic.sizes}`);
  } else check(fs.existsSync(path.join(out, f)), `manifest icon ${f} exists`);
}
const ico = fs.readFileSync(path.join(out, 'favicon.ico'));
check(ico.readUInt16LE(0) === 0 && ico.readUInt16LE(2) === 1 && ico.readUInt16LE(4) >= 1, 'favicon.ico is a valid ICO');
check(pngSize('apple-touch-icon.png')?.join('x') === '180x180', 'apple-touch-icon is 180x180');
check(/<svg\b[^>]*viewBox/.test(read('favicon.svg')), 'favicon.svg is an SVG with a viewBox');

console.log('[linked assets]');
const refs = new Set();
for (const m of html.matchAll(/\s(?:href|src)="([^"]+)"/g)) refs.add(m[1]);
for (const r of refs) {
  if (/^(https?:|#|mailto:)/.test(r) || r === '') continue;
  const f = r.split(/[?#]/)[0].replace(/^\.?\//, '');
  check(fs.existsSync(path.join(out, f)), `linked asset exists: ${f}`);
}
check(refs.size > 0, `checked ${refs.size} local references`);
check(fs.existsSync(path.join(out, 'icon-192.png')) && fs.existsSync(path.join(out, 'icon-512.png')), 'icon-192 and icon-512 shipped');

console.log('[policy: no inline style or script, no third-party requests]');
check(!/\sstyle="/i.test(html) && !/<style\b/i.test(html), 'no inline style attribute or <style> element');
const scripts = [...html.matchAll(/<script\b([^>]*)>/gi)].map((m) => m[1]);
check(scripts.every((a) => /\ssrc="/.test(a) || /type="application\/ld\+json"/.test(a)), 'every script is external or a JSON-LD data block');
const allowedPrefix = [HOST + '/', GITHUB, 'https://schema.org'];
const scanned = html.replace(/placeholder="[^"]*"/g, ''); // placeholder text is not a request
const urls = [...scanned.matchAll(/https?:\/\/[^\s"'<>)]+/g)].map((m) => m[0]);
const bad = urls.filter((u) => !allowedPrefix.some((p) => u === p || u.startsWith(p)));
check(bad.length === 0, `index.html links only to canonical host, GitHub and schema.org namespace${bad.length ? ' (bad: ' + bad.join(' ') + ')' : ''}`);
const cssExt = /(url\(\s*['"]?https?:|@import)/.test(read('style.css'));
check(!cssExt, 'style.css has no external URLs or @import');
const badNet = [...html.matchAll(/\s(?:src|href)="(https?:\/\/[^"]+)"/g)].map((m) => m[1]).filter((u) => !u.startsWith(HOST + '/') && u !== GITHUB);
check(badNet.length === 0, 'no external src or href other than GitHub and canonical host');
check(!/<iframe|<img\b[^>]*src="https?:/i.test(html), 'no iframes or remote images');

fs.rmSync(out, { recursive: true, force: true });
console.log(failures.length ? `\n${failures.length} check(s) failed` : '\nall SEO checks passed');
process.exit(failures.length ? 1 : 0);

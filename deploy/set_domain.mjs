// Usage: node deploy/set_domain.mjs <host>        e.g. node deploy/set_domain.mjs baud.example.org
// Rewrites the canonical host everywhere in web/ (canonical, OG/Twitter URLs, JSON-LD, robots.txt,
// sitemap.xml, security.txt). The current host is read from the canonical link in web/index.html,
// so the script can be run again for the next domain. Run it once per domain change.
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const TEXT_EXT = /\.(html|txt|xml|webmanifest|css|js|mjs)$/;
const web = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', 'web');

const host = (process.argv[2] || '').trim().replace(/^https?:\/\//i, '').replace(/\/+$/, '');
if (!/^(?=.{1,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$/.test(host)) {
  console.error('usage: node deploy/set_domain.mjs <host>   (plain hostname, e.g. baud.example.org)');
  process.exit(2);
}

const canonical = /<link rel="canonical" href="https:\/\/([^/"]+)\/">/.exec(fs.readFileSync(path.join(web, 'index.html'), 'utf8'));
if (!canonical) { console.error('web/index.html has no canonical link to read the current host from'); process.exit(1); }
const current = canonical[1];
if (current === host) { console.log('canonical host is already ' + host + '; nothing to change'); process.exit(0); }

const changed = [];
function walk(dir) {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const p = path.join(dir, entry.name);
    if (entry.isDirectory()) { walk(p); continue; }
    if (!TEXT_EXT.test(entry.name)) continue;
    const before = fs.readFileSync(p, 'utf8');
    if (!before.includes(current)) continue;
    fs.writeFileSync(p, before.split(current).join(host));
    changed.push(path.relative(web, p));
  }
}
walk(web);
console.log('canonical host ' + current + ' -> ' + host + ' in:\n  ' + changed.join('\n  '));

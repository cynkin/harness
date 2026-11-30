import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { mkdtempSync, readFileSync, readdirSync, statSync, writeFileSync, existsSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { tmpdir } from 'node:os';
import { fileURLToPath } from 'node:url';
import { build } from '../build-web.mjs';

const here = dirname(fileURLToPath(import.meta.url));
const ui = join(here, '..', '..', 'cuse', 'app', 'ui');

function digest(dir, base = dir, out = {}) {
  for (const n of readdirSync(dir)) {
    const p = join(dir, n);
    if (statSync(p).isDirectory()) digest(p, base, out);
    else out[p.slice(base.length)] = createHash('sha256').update(readFileSync(p)).digest('hex');
  }
  return out;
}

test('the build adds the bootstrap before the app, copies the extras, and leaves the desktop files alone', () => {
  const before = digest(ui);
  const out = join(mkdtempSync(join(tmpdir(), 'cuse-www-')), 'www');
  build({ out });
  assert.deepEqual(digest(ui), before);
  const html = readFileSync(join(out, 'index.html'), 'utf8');
  assert.ok(html.includes('<link rel="stylesheet" href="phone/phone.css">'));
  assert.ok(html.includes('<script type="module" src="phone/phone.js"></script>'));
  assert.ok(!html.includes('src="app.js"'));
  assert.ok(html.indexOf('phone/phone.js') < html.indexOf('</head>'));
  assert.ok(html.includes('viewport-fit=cover'));
  for (const f of ['phone/phone.js', 'phone/pairing.js', 'phone/password-sheet.js', 'phone/phone.css', 'transport.js', 'app.js', 'api.js', 'views/pane.js', 'vendor/noble-ciphers/salsa.js']) assert.ok(existsSync(join(out, f)), f);
  // every file but index.html is byte for byte the desktop's
  const after = digest(out);
  for (const [f, d] of Object.entries(before)) if (!f.endsWith('index.html')) assert.equal(after[f], d, f);
});

test('a second build starts from nothing', () => {
  const out = join(mkdtempSync(join(tmpdir(), 'cuse-www-')), 'www');
  build({ out });
  writeFileSync(join(out, 'stale.txt'), 'x');
  build({ out });
  assert.ok(!existsSync(join(out, 'stale.txt')));
});

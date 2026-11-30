// Builds the phone app's web part: phone/www.
//
//   node phone/build-web.mjs [outDir]
//
// 1. Deletes phone/www (or outDir) and copies cuse/app/ui into it, so the phone runs the desktop UI.
// 2. Copies phone/web-extra (phone.js, pairing.js, password-sheet.js, phone.css) into www/phone/.
// 3. Edits www/index.html only: adds the phone stylesheet after app.css, and replaces the app's own
//    `<script type="module" src="app.js">` with the bootstrap `phone/phone.js`, which sets
//    globalThis.CUSE_TRANSPORT when the phone is paired (else shows the pairing screen first) and
//    then imports ../app.js itself; a Content-Security-Policy meta goes first in the head, and the desktop's
//    inline onclick handlers (the window buttons, hidden on the phone) are dropped because the policy refuses them; the viewport gets viewport-fit=cover for the safe-area insets. The desktop sources are never modified.
// No network and no dependencies. Exports build() for the tests.
import { cpSync, existsSync, mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const APP_TAG = /<script type="module" src="app\.js"><\/script>/;
// What the phone's page may load and connect to. Inline styles stay (the UI sets style attributes);
// inline scripts, eval and inline event handlers do not.
export const CSP = [
  "default-src 'self'", "script-src 'self'", "style-src 'self' 'unsafe-inline'", "img-src 'self' data: blob:",
  "connect-src 'self' https: wss: ws://127.0.0.1:* ws://localhost:* ws://10.0.2.2:*",
  "frame-src 'self' blob: about:", "object-src 'none'", "base-uri 'none'",
].join('; ');
const CSS_TAG = /(<link rel="stylesheet" href="app\.css">)/;

export function build({ ui = resolve(here, '..', 'cuse', 'app', 'ui'), extra = join(here, 'web-extra'), out = join(here, 'www') } = {}) {
  if (!existsSync(join(ui, 'index.html'))) throw new Error(`no desktop UI at ${ui}`);
  rmSync(out, { recursive: true, force: true });
  cpSync(ui, out, { recursive: true });
  mkdirSync(join(out, 'phone'), { recursive: true });
  cpSync(extra, join(out, 'phone'), { recursive: true });
  const file = join(out, 'index.html');
  let html = readFileSync(file, 'utf8');
  if (!/<meta charset="utf-8">/i.test(html)) throw new Error('index.html no longer has <meta charset="utf-8">, where the phone build puts the Content-Security-Policy');
  if (!APP_TAG.test(html) || !CSS_TAG.test(html)) throw new Error('index.html no longer has the app.js script tag or app.css link the phone build edits');
  html = html.replace(/(<meta charset="utf-8">)/i, `$1
<meta http-equiv="Content-Security-Policy" content="${CSP}">`)
    .replace(/ on[a-z]+="[^"]*"/g, '')
    .replace(CSS_TAG, '$1\n<link rel="stylesheet" href="phone/phone.css">')
    .replace('content="width=device-width, initial-scale=1"', 'content="width=device-width, initial-scale=1, viewport-fit=cover"')
    .replace(APP_TAG, '<script type="module" src="phone/phone.js"></script>');
  writeFileSync(file, html);
  return out;
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const out = build(process.argv[2] ? { out: resolve(process.argv[2]) } : {});
  console.log(`phone web part built in ${out}`);
}

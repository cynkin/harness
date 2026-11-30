// A page the agent published (tools/artifacts.py): a card in the thread, and a viewer that shows the
// page in a sandboxed frame. The frame has no allow-same-origin, so the page cannot reach the app
// or its token; the server's CSP (no network) travels in a meta tag because srcdoc has no headers.
import { h, button } from '../dom.js';
import { post, enc, fetchStream } from '../api.js';
import { toast } from '../app.js';
import { sheet } from './sheets.js';

const CSP = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; script-src 'unsafe-inline'";
const PHONE_CSP = "default-src 'none'; style-src 'unsafe-inline'; img-src data:";

// The page is HTML, not JSON, so it is fetched raw (fetchStream carries the token, or the phone's relay).
async function pageText(sid, name) {
  const res = await fetchStream(`/api/artifacts/${enc(sid)}/${enc(name)}`);
  if (!res.ok) throw new Error('The page could not be loaded.');
  return res.text();
}

export function openArtifact(sid, ev) {
  const name = ev.name || String(ev.path || '').split(/[\/]/).pop();
  // On the phone (the app's html has class "phone") a page is shown without scripts: sandbox="" and
  // <meta refresh> / <base> removed first (phone/web-extra/safe-page.js). The desktop is unchanged.
  const phone = document.documentElement.classList.contains('phone');
  const frame = h('iframe', { class: 'artifact-frame', sandbox: phone ? '' : 'allow-scripts', title: ev.title || name,
    style: 'width:100%;height:70vh;border:0;background:#fff' });
  const note = h('p', { class: 'muted' }, 'Loading…');
  const after = phone ? h('p', { class: 'muted phone-note' }, 'Shown without scripts on the phone') : null;
  sheet({ title: ev.title || name, wide: true, body: h('div', { class: 'sheet-body' }, note, frame, after) });
  pageText(sid, name).then((html) => {
    if (phone) {
      const clean = globalThis.cusePhoneSafeHtml;
      if (typeof clean !== 'function') throw new Error('The page cannot be shown safely on this phone.');
      html = clean(html);
    }
    note.hidden = true;
    frame.srcdoc = `<meta http-equiv="Content-Security-Policy" content="${phone ? PHONE_CSP : CSP}">` + html;
  }).catch((e) => { note.textContent = e.message; });
}

export function artifactCard(sid, ev) {
  return h('article', { class: 'msg agent artifact-card', 'aria-label': `Page: ${ev.title || ''}` },
    h('div', { class: 'msg-who' }, 'cuse', h('span', { class: 'now-lead' }, 'Published a page')),
    h('p', null, h('strong', null, ev.title || ev.name || 'Page'), h('span', { class: 'muted mono small' }, ` ${ev.name || ''}`)),
    h('div', { class: 'row' },
      button('Open', () => openArtifact(sid, ev), { kind: 'small', icon: 'file' }),
      button('Show in Explorer', () => post('/api/reveal', { path: String(ev.path || '').replace(/[\/][^\/]*$/, '') })
        .catch((e) => toast(e.message, 'error')), { kind: 'quiet small', icon: 'folder' })));
}

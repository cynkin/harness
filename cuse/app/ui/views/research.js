// The research pane (docs/designs/research-pane.md): the live browser with tabs and an address bar,
// and what the run and the person searched, crawled and scraped, built from the session's record
// (GET /api/sessions/<id>/research). The person can browse, search and crawl here too: with no run
// going, or after Take over (the run pauses; Hand back tells it what changed).
import { h, clear, button, clip, duration, clockTime, copyText, isLive } from '../dom.js';
import { icon } from '../icons.js';
import { state, on, run as runOf, currentSession, load, save } from '../store.js';
import { get, post, enc } from '../api.js';
import { toast } from '../app.js';
import { watchFrames, drawFrame, bindInput } from './pane.js';
import { browserKeyName } from '../ui/keys.js';

const VIEWS = [
  ['browser', 'Browser', 'globe'],
  ['search', 'Search', 'search'],
  ['crawl', 'Crawl', 'crawl'],
  ['data', 'Data', 'table'],
  ['sources', 'Sources', 'link'],
];
const COUNT = { search: 'searches', crawl: 'crawls', data: 'datasets', sources: 'sources' };
const TOOLS = /^(web_|browser_)/;
const offers = new Map();          // sid -> the last digest's offer (the composer's "Continue from" chip)
const listeners = new Set();

/** The composer's chip: "Continue from <host>" when the person used the pane since the last run. */
export function offerChip() {
  let off = false, sid = null;
  const label = h('span');
  const el = h('button', { class: 'rs-offer', type: 'button', hidden: true, 'aria-pressed': 'true',
    title: 'Tell the next run what you did in the research pane. It may continue from there; it is not bound to it.',
    onclick: () => { off = !off; draw(); } }, icon('research'), label);
  function draw() {
    const s = state.current;
    if (s !== sid) { sid = s; off = false; }
    const o = s ? offers.get(s) : null;
    const live = s && isLive(runOf(s).status || currentSession()?.status);
    el.hidden = !o || !!live;
    if (!o) return;
    label.textContent = o.host ? `Continue from ${o.host}` : `Continue from your ${o.searches ? 'searches' : 'research'}`;
    el.classList.toggle('on', !off);
    el.setAttribute('aria-pressed', String(!off));
  }
  listeners.add(draw);
  on(['current', 'runstatus', 'sessions'], draw);
  draw();
  return { el, wanted: () => !el.hidden && !off };
}

function host(u) { try { return new URL(u).host.replace(/^www\./, ''); } catch { return String(u || ''); } }
function where(u) {
  try { const x = new URL(u); return { host: x.host.replace(/^www\./, ''), path: (x.pathname + x.search).replace(/^\/$/, '') }; }
  catch { return { host: String(u || ''), path: '' }; }
}
/** A short name for a page in a narrow column: its last two path parts, or its host. */
function tail(u) {
  const w = where(u);
  const parts = w.path.split('?')[0].split('/').filter(Boolean).filter((x) => !/^index\.html?$/i.test(x));
  return clip(parts.slice(-2).join('/') || w.host, 30);
}
const num = (n) => h('span', { class: 'num' }, Number(n || 0).toLocaleString());
const by = (who) => h('span', { class: `rs-by ${who === 'person' ? 'you' : ''}` }, who === 'person' ? 'You' : 'cuse');
const plural = (n, one, many = `${one}s`) => `${Number(n || 0).toLocaleString()} ${n === 1 ? one : many}`;
const looksLikeUrl = (t) => /^https?:\/\//i.test(t) || (/^[\w-]+(\.[\w-]+)+(:\d+)?(\/\S*)?$/.test(t) && !/\s/.test(t));
const toUrl = (t) => (/^https?:\/\//i.test(t) ? t : `https://${t}`);

export function createResearch(sid) {
  let view = load('cuse.research.view', 'browser');
  let data = null, info = null, loading = false, again = false, timer = null, frames = null, error = '';
  const open = new Set();          // crawl ids whose queue is open
  let pick = null;                 // the dataset shown
  let drawn = null;                // the view drawn last

  const tabs = h('div', { class: 'rs-views', role: 'tablist', 'aria-label': 'Research views' });
  const body = h('div', { class: 'rs-body' });
  const root = h('div', { class: 'rs' }, tabs, body);

  // -- the browser's parts, built once so the canvas keeps its picture across redraws
  const canvas = h('canvas', { class: 'rs-canvas', tabindex: '-1', 'aria-label': 'The browser page' });
  const address = h('input', { class: 'rs-address', type: 'text', spellcheck: 'false', autocomplete: 'off',
    'aria-label': 'Address or search', placeholder: 'Search or enter an address' });
  address.addEventListener('keydown', (ev) => { if (ev.key === 'Enter') { ev.preventDefault(); go(address.value.trim()); } });
  address.addEventListener('focus', () => address.select());
  bindInput(canvas, (e) => send(e), () => !!info?.input);
  let painted = false;

  function setView(v) {
    view = v; save('cuse.research.view', v);
    draw();
    if (v === 'browser') startFrames(); else stopFrames();
  }

  async function refresh(now = false) {
    clearTimeout(timer);
    if (!now) { timer = setTimeout(() => refresh(true), 300); return; }
    if (loading) { again = true; return; }
    loading = true;
    try {
      const [d, p] = await Promise.all([get(`/api/sessions/${enc(sid)}/research`), get(`/api/sessions/${enc(sid)}/pane`).catch(() => null)]);
      data = d; info = p; error = '';
      if (d.offer) offers.set(sid, d.offer); else offers.delete(sid);
      listeners.forEach((f) => f());
    } catch (e) { error = e.message || 'The research record could not be read.'; }
    loading = false;
    draw();
    if (view === 'browser') startFrames();
    if (again) { again = false; refresh(); }
  }

  async function pollPane() {
    if (view !== 'browser' || !root.isConnected) return;
    try {
      const p = await get(`/api/sessions/${enc(sid)}/pane`);
      const changed = JSON.stringify(p) !== JSON.stringify(info);
      info = p;
      if (changed) { drawChrome(); startFrames(); }
    } catch { /* the next poll tries again */ }
  }
  const poll = setInterval(pollPane, 1000);

  function startFrames() {
    if (frames || !info?.available || !root.isConnected) return;
    // The same stream as the Screen module and the capsule's thumbnail (app-v4.md 6a): one request.
    frames = watchFrames(sid, {
      frame: (f) => { drawFrame(canvas, f); if (!painted) { painted = true; drawStage(); } },
      end: () => { frames = null; painted = false; },
    });
  }
  function stopFrames() { if (frames) { frames(); frames = null; } }

  async function send(e) {
    try { await post(`/api/sessions/${enc(sid)}/pane/input`, e); } catch (err) { toast(err.message, 'error'); }
  }
  async function act(path, body2 = {}, after) {
    try { const r = await post(`/api/sessions/${enc(sid)}${path}`, body2); after?.(r); refresh(true); return r; }
    catch (e) { toast(e.message, 'error'); return null; }
  }

  // -- what the person can do now
  const running = () => !!info?.running || isLive(runOf(sid).status);
  const mine = () => !!data?.person;             // no run going, or taken over
  const canBrowse = () => !!info?.input;

  async function go(text) {
    if (!text) return;
    if (!looksLikeUrl(text)) { return search(text); }
    const url = toUrl(text);
    if (info?.available && canBrowse()) return send({ kind: 'navigate', url });
    if (!running()) return act('/pane/open', { url });
    toast('Take over first: the run has the browser.');
  }
  async function search(query) {
    if (!query) return;
    if (!mine()) { toast('Take over first: the run is using the web now.'); return; }
    const r = await act('/research/search', { query });
    if (r) setView('search');
  }
  async function openResult(url) {
    if (info?.available && canBrowse()) { await send({ kind: 'navigate', url }); setView('browser'); return; }
    if (!running()) { await act('/pane/open', { url }); setView('browser'); return; }
    toast('Take over first: the run has the browser.');
  }
  async function crawlFrom(url, extra = {}) {
    if (!mine()) { toast('Take over first: the run is using the web now.'); return; }
    const r = await act('/research/crawl', { url, ...extra });
    if (r) { toast(`Crawling ${host(url)}: at most ${r.max_pages} pages, depth ${r.depth}.`); setView('crawl'); }
  }

  // -- drawing

  function draw() {
    if (!root.isConnected && !body.firstChild) { /* first draw */ }
    clear(tabs, VIEWS.map(([id, label, ic]) => {
      const n = id === 'browser' ? null : data?.counts?.[COUNT[id]];
      return h('button', { class: `rs-view${view === id ? ' on' : ''}`, type: 'button', role: 'tab', 'aria-selected': String(view === id),
        onclick: () => setView(id) }, icon(ic), h('span', null, label), n ? h('span', { class: 'rs-n num' }, String(n)) : null);
    }));
    if (error && !data) { clear(body, h('div', { class: 'rs-empty' }, h('p', null, error), button('Try again', () => refresh(true), { kind: 'small' }))); return; }
    if (!data) { clear(body, h('div', { class: 'rs-empty muted' }, 'Reading the record…')); return; }
    const same = drawn === view;
    drawn = view;
    const top = same ? body.scrollTop : 0, inner = same ? [...body.querySelectorAll('.rs-table-wrap')].map((x) => [x.scrollTop, x.scrollLeft]) : [];
    if (view === 'browser') drawBrowser();
    else if (view === 'search') drawSearch();
    else if (view === 'crawl') drawCrawl();
    else if (view === 'data') drawData();
    else drawSources();
    // A redraw (a crawl's next page) keeps where the person had scrolled to.
    body.scrollTop = top;
    body.querySelectorAll('.rs-table-wrap').forEach((x, i) => { if (inner[i]) [x.scrollTop, x.scrollLeft] = inner[i]; });
  }

  // ---- Browser
  const chrome = h('div', { class: 'rs-chrome' });
  const stage = h('div', { class: 'rs-stage' });
  const history = h('div', { class: 'rs-history' });
  function drawBrowser() {
    if (body.firstChild !== chrome) clear(body, chrome, stage, history);
    drawChrome(); drawStage(); drawHistory();
  }
  function drawChrome() {
    if (view !== 'browser') return;
    const p = info || {};
    const can = canBrowse();
    if (document.activeElement !== address) address.value = p.url && !p.url.startsWith('about:') ? p.url : '';
    address.disabled = false;
    const strip = (p.tabs || []).map((t) => h('div', { class: `rs-tab${t.active ? ' on' : ''}`, role: 'presentation' },
      h('button', { class: 'rs-tab-main', type: 'button', title: `${t.title || 'New tab'}\n${t.url}`, disabled: !can && !t.active,
        onclick: () => can && !t.active && send({ kind: 'tab', action: 'switch', id: t.id }) },
        h('span', { class: `rs-fav${t.run ? ' run' : ''}` }, (host(t.url)[0] || '·').toUpperCase()),
        h('span', { class: 'rs-tab-title' }, t.title || (t.url.startsWith('about:') ? 'New tab' : host(t.url))),
        t.run ? h('span', { class: 'rs-tab-run', title: 'The run works in this tab' }, 'cuse') : null),
      can && (p.tabs || []).length > 1 ? h('button', { class: 'rs-tab-x', type: 'button', 'aria-label': `Close ${t.title || 'tab'}`,
        onclick: () => send({ kind: 'tab', action: 'close', id: t.id }) }, icon('x')) : null));
    const nav = (ic, label, action) => h('button', { class: 'rs-nav', type: 'button', 'aria-label': label, title: label, disabled: !can,
      onclick: () => send({ kind: 'history', action }) }, icon(ic));
    let control;
    if (p.mode === 'run') control = p.taken
      ? button('Hand back', () => act('/pane/give'), { kind: 'small rs-give' })
      : button('Take over', () => act('/pane/take', {}, () => canvas.focus({ preventScroll: true })), { kind: 'small primary', title: `Take over (${browserKeyName()})` });
    else if (p.mode === 'own') control = button('Close browser', () => act('/pane/close'), { kind: 'small' });
    else if (!running()) control = button('Open browser', () => act('/pane/open', { url: address.value.trim() && looksLikeUrl(address.value.trim()) ? toUrl(address.value.trim()) : '' }), { kind: 'small primary' });
    const who = p.mode === 'run' ? (p.taken ? ['taken', 'You have the browser. The run waits until you hand it back.'] : ['run', 'cuse has the browser. Take over to use it yourself.'])
      : p.mode === 'own' ? ['own', 'Your isolated browser: a throwaway profile, deleted when you close it.']
        : running() ? ['none', 'This run reads the web without a browser shown here.'] : ['none', 'No browser is open.'];
    clear(chrome,
      (p.tabs || []).length ? h('div', { class: 'rs-tabstrip', role: 'tablist', 'aria-label': 'Browser tabs' }, strip,
        can ? h('button', { class: 'rs-tab-new', type: 'button', 'aria-label': 'New tab', title: 'New tab', onclick: () => send({ kind: 'tab', action: 'new' }) }, icon('plus')) : null) : null,
      h('div', { class: 'rs-bar' }, nav('arrowLeft', 'Back', 'back'), nav('arrowRight', 'Forward', 'forward'), nav('retry', 'Reload', 'reload'),
        h('div', { class: 'rs-address-box' }, icon(p.url?.startsWith('https:') ? 'shield' : 'globe'), address), control),
      h('div', { class: `rs-who ${who[0]}`, 'aria-live': 'polite' }, h('span', { class: 'rs-who-dot' }), who[1]));
  }
  function drawStage() {
    if (view !== 'browser') return;
    const p = info || {};
    stage.classList.toggle('taken', !!p.taken);
    stage.classList.toggle('rs-can', canBrowse());
    if (p.available) {
      clear(stage, canvas, painted ? null : h('div', { class: 'rs-wait' }, 'Waiting for the page…'));
      return;
    }
    const visits = data?.visits || [];
    clear(stage, h('div', { class: 'rs-blank' },
      h('div', { class: 'rs-blank-icon' }, icon('globe')),
      running()
        ? [h('p', { class: 'rs-blank-title' }, 'No browser to show'), h('p', { class: 'muted' }, 'This run reads pages with the reader or works in your own Chrome window. What it reads is under Search, Crawl and Sources.')]
        : [h('p', { class: 'rs-blank-title' }, 'Browse here'),
          h('p', { class: 'muted' }, 'Open an isolated browser in this pane: a throwaway profile with none of your sign-ins, deleted when you close it. Type an address or a search above. Your next request can continue from where you leave it.'),
          h('div', { class: 'rs-blank-acts' }, button('Open browser', () => act('/pane/open', { url: visits.length ? visits[visits.length - 1].url : '' }), { kind: 'primary', icon: 'globe' }),
            visits.length ? h('span', { class: 'muted small' }, `at ${host(visits[visits.length - 1].url)}`) : null)]));
  }
  function drawHistory() {
    const visits = (data?.visits || []).slice().reverse();
    if (!visits.length) { clear(history); return; }
    clear(history, h('h3', { class: 'rs-h' }, 'Pages opened in a browser', h('span', { class: 'rs-h-n num' }, String(visits.length))),
      h('ol', { class: 'rs-list' }, visits.slice(0, 30).map((v) => { const w = where(v.url); return h('li', { class: 'rs-row' },
        h('span', { class: 'rs-time num' }, clockTime(v.t)), by(v.by),
        h('div', { class: 'rs-row-main' }, h('span', { class: 'rs-title' }, v.title || w.host), h('span', { class: 'rs-url' }, h('b', null, w.host), clip(w.path, 80))),
        h('button', { class: 'rs-mini', type: 'button', title: 'Open here', 'aria-label': `Open ${v.url}`, onclick: () => openResult(v.url) }, icon('external'))); })));
  }

  // ---- Search
  // The field and the crawl form are built once and stay in the page across redraws (a crawl's
  // progress redraws the pane every page), so what the person is typing is never lost.
  const sField = h('input', { class: 'rs-field', type: 'search', 'aria-label': 'Search the web' });
  sField.addEventListener('keydown', (ev) => { if (ev.key === 'Enter') { ev.preventDefault(); search(sField.value.trim()); } });
  const sButton = button('Search', () => search(sField.value.trim()), { kind: 'small' });
  const sTool = h('div', { class: 'rs-tool' }, h('div', { class: 'rs-field-box' }, icon('search'), sField), sButton);
  const sList = h('div', { class: 'rs-stack' });
  function drawSearch() {
    if (body.firstChild !== sTool) clear(body, sTool, sList);
    sField.disabled = sButton.disabled = !mine();
    sField.placeholder = mine() ? 'Search the web' : 'Take over to search yourself';
    const list = data.searches;
    clear(sList,
      list.length ? null : empty('search', 'No searches yet', 'The queries the run sends to web_search, and yours, show here with their results. Each result is marked once a page is read.'),
      list.map((s) => {
        const read = s.results.filter((r) => r.opened).length;
        return h('section', { class: 'rs-card' },
          h('header', { class: 'rs-card-head' }, icon('search'), h('span', { class: 'rs-q' }, s.query), by(s.by),
            h('span', { class: 'rs-meta' }, s.ok ? `${plural(s.results.length, 'result')}, ${read} read` : 'failed'),
            h('span', { class: 'rs-time num' }, clockTime(s.t)),
            h('button', { class: 'rs-mini', type: 'button', title: 'Search again', 'aria-label': `Search again for ${s.query}`, disabled: !mine(), onclick: () => search(s.query) }, icon('retry'))),
          s.error ? h('p', { class: 'rs-err' }, s.error) : null,
          h('ol', { class: 'rs-results' }, s.results.map((r) => {
            const w = where(r.url);
            return h('li', { class: `rs-res${r.opened ? ' read' : ''}` },
              h('span', { class: 'rs-rank num' }, String(r.n)),
              h('div', { class: 'rs-res-main' },
                h('button', { class: 'rs-res-title', type: 'button', title: `Open ${r.url}`, onclick: () => openResult(r.url) }, r.title || w.host),
                h('span', { class: 'rs-url' }, h('b', null, w.host), clip(w.path, 70)),
                r.snippet ? h('p', { class: 'rs-snip' }, r.snippet) : null),
              h('div', { class: 'rs-marks' },
                r.cited ? h('span', { class: 'rs-mark cited' }, icon('bookmark'), 'Cited') : null,
                r.opened ? h('span', { class: 'rs-mark read' }, icon('check'), 'Read') : null,
                h('div', { class: 'rs-res-acts' },
                  h('button', { class: 'rs-mini', type: 'button', title: 'Crawl from here', 'aria-label': `Crawl from ${r.url}`, onclick: () => crawlFrom(r.url) }, icon('crawl')),
                  h('button', { class: 'rs-mini', type: 'button', title: 'Copy the address', 'aria-label': `Copy ${r.url}`, onclick: () => copyText(r.url).then(() => toast('Address copied.')) }, icon('copy')))));
          })));
      }));
  }

  // ---- Crawl
  const cUrl = h('input', { class: 'rs-field', type: 'url', placeholder: 'https://… where to start', 'aria-label': 'Start address' });
  const cDepth = h('select', { class: 'rs-sel', 'aria-label': 'Depth' }, [0, 1, 2, 3, 4, 5].map((d) => h('option', { value: d, selected: d === 2 }, `depth ${d}`)));
  const cPages = h('input', { class: 'rs-num', type: 'number', min: 1, max: 200, value: 25, 'aria-label': 'Most pages' });
  const cSame = h('input', { type: 'checkbox', checked: true });
  const cFollow = h('input', { class: 'rs-field rs-follow', type: 'text', placeholder: 'only links containing… (optional)', 'aria-label': 'Follow only links that contain' });
  const cStart = () => { const u = cUrl.value.trim(); if (!u) { cUrl.focus(); return; } crawlFrom(toUrl(u), { depth: +cDepth.value, max_pages: +cPages.value, same_site: cSame.checked, follow: cFollow.value.trim() }); };
  cUrl.addEventListener('keydown', (ev) => { if (ev.key === 'Enter') { ev.preventDefault(); cStart(); } });
  const cButton = button('Start crawl', cStart, { kind: 'small primary' });
  const cSummary = h('span');
  const cForm = h('details', { class: 'rs-form' },
    h('summary', null, icon('plus'), cSummary),
    h('div', { class: 'rs-form-grid' },
      h('div', { class: 'rs-field-box wide' }, icon('globe'), cUrl),
      cDepth, h('label', { class: 'rs-cap' }, cPages, h('span', null, 'pages at most')),
      h('label', { class: 'rs-check' }, cSame, h('span', null, 'Same site only')),
      h('div', { class: 'rs-field-box wide' }, icon('crawl'), cFollow),
      h('p', { class: 'rs-fine muted' }, 'Polite by design: robots.txt is obeyed, one request at a time with a pause between them, and the page cap and time limit from Settings › Limits apply.'),
      cButton));
  const cTool = h('div', { class: 'rs-tool' }, cForm);
  const cList = h('div', { class: 'rs-stack' });
  let cFirst = true;
  function drawCrawl() {
    const list = data.crawls;
    if (body.firstChild !== cTool) clear(body, cTool, cList);
    if (cFirst) { cFirst = false; cForm.open = !list.length && mine(); }
    for (const x of [cUrl, cDepth, cPages, cSame, cFollow, cButton]) x.disabled = !mine();
    cSummary.textContent = mine() ? 'New crawl' : 'New crawl (take over first)';
    clear(cList,
      list.length ? null : empty('crawl', 'No crawls yet', 'When the run calls web_crawl, or you start one here, its queue, every page read with its status, depth and time, and what robots.txt refused show here, live.'),
      list.map(crawlCard));
  }
  function crawlCard(c) {
    const pages = c.pages || [];
    const read = pages.filter((p) => p.status !== 'robots');
    const refused = pages.filter((p) => p.status === 'robots');
    const going = c.state === 'running' || c.state === 'paused';
    const pct = Math.min(100, Math.round((read.length / Math.max(1, c.max_pages || 1)) * 100));
    const stateWord = going ? (c.state === 'paused' ? 'Paused' : 'Crawling') : ({ done: 'Done', cap: 'Page cap reached', time: 'Time limit reached', person: 'Stopped by you', cancelled: 'Run stopped', error: 'Failed' }[c.stopped] || 'Done');
    const ctl = (label, a, kind = 'small') => button(label, () => act(`/research/crawl/${enc(c.id)}/${a}`), { kind });
    const queue = c.queued || [];
    return h('section', { class: `rs-card rs-crawl ${c.state}` },
      h('header', { class: 'rs-card-head' }, icon('crawl'), h('span', { class: 'rs-start' }, h('b', null, host(c.start)), clip(where(c.start).path, 60)), by(c.by),
        h('span', { class: `rs-state ${c.state === 'paused' ? 'paused' : going ? 'live' : c.stopped === 'error' ? 'bad' : ''}` }, stateWord),
        going ? h('span', { class: 'rs-ctl' }, c.state === 'paused' ? ctl('Resume', 'resume') : ctl('Pause', 'pause'), ctl('Stop', 'stop')) : null),
      h('dl', { class: 'rs-facts' },
        fact('Scope', c.scope ? `same site: ${c.scope}` : 'any site'), fact('Depth', String(c.depth ?? '')),
        fact('Page cap', String(c.max_pages ?? '')), fact('Delay', `${c.delay ?? 1} s`),
        fact('robots.txt', refused.length ? `${refused.length} refused` : 'nothing refused'),
        c.follow ? fact('Follows', c.follow) : null),
      h('div', { class: 'rs-progress', role: 'progressbar', 'aria-valuemin': 0, 'aria-valuemax': c.max_pages || 0, 'aria-valuenow': read.length },
        h('div', { class: 'rs-bar-track' }, h('div', { class: 'rs-bar-fill', style: `width:${pct}%` })),
        h('span', { class: 'rs-progress-text' }, num(read.length), ` of ${c.max_pages || '?'} pages`,
          queue.length ? `, ${queue.length.toLocaleString()} queued` : '', c.seconds ? `, ${duration(c.seconds)}` : '')),
      pages.length ? h('div', { class: 'rs-table-wrap' }, h('table', { class: 'rs-table rs-pages' },
        h('thead', null, h('tr', null, h('th', { class: 'n' }, '#'), h('th', null, 'Status'), h('th', { class: 'n' }, 'Depth'), h('th', null, 'Page'), h('th', { class: 'n' }, 'Size'), h('th', { class: 'n' }, 'Time'))),
        h('tbody', null, pages.map((p, i) => { const w = where(p.url); return h('tr', { class: `st-${p.status}` },
          h('td', { class: 'n num' }, String(i + 1)),
          h('td', null, statusPill(p)),
          h('td', { class: 'n num' }, String(p.depth)),
          h('td', { class: 'rs-page' }, h('span', { class: 'rs-title' }, p.title || (p.status === 'robots' ? 'Not read: robots.txt disallows it' : p.error || w.host)), h('span', { class: 'rs-url', title: p.url }, h('b', null, w.host), clip(w.path, 64))),
          h('td', { class: 'n num' }, p.chars ? `${(p.chars / 1000).toFixed(1)}k` : ''),
          h('td', { class: 'n num' }, p.ms ? `${p.ms} ms` : '')); })))) : null,
      queue.length ? h('details', { class: 'rs-queue', open: open.has(c.id), ontoggle: (ev) => (ev.target.open ? open.add(c.id) : open.delete(c.id)) },
        h('summary', null, `Frontier: ${plural(queue.length, 'link')} queued`), h('ol', null, queue.slice(0, 60).map((u) => h('li', { class: 'rs-url' }, u)))) : null,
      c.saved ? h('p', { class: 'rs-fine muted' }, 'Full text of every page: ', h('span', { class: 'mono' }, c.saved)) : null);
  }
  function statusPill(p) {
    const label = p.status === 'robots' ? 'robots' : p.code != null ? String(p.code) : p.status;
    return h('span', { class: `rs-code ${p.status}`, title: p.error || p.status }, p.status === 'robots' ? icon('shield') : null, label);
  }
  const fact = (k, v) => h('div', null, h('dt', null, k), h('dd', null, v));

  // ---- Data
  function drawData() {
    const list = data.datasets;
    if (!list.length) { clear(body, empty('table', 'No data yet', 'Rows the run scrapes with web_extract show here as tables, each row with the page it came from. Export them as CSV or JSON.')); return; }
    const d = list.find((x) => x.id === pick) || list[0];
    pick = d.id;
    const cols = d.columns || [];
    const shown = (d.rows || []).slice(0, 300);
    clear(body,
      list.length > 1 ? h('div', { class: 'rs-chips', role: 'tablist', 'aria-label': 'Datasets' }, list.map((x) => h('button', { class: `rs-chip${x.id === d.id ? ' on' : ''}`, type: 'button', onclick: () => { pick = x.id; drawData(); } },
        icon('table'), h('span', null, clip(x.name, 40)), h('span', { class: 'num rs-chip-n' }, Number(x.count || 0).toLocaleString())))) : null,
      h('section', { class: 'rs-card rs-ds' },
        h('header', { class: 'rs-card-head' }, icon('table'), h('span', { class: 'rs-q' }, d.name), by(d.by),
          h('span', { class: 'rs-meta' }, `${plural(d.count, 'row')}, ${cols.length} columns, from ${plural((d.sources || []).length, 'page')}`),
          h('span', { class: 'rs-ctl' }, button('CSV', () => exportIt(d, 'csv'), { kind: 'small', icon: 'download' }), button('JSON', () => exportIt(d, 'json'), { kind: 'small', icon: 'download' }))),
        d.selector ? h('p', { class: 'rs-fine' }, 'Each row: ', h('code', null, d.selector), Object.keys(d.fields || {}).length ? [' with ', Object.entries(d.fields).map(([k, v], i) => [i ? ', ' : '', h('code', null, `${k}: ${v || 'text'}`)])] : null)
          : d.how?.length ? h('p', { class: 'rs-fine muted' }, `Read as ${d.how.join(', ')}.`) : null,
        (d.problems || []).length ? h('p', { class: 'rs-err' }, `Not read: ${d.problems.join('; ')}`) : null,
        h('div', { class: 'rs-table-wrap tall' }, h('table', { class: 'rs-table rs-grid' },
          h('thead', null, h('tr', null, h('th', { class: 'n' }, '#'), cols.map((c) => h('th', { class: c === '_source' ? 'src' : '' }, c === '_source' ? 'Source' : c)))),
          h('tbody', null, shown.map((r, i) => h('tr', null, h('td', { class: 'n num' }, String(i + 1)),
            cols.map((c) => c === '_source'
              ? h('td', { class: 'src' }, h('span', { class: 'rs-url', title: r[c] }, tail(r[c])))
              : h('td', { title: String(r[c] ?? '').length > 60 ? String(r[c]) : null }, /^https?:\/\//.test(String(r[c] || '')) ? h('span', { class: 'rs-url' }, clip(String(r[c]), 48)) : String(r[c] ?? '')))))))),
        (d.count || 0) > shown.length ? h('p', { class: 'rs-fine muted' }, `Showing ${shown.length.toLocaleString()} of ${Number(d.count).toLocaleString()} rows. The export has them all.`) : null));
  }
  async function exportIt(d, fmt) {
    try {
      const f = await get(`/api/sessions/${enc(sid)}/research/export?dataset=${enc(d.id)}&format=${fmt}`);
      const url = URL.createObjectURL(new Blob([f.content], { type: f.kind }));
      const a = h('a', { href: url, download: f.filename, hidden: true });
      document.body.append(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 2000);
      toast(`Saved ${f.filename} to your downloads.`);
    } catch (e) { toast(e.message, 'error'); }
  }

  // ---- Sources
  function drawSources() {
    const list = data.sources;
    if (!list.length) { clear(body, empty('link', 'No sources yet', 'Every page the run (or you) actually read, numbered in the order first used. The ones the final answer names are marked Cited.')); return; }
    const groups = new Map();
    for (const s of list) { if (!groups.has(s.host)) groups.set(s.host, []); groups.get(s.host).push(s); }
    const asList = () => list.map((s) => `[${s.n}] ${s.title ? `${s.title}: ` : ''}${s.url}`).join('\n');
    clear(body,
      h('div', { class: 'rs-tool' }, h('p', { class: 'rs-summary' }, num(list.length), ` ${list.length === 1 ? 'source' : 'sources'} from `, num(groups.size), ` ${groups.size === 1 ? 'site' : 'sites'}, `, num(data.counts.cited), ' cited in the answer'),
        button('Copy as list', () => copyText(asList()).then(() => toast('Sources copied.')), { kind: 'small', icon: 'copy' })),
      [...groups.entries()].map(([g, items]) => h('section', { class: 'rs-group' },
        h('h3', { class: 'rs-h' }, h('span', { class: 'mono' }, g), h('span', { class: 'rs-h-n num' }, String(items.length))),
        h('ol', { class: 'rs-list' }, items.map((s) => h('li', { class: `rs-row${s.cited ? ' cited' : ''}` },
          h('span', { class: 'rs-ref num' }, `[${s.n}]`),
          h('div', { class: 'rs-row-main' }, h('button', { class: 'rs-res-title', type: 'button', title: `Open ${s.url}`, onclick: () => openResult(s.url) }, s.title || where(s.url).path || s.host),
            h('span', { class: 'rs-url' }, h('b', null, s.host), clip(where(s.url).path, 70))),
          h('div', { class: 'rs-marks' }, s.how.map((x) => h('span', { class: 'rs-how' }, x)), s.by.includes('person') ? by('person') : null,
            s.cited ? h('span', { class: 'rs-mark cited' }, icon('bookmark'), 'Cited') : null)))))));
  }

  function empty(ic, title, text) {
    return h('div', { class: 'rs-blank small' }, h('div', { class: 'rs-blank-icon' }, icon(ic)), h('p', { class: 'rs-blank-title' }, title), h('p', { class: 'muted' }, text));
  }

  return {
    root,
    draw() { draw(); if (!data) refresh(true); else if (view === 'browser') startFrames(); },
    refresh: () => refresh(),
    /** A new event: refresh when it is a web or browser tool. */
    event(e) { if (e && (e.type === 'end' || (e.type === 'tool' && TOOLS.test(e.name || '')) || e.type === 'pause')) refresh(); },
    destroy() { clearInterval(poll); stopFrames(); },
  };
}

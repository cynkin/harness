// cuse remote: the phone's screens (docs/designs/mobile.md): pairing, Runs, a Run, an approval.
// Everything the PC sends is shown as text (textContent), never as HTML.
import { b64, boxKey, fingerprint, newKeys, phoneHash, ready, unb64 } from './crypto.js';
import { Aborted, Closed, Refused, Remote, claim, readPairing } from './client.js';

const root = document.getElementById('app');
let remote = null, me = null, cursor = -1, polling = false, online = true;
let sessions = [], view = { name: 'runs', session: null }, run = { events: [], pending: [], status: '' };
let answering = null;          // the request whose card is open
let newGoal = null;            // the New goal screen while it is open (kept, so a redraw keeps what is typed)
let followText = '';           // the follow-up being written on a run

// ---------------------------------------------------------------- small helpers

function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (k === 'class') el.className = v;
    else el.setAttribute(k, v === true ? '' : v);
  }
  for (const kid of kids.flat()) if (kid != null && kid !== false) el.append(kid instanceof Node ? kid : String(kid));
  return el;
}
const show = (...kids) => root.replaceChildren(...kids);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const cut = (s, n) => { s = String(s || '').replace(/\s+/g, ' ').trim(); return s.length > n ? s.slice(0, n - 1) + '…' : s; };
const when = (t) => (t ? new Date(t * 1000).toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' }) : '');

// The phone's own keys and pairing live in IndexedDB: the private key is a non-extractable CryptoKey.
const store = {
  db: null,
  async open() {
    if (this.db) return this.db;
    this.db = await new Promise((ok, fail) => {
      const r = indexedDB.open('cuse-remote', 1);
      r.onupgradeneeded = () => r.result.createObjectStore('kv');
      r.onsuccess = () => ok(r.result); r.onerror = () => fail(r.error);
    });
    return this.db;
  },
  async run(mode, fn) {
    const db = await this.open();
    return new Promise((ok, fail) => { const t = db.transaction('kv', mode); const r = fn(t.objectStore('kv')); t.oncomplete = () => ok(r.result); t.onerror = () => fail(t.error); });
  },
  get(k) { return this.run('readonly', (s) => s.get(k)); },
  set(k, v) { return this.run('readwrite', (s) => s.put(v, k)); },
  del(k) { return this.run('readwrite', (s) => s.delete(k)); },
};

// ---------------------------------------------------------------- start

async function boot() {
  if ('serviceWorker' in navigator) navigator.serviceWorker.register('sw.js').catch(() => {});
  if (!ready()) return show(h('section', { class: 'pad' }, h('h1', null, 'Open this over https'),
    h('p', null, 'The phone seals everything it sends, and the browser allows that only on a secure address. Use the https address of tailscale serve.')));
  const link = readPairing(location.hash);
  if (link) history.replaceState(null, '', location.pathname);
  const saved = await store.get('pc').catch(() => null);
  if (link || !saved) return pairScreen(link);
  const key = await boxKey(saved.keys.priv, unb64(saved.pc));
  remote = new Remote('./', saved.device, key);
  if (saved.state === 'pending') return waitForPc(saved);
  start();
}

async function forget(why) {
  remote = null; me = null;
  await store.del('pc').catch(() => {});
  pairScreen(null, why);
}

// ---------------------------------------------------------------- pairing

// The phone makes its key first and shows its fingerprint before it claims anything: the person
// types the first four characters at the PC, so the PC pairs this phone and no other.
async function pairScreen(link, note) {
  const keys = await newKeys();
  const mine = await fingerprint(keys.pub);
  const input = h('textarea', { class: 'input', rows: 3, placeholder: 'Paste the pairing link from the PC', 'aria-label': 'Pairing link' });
  const name = h('input', { class: 'input', type: 'text', maxlength: 40, value: 'My phone', 'aria-label': 'Name of this phone' });
  const err = h('p', { class: 'error', role: 'alert' });
  const video = h('video', { class: 'scan', playsinline: true, muted: true, hidden: true });
  const go = h('button', { class: 'primary', onclick: async () => {
    const p = link || readPairing(input.value);
    if (!p) { err.textContent = 'That is not a pairing link. At the PC: Settings, Devices, Pair a phone.'; return; }
    go.disabled = true; err.textContent = '';
    try {
      const got = await claim('./', p.k, p.c, name.value.trim() || 'Phone', keys);
      if (got.fingerprint !== mine) throw new Closed('The PC heard a different key.');
      const saved = { device: got.device, keys, pc: p.k, state: 'pending', name: name.value.trim(), fingerprint: mine };
      await store.set('pc', saved);
      remote = new Remote('./', got.device, got.key);
      waitForPc(saved);
    } catch (e) {
      err.textContent = e instanceof Closed ? 'The PC did not take this link: it ran out of time (two minutes), or it was already used. '
        + 'If the PC now asks to pair a phone, decline it: that is not this phone. Make a new code at the PC.' : e.message;
      go.disabled = false;
    }
  } }, 'Pair with this PC');
  const scan = 'BarcodeDetector' in window ? h('button', { onclick: () => scanInto(video, input, err) }, 'Scan the code') : null;
  show(h('section', { class: 'pad' }, h('h1', null, 'Pair with your PC'),
    note ? h('p', { class: 'warn' }, note) : null,
    h('p', null, 'This phone’s code:'), h('p', { class: 'fingerprint' }, mine),
    h('p', { class: 'muted small' }, 'After you pair, the PC asks for the first four characters of this code.'),
    link ? h('p', null, 'A pairing link from your PC is ready.') : h('div', { class: 'stack' }, input, scan, video),
    h('label', { class: 'stack' }, h('span', { class: 'muted' }, 'Name this phone (the PC shows it)'), name),
    err, go));
}

async function scanInto(video, input, err) {
  try {
    const detector = new window.BarcodeDetector({ formats: ['qr_code'] });
    const stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: 'environment' } });
    video.srcObject = stream; video.hidden = false; await video.play();
    const end = Date.now() + 60000;
    while (Date.now() < end) {
      const codes = await detector.detect(video).catch(() => []);
      if (codes[0]) { input.value = codes[0].rawValue; break; }
      await sleep(250);
    }
    stream.getTracks().forEach((t) => t.stop()); video.hidden = true;
  } catch { err.textContent = 'The camera could not be used. Paste the link instead.'; }
}

async function waitForPc(saved) {
  show(h('section', { class: 'pad' }, h('h1', null, 'Confirm at the PC'),
    h('p', null, 'The PC asks whether to pair with ', h('b', null, saved.name || 'this phone'), '. Type the first four characters of this code there:'),
    h('p', { class: 'fingerprint' }, saved.fingerprint),
    h('button', { onclick: () => forget() }, 'Cancel')));
  const end = Date.now() + 130000;
  while (Date.now() < end && remote) {
    try {
      const r = await remote.call('paired');
      if (r.state === 'paired') { await store.set('pc', { ...saved, state: 'paired' }); return start(); }
    } catch (e) {
      if (e instanceof Closed) return forget('The PC did not pair with this phone (declined, or two minutes passed).');
    }
    await sleep(2000);
  }
  if (remote) forget('Two minutes passed without a yes at the PC.');
}

// ---------------------------------------------------------------- after pairing

async function start() {
  try { me = await remote.call('hello'); } catch (e) { return lost(e); }
  await loadSessions();
  render();
  if (!polling) poll();
}

function lost(e) {
  if (e instanceof Closed) {
    online = false;
    show(h('section', { class: 'pad' }, h('h1', null, 'The PC does not answer'),
      h('p', null, 'It may be off or asleep, remote access may be off, or this phone was removed at the PC.'),
      h('div', { class: 'row' }, h('button', { class: 'primary', onclick: () => start() }, 'Try again'),
        h('button', { onclick: () => { if (confirm('Forget this PC on this phone?')) forget(); } }, 'Forget this PC'))));
  } else toast(e.message);
}

async function poll() {
  polling = true;
  let delay = 1000;
  while (remote && me) {
    try {
      const r = await remote.call('wait', { cursor });
      if (r.reset || cursor < 0) { cursor = r.cursor; await loadSessions(); if (view.name === 'run') await loadRun(); }
      else { cursor = r.cursor; for (const m of r.messages) take(m); }
      if (!online) { online = true; render(); }
      delay = 1000;
    } catch (e) {
      if (e instanceof Aborted) continue;       // ended for a newer call: wait again at once
      if (online) { online = false; render(); }
      await sleep(delay); delay = Math.min(delay * 2, 30000);
    }
  }
  polling = false;
}

function take(m) {
  const row = sessions.find((s) => s.id === m.session);
  if (m.type === 'status' && row) row.status = m.status;
  if (m.type === 'request' && row) row.waiting = true;
  if (m.type === 'status' && !row) loadSessions().then(render);
  if (view.name === 'run' && m.session === view.session) {
    if (m.type === 'event') run.events.push(m.event);
    if (m.type === 'status') run.status = m.status;
    if (m.type === 'request' && !run.pending.some((p) => p.id === m.request.id)) run.pending.push(m.request);
    if (m.type === 'settled') { run.pending = run.pending.filter((p) => p.id !== m.id); if (answering && answering.id === m.id) answering = null; }
  }
  if (m.type === 'settled' && row) row.waiting = view.name === 'run' && m.session === view.session ? run.pending.length > 0 : row.waiting;
  render();
}

async function loadSessions() {
  try { sessions = await remote.call('sessions'); } catch (e) { if (e instanceof Refused) toast(e.message); else throw e; }
}

async function loadRun() {
  try {
    const r = await remote.call('events', { session: view.session, after: -1 });
    run = { events: r.events, pending: r.pending, status: r.status };
  } catch (e) { toast(e.message); }
}

function render() {
  if (!me) return;
  if (answering) return show(card(answering));
  if (view.name === 'new') return newGoal ? show(newGoal) : null;
  if (view.name === 'run') return show(runScreen());
  show(runsScreen());
}

function bar() {
  return h('header', { class: 'bar' }, h('span', { class: 'brand' }, 'cuse'),
    h('span', { class: online ? 'dot ok' : 'dot off', title: online ? 'Connected' : 'Not connected' }),
    h('span', { class: 'muted small' }, `${me.name} · ${me.level}`));
}

function runsScreen() {
  const waiting = sessions.filter((s) => s.waiting || s.status === 'waiting');
  const days = new Map();
  for (const s of sessions) {
    const d = s.started ? new Date(s.started * 1000).toDateString() : 'Earlier';
    if (!days.has(d)) days.set(d, []);
    days.get(d).push(s);
  }
  return h('div', null, bar(),
    waiting.length ? h('button', { class: 'banner', onclick: () => openRun(waiting[0].id) }, `${waiting.length} waiting for an answer`) : null,
    h('div', { class: 'row pad' }, h('button', { onclick: async () => { await loadSessions(); render(); } }, 'Refresh'),
      me.level === 'start' ? h('button', { class: 'primary', onclick: () => openNewGoal() }, 'New goal') : null),
    sessions.length ? [...days].map(([d, rows]) => h('section', null, h('h2', { class: 'day' }, d),
      rows.map((s) => h('button', { class: 'runrow', onclick: () => openRun(s.id) },
        h('span', { class: `dot ${s.waiting ? 'waiting' : s.status}` }), h('span', { class: 'goal' }, cut(s.goal, 120)),
        h('span', { class: 'muted small' }, s.status))))) : h('p', { class: 'muted pad' }, 'No runs yet.'));
}

async function openRun(sid) {
  view = { name: 'run', session: sid };
  run = { events: [], pending: [], status: '' };
  await loadRun();
  render();
}

function line(e) {
  const t = e.type;
  if (t === 'start') return ['goal', `Goal: ${cut(e.goal, 300)}`];
  if (t === 'assistant') { const c = e.message && e.message.content; return c ? ['say', cut(c, 600)] : null; }
  if (t === 'tool') return [e.ok ? 'tool' : 'tool bad', `${e.ok ? 'Done' : 'Failed'}: ${e.name} ${cut(String(e.content || '').split('\n')[0], 160)}`];
  if (t === 'approval') return ['ask', `Asked: ${e.tool || ''} (${e.answer || e.verdict || ''})`];
  if (t === 'user' || t === 'note') return ['you', `You: ${cut(e.text || e.content || '', 400)}`];
  if (t === 'pause') return ['muted', e.on ? 'Paused' : 'Resumed'];
  if (t === 'end') return ['goal', `Finished: ${e.status || ''}${e.answer ? ' — ' + cut(e.answer, 400) : ''}`];
  return null;
}

function runScreen() {
  const row = sessions.find((s) => s.id === view.session) || {};
  const going = ['running', 'paused', 'waiting'].includes(run.status);
  const may = me.level !== 'watch';
  const note = h('textarea', { class: 'input', rows: 2, placeholder: 'A note for the agent', 'aria-label': 'Note' });
  const lines = run.events.map(line).filter(Boolean).slice(-300);
  return h('div', { class: 'runview' }, bar(),
    h('div', { class: 'pad' }, h('button', { onclick: () => { view = { name: 'runs' }; render(); } }, '‹ Runs'),
      h('h1', { class: 'goaltitle' }, cut(row.goal, 200)), h('p', { class: 'muted small' }, run.status)),
    run.pending.map((p) => h('button', { class: 'banner', onclick: () => { answering = p; render(); } },
      p.kind === 'question' ? 'A question waits for you' : `Approval: ${cut(p.what, 80)}`)),
    h('ol', { class: 'lines' }, lines.map(([k, s]) => h('li', { class: k }, s))),
    may && going ? h('footer', { class: 'composer' }, note,
      h('div', { class: 'row' },
        h('button', { class: 'primary', onclick: () => act('message', { session: view.session, text: note.value }, 'Note sent') }, 'Send'),
        h('button', { onclick: () => act('pause', { session: view.session, on: run.status !== 'paused' }, run.status === 'paused' ? 'Resumed' : 'Paused') }, run.status === 'paused' ? 'Resume' : 'Pause'),
        h('button', { class: 'danger', onclick: () => { if (confirm('Stop this run?')) act('stop', { session: view.session }, 'Stopping'); } }, 'Stop'))) : null,
    me.level === 'start' && !going && run.status ? carryOn() : null);
}

// Start level, on a run that is not going: Resume carries it on; Follow up sends the next request.
// Both run in ask mode, without the PC's ticks; a follow-up to a plan stays a plan (approve at the PC).
function carryOn() {
  const sid = view.session;
  const text = h('textarea', { class: 'input', rows: 2, placeholder: 'What next (runs in ask mode)', 'aria-label': 'Follow-up request', oninput: (ev) => { followText = ev.target.value; } });
  text.value = followText;
  const planned = run.status === 'plan';
  return h('footer', { class: 'composer' }, text,
    planned ? h('p', { class: 'muted small' }, 'This is a plan. From the phone you can ask for changes; approve it at the PC.') : null,
    h('div', { class: 'row' },
      h('button', { class: 'primary', onclick: async () => {
        if (!followText.trim()) return toast('Write the next request first.');
        try { await remote.call('follow_up', { session: sid, text: followText }); followText = ''; toast('Sent: ask mode'); await loadSessions(); await loadRun(); render(); } catch (e) { toast(e.message); }
      } }, 'Follow up'),
      planned ? null : h('button', { onclick: async () => {
        try { await remote.call('resume', { session: sid }); toast('Resumed: ask mode'); await loadSessions(); await loadRun(); render(); } catch (e) { toast(e.message); }
      } }, 'Resume')));
}

// ---------------------------------------------------------------- New goal (Start level)
// The folder is picked from the PC's own list by its number, and tool sets from the PC's list; the
// phone never sends a path, a mode or a tick. The goal always runs in ask mode.
async function openNewGoal() {
  let opts;
  try { opts = await remote.call('start_options'); } catch (e) { return toast(e.message); }
  view = { name: 'new', session: null };
  const err = h('p', { class: 'error', role: 'alert' });
  const goal = h('textarea', { class: 'input', rows: 4, placeholder: 'What should the PC do?', 'aria-label': 'Goal' });
  const folder = h('select', { class: 'input', 'aria-label': 'Working folder' },
    opts.folders.map((f) => h('option', { value: String(f.i) }, f.name)));
  const chips = h('div', { class: 'chips', role: 'group', 'aria-label': 'Tool sets' },
    opts.toolsets.map((t) => h('label', { class: 'chip' }, h('input', { type: 'checkbox', value: t, checked: true }), h('span', null, t))));
  const go = h('button', { class: 'primary', onclick: async () => {
    err.textContent = '';
    const text = goal.value.trim();
    if (!text) { err.textContent = 'Write the goal first.'; return; }
    const picked = opts.folders[Number(folder.value)];
    const toolsets = [...chips.querySelectorAll('input:checked')].map((x) => x.value);
    if (!toolsets.length) { err.textContent = 'Pick at least one tool set.'; return; }
    go.disabled = true;
    try {
      const r = await remote.call('start', { goal: text, folder: picked.i, folder_name: picked.name, toolsets });
      newGoal = null; toast('Started in ask mode');
      await loadSessions(); await openRun(r.session);
    } catch (e) { err.textContent = e.message; go.disabled = false; }
  } }, 'Start');
  newGoal = h('div', null, bar(),
    h('section', { class: 'pad' },
      h('button', { onclick: () => { newGoal = null; view = { name: 'runs' }; render(); } }, '‹ Runs'),
      h('h1', null, 'New goal'),
      h('p', { class: 'muted small' }, 'Runs in ask mode: the PC asks before anything that changes things. Sign-ins, administrator commands and bot checks are set only at the PC.'),
      goal,
      h('label', { class: 'field' }, h('span', { class: 'muted small' }, 'Working folder'), folder),
      h('p', { class: 'muted small' }, 'Tool sets'), chips, err,
      h('div', { class: 'row' }, go)));
  render();
}

async function act(op, args, said) {
  try { await remote.call(op, args); toast(said); } catch (e) { toast(e.message); }
}

// An approval or a question, full screen: what, why, and only the answers a phone may give.
function card(p) {
  const err = h('p', { class: 'error', role: 'alert' });
  const close = h('button', { onclick: () => { answering = null; render(); } }, 'Later');
  if (p.kind === 'question') {
    const text = h('textarea', { class: 'input', rows: 3, 'aria-label': 'Your answer' });
    const send = async (value) => {
      try { await remote.call('answer', { request: p.id, text: value }); answering = null; render(); } catch (e) { err.textContent = e.message; }
    };
    return h('section', { class: 'card pad' }, h('h1', null, 'A question'), h('p', { class: 'big' }, p.question),
      (p.options || []).map((o) => h('button', { onclick: () => send(o) }, o)), text, err,
      h('div', { class: 'row' }, h('button', { class: 'primary', onclick: () => send(text.value) }, 'Send'), close));
  }
  const may = me.level !== 'watch';
  const pw = p.needs_password && !p.pc_only ? h('input', { class: 'input', type: 'password', autocomplete: 'current-password', 'aria-label': 'Phone password', placeholder: 'Phone password' }) : null;
  const answer = async (a) => {
    err.textContent = '';
    try {
      const args = { request: p.id, answer: a };
      if (pw && a !== 'no') {
        if (!me.password || !me.password.set) throw new Error('No phone password is set at the PC.');
        args.proof = b64(await phoneHash(pw.value, me.password.salt, me.password.iterations));
        pw.value = '';
      }
      await remote.call('answer', args);
      answering = null; render();
    } catch (e) {
      err.textContent = e.message;
      me = await remote.call('hello').catch(() => me);
    }
  };
  return h('section', { class: 'card pad' }, h('h1', null, 'Approval'),
    h('p', { class: 'big' }, p.what), h('p', { class: 'muted' }, p.why),
    p.args ? h('dl', { class: 'args' }, Object.entries(p.args).map(([k, v]) => [h('dt', null, k), h('dd', null, cut(v, 400))])) : null,
    p.pc_only ? h('p', { class: 'warn' }, 'This kind is answered yes only at the PC (or with a phone password set there). You can still say No.') : null,
    pw, err,
    may ? h('div', { class: 'answers' },
      p.pc_only ? null : h('button', { class: 'primary', onclick: () => answer('once') }, 'Allow once'),
      p.pc_only || !(p.answers || []).includes('session') ? null : h('button', { onclick: () => answer('session') }, 'Allow for this run'),
      h('button', { class: 'danger', onclick: () => answer('no') }, 'No'), close) : h('div', { class: 'answers' }, h('p', { class: 'muted' }, 'This phone may watch only.'), close));
}

let toastTimer = null;
function toast(message) {
  let t = document.querySelector('.toast');
  if (!t) { t = h('div', { class: 'toast', role: 'status' }); document.body.append(t); }
  t.textContent = message; t.hidden = false;
  clearTimeout(toastTimer); toastTimer = setTimeout(() => { t.hidden = true; }, 3500);
}

boot().catch((e) => show(h('p', { class: 'error pad' }, e.message)));

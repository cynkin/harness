// DOM and formatting helpers. Every string goes in as a text node: never markup.
import { icon } from './icons.js';

export function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === 'class') el.className = v;
    else if (k.startsWith('on')) el.addEventListener(k.slice(2).toLowerCase(), v);
    else if (k === 'dataset') Object.assign(el.dataset, v);
    else if (k === 'value') el.value = v;
    else if (k === 'checked' || k === 'disabled' || k === 'hidden' || k === 'selected') el[k] = !!v;
    else el.setAttribute(k, v === true ? '' : v);
  }
  add(el, children);
  return el;
}

function add(el, children) {
  for (const c of children) {
    if (c == null || c === false) continue;
    if (Array.isArray(c)) add(el, c);
    else el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
}

export const $ = (sel, root = document) => root.querySelector(sel);

export function clear(el, ...children) {
  el.replaceChildren();
  add(el, children);
  return el;
}

/** An icon-only button: always labelled. */
export function iconButton(name, label, onclick, extra = {}) {
  return h('button', { class: 'btn-icon', type: 'button', 'aria-label': label, title: label, onclick, ...extra }, icon(name));
}

export function button(text, onclick, { kind = '', icon: ic, ...extra } = {}) {
  return h('button', { class: `btn ${kind}`.trim(), type: 'button', onclick, ...extra }, ic ? icon(ic) : null, h('span', null, text));
}

/**
 * Copy reliably in browsers and desktop webviews. Some webviews expose
 * navigator.clipboard but reject writes unless a permission is explicitly
 * granted, so keep the selection-based path as a deliberate fallback.
 */
export async function copyText(value) {
  const text = String(value ?? '');
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch { /* use the webview-safe fallback below */ }

  const area = document.createElement('textarea');
  area.value = text;
  area.setAttribute('readonly', '');
  area.setAttribute('aria-hidden', 'true');
  area.style.cssText = 'position:fixed;left:-9999px;top:0;opacity:0;pointer-events:none';
  document.body.append(area);
  area.select();
  area.setSelectionRange(0, text.length);
  let copied = false;
  try { copied = document.execCommand('copy'); } catch { /* clipboard is unavailable */ }
  area.remove();
  return copied;
}

// --- formatting ---

export function toMs(t) {
  if (t == null) return null;
  if (typeof t === 'number') return t < 1e12 ? t * 1000 : t;
  const n = Date.parse(t);
  return Number.isNaN(n) ? null : n;
}

export function clockTime(t) {
  const ms = toMs(t);
  return ms == null ? '' : new Date(ms).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}

export function shortDate(t) {
  const ms = toMs(t);
  if (ms == null) return '';
  const d = new Date(ms), now = new Date();
  if (d.toDateString() === now.toDateString()) return clockTime(ms);
  return d.toLocaleDateString([], { day: 'numeric', month: 'short', ...(d.getFullYear() !== now.getFullYear() ? { year: 'numeric' } : {}) });
}

export function dayGroup(t) {
  const ms = toMs(t);
  if (ms == null) return 'Earlier';
  const d = new Date(ms); d.setHours(0, 0, 0, 0);
  const today = new Date(); today.setHours(0, 0, 0, 0);
  const days = Math.round((today - d) / 864e5);
  if (days <= 0) return 'Today';
  if (days === 1) return 'Yesterday';
  if (days < 7) return 'Previous 7 days';
  if (days < 30) return 'Previous 30 days';
  return new Date(ms).toLocaleDateString([], { month: 'long', year: 'numeric' });
}

export function duration(s) {
  if (s == null || Number.isNaN(s)) return '';
  if (s < 1) return `${Math.max(0, s).toFixed(s < 0.1 ? 2 : 1)} s`;
  if (s < 60) return `${s.toFixed(s < 10 ? 1 : 0)} s`;
  const m = Math.floor(s / 60), r = Math.round(s % 60);
  if (m < 60) return r ? `${m} min ${r} s` : `${m} min`;
  return `${Math.floor(m / 60)} h ${m % 60} min`;
}

export function money(c) {
  if (c == null) return '';
  if (c === 0) return '$0';
  return c < 0.01 ? `$${c.toFixed(4)}` : `$${c.toFixed(2)}`;
}

/** A model id's short name (flash): the part after the provider, without the provider's own prefix. */
export function shortModel(m) {
  const s = String(m || '');
  const i = s.indexOf(':');
  const provider = i >= 0 ? s.slice(0, i) : '';
  const id = (i >= 0 ? s.slice(i + 1) : s).split('/').pop();
  return provider && id.startsWith(provider + '-') ? id.slice(provider.length + 1) : id;
}

export function count(n) {
  if (n == null) return '';
  return n >= 1e6 ? `${(n / 1e6).toFixed(1)}M` : n >= 1e3 ? `${(n / 1e3).toFixed(1)}k` : String(n);
}

export function basename(p) {
  return String(p || '').split(/[\\/]/).filter(Boolean).pop() || String(p || '');
}

export function clip(s, n) {
  s = String(s ?? '');
  return s.length > n ? s.slice(0, n - 1) + '…' : s;
}

export const STATUS = {
  running: 'Running', waiting: 'Waiting for you', done: 'Done', doubted: 'Doubted', gave_up: 'Gave up',
  stopped: 'Stopped', error: 'Failed', out_of_budget: 'Out of budget', paused: 'Paused', plan: 'Plan ready',
};

export function statusDot(status) {
  return h('span', { class: `dot dot-${status || 'none'}`, role: 'img', 'aria-label': STATUS[status] || status || '' });
}

/**
 * Model text with the little markdown models use (**bold**, `code`), built as nodes, never markup.
 * Anything else stays as written.
 */
export function prose(text) {
  const frag = document.createDocumentFragment();
  const re = /(\*\*[^*\n]+\*\*|`[^`\n]+`)/g;
  let last = 0, m;
  text = String(text ?? '');
  while ((m = re.exec(text))) {
    if (m.index > last) frag.append(text.slice(last, m.index));
    const t = m[0];
    frag.append(t.startsWith('**') ? h('strong', null, t.slice(2, -2)) : h('code', { class: 'inline' }, t.slice(1, -1)));
    last = m.index + t.length;
  }
  if (last < text.length) frag.append(text.slice(last));
  return frag;
}

export const isLive =(status) => status === 'running' || status === 'waiting' || status === 'paused';

/** A going run's seconds so far, less the time it spent paused. `paused` is the newest
 * {seconds, at} the server sent (summary or status message); while paused, the pause grows. */
export function liveSeconds(started, status, paused) {
  const t0 = toMs(started);
  if (!t0) return null;
  const now = Date.now();
  let off = paused?.seconds || 0;
  if (status === 'paused' && paused?.at) off += (now - paused.at) / 1000;
  return Math.max(0, (now - t0) / 1000 - off);
}

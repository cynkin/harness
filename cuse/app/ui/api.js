// The local server's API and its event stream. The token stays in memory. The desktop shell hands
// it in by an initialization script (globalThis.__CUSE_TOKEN__), so it is in no URL, no history
// and no cache on disk (app-v4.md, Safety); then the stream goes with the token in a header too.
// The development window and tests still give it in the URL (?token=).
import { pressHeader, pressWhy } from './ui/gesture.js';

const params = new URLSearchParams(location.search);
const hash = new URLSearchParams(location.hash.replace(/^#/, ''));
const INJECTED = typeof globalThis.__CUSE_TOKEN__ === 'string' && globalThis.__CUSE_TOKEN__ ? globalThis.__CUSE_TOKEN__ : '';
const TOKEN = INJECTED || params.get('token') || hash.get('token') || '';
try { delete globalThis.__CUSE_TOKEN__; } catch { /* kept: not readable by other origins anyway */ }

// In the phone app the page sets globalThis.CUSE_TRANSPORT (transport.js) and nothing below uses fetch.
export const hasToken = () => !!TOKEN || !!globalThis.CUSE_TRANSPORT;

export class ApiError extends Error {
  constructor(message, status) { super(message); this.status = status; }
}

export async function api(method, path, body) {
  if (globalThis.CUSE_TRANSPORT) return globalThis.CUSE_TRANSPORT.api(method, path, body);
  let res;
  // A write sent by a handler the person's own press ran says so (gesture.js); the server takes
  // an answer or a gate change only with it (answer_guard.py). Read now, before any await.
  const press = method !== 'GET' ? pressHeader() : '';
  const why = method !== 'GET' && !press ? pressWhy() : '';   // diagnostics only (answer_guard logs it)
  try {
    res = await fetch(path, {
      method,
      headers: {
        'X-Cuse-Token': TOKEN,
        ...(press ? { 'X-Cuse-Press': press } : {}),
        ...(why ? { 'X-Cuse-Press-Why': why } : {}),
        ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}),
      },
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new ApiError('The app could not reach its local server. It may have stopped; restart the app.', 0);
  }
  let data = null;
  try { data = await res.json(); } catch { /* empty body */ }
  if (!res.ok) {
    const msg = (data && (data.error || data.detail)) || res.statusText || 'request failed';
    if (res.status === 401) throw new ApiError('The server did not accept this window\'s token. Close the window and open the app again.', 401);
    throw new ApiError(msg.charAt(0).toUpperCase() + msg.slice(1), res.status);
  }
  return data;
}

export const get = (p) => api('GET', p);
export const post = (p, b = {}) => api('POST', p, b);
export const put = (p, b) => api('PUT', p, b);
export const del = (p) => api('DELETE', p);
export const enc = encodeURIComponent;

/** A GET whose body is read as a stream, with the token in the header (the browser pane's frames). */
export const fetchStream = (path, signal) => globalThis.CUSE_TRANSPORT ? globalThis.CUSE_TRANSPORT.fetchStream(path, signal) : fetch(path, { headers: { 'X-Cuse-Token': TOKEN }, signal, cache: 'no-store' });

/**
 * Opens /api/stream and keeps it open. onMessage(obj) for each message; onState('open'|'lost')
 * when the connection changes. A dropped stream is retried with a growing delay.
 */
export function openStream(onMessage, onState) {
  if (globalThis.CUSE_TRANSPORT) return globalThis.CUSE_TRANSPORT.openStream(onMessage, onState);
  if (INJECTED) return headerStream(onMessage, onState);
  let es = null, delay = 1000, timer = null, wasLost = false;
  const connect = () => {
    es = new EventSource(`/api/stream?token=${encodeURIComponent(TOKEN)}`);
    es.onopen = () => { delay = 1000; onState('open', wasLost); wasLost = false; };
    es.onmessage = (m) => { try { onMessage(JSON.parse(m.data)); } catch (e) { console.error(e); } };
    es.onerror = () => {
      es.close();
      wasLost = true;
      onState('lost');
      clearTimeout(timer);
      timer = setTimeout(connect, delay);
      delay = Math.min(delay * 2, 15000);
    };
  };
  connect();
  return { retryNow() { clearTimeout(timer); delay = 1000; es && es.close(); connect(); } };
}

/** The same stream read with fetch, the token in the X-Cuse-Token header (never in its URL). */
export function parseEvents(buffer, onMessage) {
  let at;
  while ((at = buffer.indexOf('\n\n')) >= 0) {
    const block = buffer.slice(0, at);
    buffer = buffer.slice(at + 2);
    const data = block.split('\n').filter((l) => l.startsWith('data:')).map((l) => l.slice(5).replace(/^ /, '')).join('\n');
    if (data) { try { onMessage(JSON.parse(data)); } catch (e) { console.error(e); } }
  }
  return buffer;
}

function headerStream(onMessage, onState) {
  let ctrl = null, delay = 1000, timer = null, wasLost = false;
  const lost = () => {
    wasLost = true;
    onState('lost');
    clearTimeout(timer);
    timer = setTimeout(connect, delay);
    delay = Math.min(delay * 2, 15000);
  };
  const connect = async () => {
    ctrl?.abort();
    const mine = ctrl = new AbortController();
    try {
      const res = await fetch('/api/stream', { headers: { 'X-Cuse-Token': TOKEN, Accept: 'text/event-stream' }, signal: mine.signal, cache: 'no-store' });
      if (!res.ok || !res.body) throw new Error(String(res.status));
      delay = 1000; onState('open', wasLost); wasLost = false;
      const reader = res.body.getReader();
      const dec = new TextDecoder();
      let buf = '';
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buf = parseEvents((buf + dec.decode(value, { stream: true })).replace(/\r\n/g, '\n'), onMessage);
      }
      if (mine === ctrl) lost();
    } catch { if (mine === ctrl && !mine.signal.aborted) lost(); }
  };
  connect();
  return { retryNow() { clearTimeout(timer); delay = 1000; connect(); } };
}

// The local server's API and its event stream. The token comes from the URL and stays in memory.
const params = new URLSearchParams(location.search);
const hash = new URLSearchParams(location.hash.replace(/^#/, ''));
const TOKEN = params.get('token') || hash.get('token') || '';

// In the phone app the page sets globalThis.CUSE_TRANSPORT (transport.js) and nothing below uses fetch.
export const hasToken = () => !!TOKEN || !!globalThis.CUSE_TRANSPORT;

export class ApiError extends Error {
  constructor(message, status) { super(message); this.status = status; }
}

export async function api(method, path, body) {
  if (globalThis.CUSE_TRANSPORT) return globalThis.CUSE_TRANSPORT.api(method, path, body);
  let res;
  try {
    res = await fetch(path, {
      method,
      headers: { 'X-Cuse-Token': TOKEN, ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}) },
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

// The pairing screen: a `cuse://pair#...` link pasted, scanned (window.cuseScan, from the app) or
// delivered as a deep link (window.cusePairLink(link)). It shows this phone's fingerprint big, waits for
// the person to confirm at the laptop, and resolves the stored pairing record.
// A link (scanned, pasted or a deep link) only FILLS the box and shows the relay it points to;
// pairing starts when the owner taps Pair, never by itself.
export function pairingScreen({ store, socket, pair, parsePairLink, deviceName, scan, hasScan }) {
  return new Promise((resolve) => {
    const el = (tag, props = {}, ...kids) => {
      const n = document.createElement(tag);
      for (const [k, v] of Object.entries(props)) k === 'class' ? (n.className = v) : k.startsWith('on') ? n.addEventListener(k.slice(2), v) : n.setAttribute(k, v);
      n.append(...kids.filter((x) => x !== null && x !== undefined));
      return n;
    };
    const root = el('main', { class: 'pair-screen' });
    document.body.append(root);
    const box = el('textarea', { class: 'input', 'aria-label': 'Pairing link', placeholder: 'cuse://pair#…', spellcheck: 'false', autocapitalize: 'off', autocomplete: 'off' });
    const err = el('p', { class: 'err', role: 'alert' });
    const where = el('p', { class: 'pair-host', 'aria-live': 'polite' });
    let busy = false;

    // The relay the link points to, so the owner can see it before tapping Pair.
    function showHost() {
      const p = parsePairLink(box.value);
      if (!box.value.trim()) where.textContent = '';
      else if (!p) where.textContent = 'That is not a cuse pairing link.';
      else { let host = ''; try { host = new URL(p.r).host; } catch { /* shown below */ } where.textContent = `This link pairs with the relay ${host}. Tap Pair only if that is your relay.`; }
    }
    box.addEventListener('input', showHost);

    function ask() {
      root.replaceChildren(
        el('h1', {}, 'Pair with your laptop'),
        el('p', {}, 'At the laptop open Settings, Devices, Pair the phone app. Scan the QR code, or paste the link it shows.'),
        box, where, err,
        el('div', { class: 'row' },
          hasScan() ? el('button', { class: 'btn', type: 'button', onclick: doScan }, 'Scan QR') : null,
          el('button', { class: 'btn', type: 'button', onclick: doPaste }, 'Paste'),
          el('button', { class: 'btn primary', type: 'button', onclick: () => go(box.value) }, 'Pair')));
    }
    async function doScan() {
      try { const l = await scan(); if (l) { box.value = l; showHost(); } } catch (e) { err.textContent = e && e.message ? e.message : 'The scan did not work.'; }
    }
    async function doPaste() {
      try { box.value = await navigator.clipboard.readText(); showHost(); } catch { err.textContent = 'Paste the link into the box.'; }
    }
    async function go(link) {
      if (busy) return;
      const p = parsePairLink(link);
      if (!p) { err.textContent = 'That is not a cuse pairing link.'; return; }
      busy = true; err.textContent = '';
      const fp = el('div', { class: 'pair-fp', 'aria-live': 'polite' }, '…');
      const state = el('p', {}, 'Connecting…');
      root.replaceChildren(el('h1', {}, 'Confirm at the laptop'),
        el('p', {}, 'Type the first four characters of this code at the laptop, then choose what this phone may do.'), fp, state,
        el('div', { class: 'row' }, el('button', { class: 'btn', type: 'button', onclick: () => { location.reload(); } }, 'Cancel')));
      try {
        const rec = await pair(p, {
          store, socket, name: deviceName(),
          onFingerprint: (t) => { const first = t.split(' ')[0]; fp.replaceChildren(t, el('small', {}, `Type ${first} at the laptop`)); },
          onState: (s) => { state.textContent = s === 'waiting' ? 'Waiting for the laptop…' : s; },
        });
        root.remove();
        resolve(rec);
      } catch (e) {
        busy = false;
        err.textContent = e && e.message ? e.message : 'Pairing failed.';
        ask();
      }
    }
    // The app's deep link handler.
    // (it fills the box; it never starts pairing)
    window.cusePairLink = (link) => { if (busy) return; box.value = String(link || ''); err.textContent = ''; showHost(); };
    ask();
    showHost();
    if (window.__cusePendingLink) { const l = window.__cusePendingLink; window.__cusePendingLink = null; window.cusePairLink(l); }
  });
}

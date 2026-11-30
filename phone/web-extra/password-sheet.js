// The phone-password sheet: opened when the laptop answers 428. Resolves {password, remember} or null.
// "Remember for 5 minutes" is sent to the laptop as grant:true with the proof; the phone keeps
// neither the password nor the proof after the request (transport.js).
export function passwordSheet({ error } = {}) {
  return new Promise((resolve) => {
    const el = (tag, props = {}, ...kids) => {
      const n = document.createElement(tag);
      for (const [k, v] of Object.entries(props)) k === 'class' ? (n.className = v) : k.startsWith('on') ? n.addEventListener(k.slice(2), v) : n.setAttribute(k, v);
      n.append(...kids.filter(Boolean));
      return n;
    };
    const pw = el('input', { class: 'input', type: 'password', autocomplete: 'current-password', 'aria-label': 'Phone password', placeholder: 'Phone password' });
    const remember = el('input', { type: 'checkbox' });
    const err = el('p', { class: 'err', role: 'alert' }, error || '');
    let done = false;
    const finish = (v) => { if (done) return; done = true; scrim.remove(); document.getElementById('app')?.removeAttribute('inert'); resolve(v); };
    const ok = el('button', { class: 'btn primary', type: 'button', onclick: () => pw.value ? finish({ password: pw.value, remember: remember.checked }) : pw.focus() }, 'Continue');
    const cancel = el('button', { class: 'btn', type: 'button', onclick: () => finish(null) }, 'Cancel');
    const box = el('div', { class: 'sheet', role: 'dialog', 'aria-modal': 'true', 'aria-label': 'Phone password' },
      el('div', { class: 'sheet-head' }, el('h2', {}, 'Phone password')),
      el('div', { class: 'phone-pw' },
        el('p', {}, 'This change needs the phone password you set at the laptop.'),
        pw, el('label', { class: 'chk' }, remember, 'Remember for 5 minutes'), err,
        el('div', { class: 'sheet-foot' }, ok, cancel)));
    const scrim = el('div', { class: 'scrim' }, box);
    scrim.addEventListener('keydown', (ev) => { if (ev.key === 'Enter') ok.click(); if (ev.key === 'Escape') finish(null); });
    (document.getElementById('layer') || document.body).append(scrim);
    setTimeout(() => pw.focus(), 50);
  });
}

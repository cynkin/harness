// A page the agent made, made safe to show on the phone (artifacts.js calls this through
// globalThis.cusePhoneSafeHtml): <meta http-equiv=refresh> and <base> are removed. The frame also has
// sandbox="" (no scripts), so what is left is only the page's text, styles and pictures.
const META_REFRESH = (n) => n.localName === 'meta' && /^\s*refresh\b/i.test(n.getAttribute('http-equiv') || '');

export function phoneSafeHtml(html) {
  const src = String(html == null ? '' : html);
  if (typeof DOMParser === 'function') {
    const doc = new DOMParser().parseFromString(src, 'text/html');   // parsed as a browser reads it
    for (const n of [...doc.querySelectorAll('meta, base')]) if (n.localName === 'base' || META_REFRESH(n)) n.remove();
    return '<!doctype html>' + doc.documentElement.outerHTML;
  }
  // Without a parser (tests): drop whole tags, skipping over quoted attribute values.
  const tag = (name) => new RegExp(`<${name}\\b(?:"[^"]*"|'[^']*'|[^>"'])*>`, 'gi');
  return src.replace(tag('base'), '').replace(tag('meta'), (m) => (/http-equiv\s*=\s*["']?\s*refresh/i.test(m) ? '' : m));
}

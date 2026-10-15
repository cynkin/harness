// The scraper's halves in the page (agent/scraper.py, agent/crawler.py): the
// page's repeated blocks, shown to a model as a sample each; every item of the
// block it chose, with the fields it named; and the links a list goes on by
// (its next page). Structure only: no words of any site here.
({
  // Groups of three or more siblings of one tag and class, with text in them:
  // a list of products, a table's rows, search results. The biggest first;
  // each group's items marked data-cuse-list="<n>" for apply() to find, and
  // given `scope`, a selector for the same items on the list's next page.
  candidates(most) {
    const sig = el => el.tagName + '.' + [...el.classList].sort().join('.');
    const shown = el => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
    const groups = [];
    for (const parent of document.querySelectorAll('body, body *')) {
      if (parent.children.length < 3) continue;
      const bySig = new Map();
      for (const kid of parent.children) {
        if (!shown(kid) || /^(SCRIPT|STYLE|NOSCRIPT|TEMPLATE|svg)$/i.test(kid.tagName)) continue;
        const s = sig(kid);
        if (!bySig.has(s)) bySig.set(s, []);
        bySig.get(s).push(kid);
      }
      for (const items of bySig.values()) {
        if (items.length < 3) continue;
        const text = items.reduce((n, i) => n + (i.innerText || '').trim().length, 0);
        if (text < items.length * 8) continue;
        groups.push({items, text});
      }
    }
    groups.sort((a, b) => b.text - a.text);
    document.querySelectorAll('[data-cuse-list]').forEach(e => e.removeAttribute('data-cuse-list'));
    const keep = ['class', 'href', 'src', 'alt', 'title', 'datetime', 'aria-label', 'value', 'content'];
    const sample = el => {
      const copy = el.cloneNode(true);
      copy.querySelectorAll('script, style, noscript, svg, template, iframe').forEach(e => e.remove());
      for (const e of [copy, ...copy.querySelectorAll('*')]) {
        for (const a of [...e.attributes]) {
          if (a.name === 'data-cuse-list' || (!keep.includes(a.name) && !a.name.startsWith('data-')))
            e.removeAttribute(a.name);
          else if (a.value.length > 80) e.setAttribute(a.name, a.value.slice(0, 80));
        }
      }
      return copy.outerHTML.replace(/\s+/g, ' ').slice(0, 1800);
    };
    return groups.slice(0, most).map((g, n) => {
      g.items.forEach(i => i.setAttribute('data-cuse-list', String(n)));
      // What follows an item when it is no item itself: a table whose rows
      // come in pairs (Hacker News: the title's row, then its points' row).
      const after = g.items[0].nextElementSibling;
      return {list: n, count: g.items.length, tag: g.items[0].tagName.toLowerCase(),
              scope: this.css(g.items[0].parentElement) + ' > ' + this.css(g.items[0]),
              first: sample(g.items[0]), second: sample(g.items[1]),
              after: after && sig(after) !== sig(g.items[0]) ? sample(after).slice(0, 900) : null};
    });
  },

  // An element as a selector: its tag and classes.
  css(el) {
    return el.tagName.toLowerCase() + [...el.classList].map(c => '.' + CSS.escape(c)).join('');
  },

  // Every item of a list, one row each, {field name: text or attribute}: list
  // `where` as candidates() marked it, or a `scope` selector (a later page).
  // A selector starting "+" is looked for in the element right after the item.
  apply(where, fields) {
    const clean = v => (v == null ? null : String(v).replace(/\s+/g, ' ').trim() || null);
    let items = [];
    try {
      items = [...document.querySelectorAll(typeof where === 'number' ? `[data-cuse-list="${where}"]` : where)];
    } catch (e) { items = []; }
    return items.map(item => {
      const row = {};
      for (const f of fields) {
        let root = item, sel = (f.selector || '').trim();
        if (sel.startsWith('+')) { root = item.nextElementSibling; sel = sel.slice(1).trim(); }
        let els = [];
        try { els = !root ? [] : sel ? [...root.querySelectorAll(sel)] : [root]; } catch (e) { els = []; }
        const a = f.attribute;
        const take = el => clean(!a ? el.innerText : (a === 'href' || a === 'src') ? (el[a] || el.getAttribute(a))
                                                                                  : el.getAttribute(a));
        // Several matches (a quote's tags): all of them, once each; a link or
        // an image: the first.
        const got = [...new Set(els.map(take).filter(Boolean))];
        row[f.name] = !got.length ? null : (a === 'href' || a === 'src') ? got[0] : got.join(', ');
      }
      row.__whole__ = clean(item.innerText);
      return row;
    });
  },

  // The links a list may go on by: a link marked rel="next", then the short
  // links after the list (where pages are numbered), marked data-cuse-link.
  pager(n, most) {
    document.querySelectorAll('[data-cuse-link]').forEach(e => e.removeAttribute('data-cuse-link'));
    const items = [...document.querySelectorAll(`[data-cuse-list="${n}"]`)];
    const last = items[items.length - 1];
    const found = [...document.querySelectorAll('a[rel~="next"][href], link[rel~="next"][href]')];
    for (const a of document.querySelectorAll('a[href], button')) {
      const text = (a.innerText || a.getAttribute('aria-label') || '').trim();
      if (!text || text.length > 30 || (last && !(last.compareDocumentPosition(a) & Node.DOCUMENT_POSITION_FOLLOWING))
          || items.some(i => i.contains(a))) continue;
      found.push(a);
    }
    return [...new Set(found)].slice(0, most).map((a, i) => {
      a.setAttribute('data-cuse-link', String(i));
      return {link: i, text: (a.innerText || a.getAttribute('aria-label') || '').trim().slice(0, 30),
              href: a.href || null, rel: a.getAttribute('rel') || null};
    });
  },

  // Link `i` of pager(): a selector to find the same link on the next page
  // (its tag and classes, and those of the two nearest ancestors with any),
  // and its words.
  pathOf(i) {
    const a = document.querySelector(`[data-cuse-link="${i}"]`);
    if (!a) return null;
    const parts = [this.css(a)];
    for (let up = a.parentElement; up && parts.length < 3 && up !== document.body; up = up.parentElement)
      if (up.classList.length) parts.unshift(this.css(up));
    if (a.getAttribute('rel')) parts[parts.length - 1] += `[rel~="${CSS.escape(a.getAttribute('rel').split(' ')[0])}"]`;
    return {path: parts.join(' '), text: (a.innerText || a.getAttribute('aria-label') || '').trim()};
  },

  // The address the next-page link (pathOf's) goes to on this page, or null:
  // the link in the same place with the same words, or, when its words were a
  // page's number, the number `on` pages further.
  next(path, text, on) {
    let found = [];
    try { found = [...document.querySelectorAll(path)].filter(a => a.href); } catch (e) { return null; }
    const words = a => (a.innerText || a.getAttribute('aria-label') || '').trim();
    const want = /^\d+$/.test(text) ? String(Number(text) + on) : text;
    found = found.filter(a => words(a) === want);
    return found.length === 1 ? found[0].href : null;
  },

  // The page's own links, for the crawler: [{text, href}], once each.
  links(most) {
    const seen = new Set(), out = [];
    for (const a of document.querySelectorAll('a[href]')) {
      const text = (a.innerText || a.getAttribute('aria-label') || a.title || '').replace(/\s+/g, ' ').trim();
      const href = a.href.split('#')[0];
      if (!text || !/^(https?|file):/.test(href) || seen.has(href)) continue;
      seen.add(href);
      out.push({text: text.slice(0, 80), href});
      if (out.length >= most) break;
    }
    return out;
  },
})

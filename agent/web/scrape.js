// The scraper's two halves in the page (agent/scraper.py): the page's repeated
// blocks, shown to a model as a sample each; then every item of the block it
// chose, with the fields it named. Structure only: no words of any site here.
({
  // Groups of three or more siblings of one tag and class, with text in them:
  // a list of products, a table's rows, search results. The biggest first;
  // each group's items marked data-cuse-list="<n>" for apply() to find.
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
              first: sample(g.items[0]), second: sample(g.items[1]),
              after: after && sig(after) !== sig(g.items[0]) ? sample(after).slice(0, 900) : null};
    });
  },

  // Every item of list `n`: one row each, {field name: text or attribute}.
  // A selector starting "+" is looked for in the element right after the item.
  apply(n, fields) {
    const clean = v => (v == null ? null : String(v).replace(/\s+/g, ' ').trim() || null);
    return [...document.querySelectorAll(`[data-cuse-list="${n}"]`)].map(item => {
      const row = {};
      for (const f of fields) {
        let root = item, sel = (f.selector || '').trim(), el = null;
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
})

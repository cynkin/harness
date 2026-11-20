// The theme before first paint, so a dark window never flashes white. (Not a module: runs at once.)
try {
  var t = JSON.parse(localStorage.getItem('cuse.theme'));
  if (['light', 'dark', 'rose-light', 'rose-dark', 'pink-dark', 'green-dark', 'green-light', 'violet-dark', 'amber-dark', 'ocean-light', 'ledger-light', 'ledger-dark'].includes(t)) document.documentElement.dataset.theme = t;
  if (JSON.parse(localStorage.getItem('cuse.reduce-motion'))) document.documentElement.classList.add('reduce-motion');
} catch (e) { /* storage may be off */ }

// The theme before first paint, so a dark window never flashes white. (Not a module: runs at once.)
try {
  var t = JSON.parse(localStorage.getItem('cuse.theme'));
  if (['light', 'dark', 'pink-dark', 'green-dark', 'green-light', 'violet-dark', 'amber-dark', 'ocean-light'].includes(t)) document.documentElement.dataset.theme = t;
} catch (e) { /* storage may be off */ }

// The theme before first paint, so a dark window never flashes white. (Not a module: runs at once.)
try {
  var t = JSON.parse(localStorage.getItem('cuse.theme'));
  if (t === 'light' || t === 'dark') document.documentElement.dataset.theme = t;
} catch (e) { /* storage may be off */ }

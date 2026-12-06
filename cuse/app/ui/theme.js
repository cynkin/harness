// The theme before first paint, so a dark window never flashes white. (Not a module: runs at once.)
// Two themes remain: light and dark. A saved name from the removed themes falls back to its
// kind (dark ones to dark, light ones to light); anything else follows the system.
try {
  var t = JSON.parse(localStorage.getItem('cuse.theme'));
  var k = t === 'light' || t === 'dark' ? t
    : typeof t === 'string' && (t === 'black' || t === 'black2' || /-dark$/.test(t)) ? 'dark'
    : typeof t === 'string' && /-light$/.test(t) ? 'light' : null;
  if (k) document.documentElement.dataset.theme = k;
  // The frame style (docs/designs/app-site-design.md, section 4): Steps unless Frames was chosen.
  document.documentElement.dataset.frame = JSON.parse(localStorage.getItem('cuse.frame')) === 'frames' ? 'frames' : 'steps';
  document.documentElement.dataset.layout = JSON.parse(localStorage.getItem('cuse.layout')) === 'rail' ? 'rail' : 'sidebar';
  if (JSON.parse(localStorage.getItem('cuse.reduce-motion'))) document.documentElement.classList.add('reduce-motion');
} catch (e) { /* storage may be off */ }

// The theme before first paint, so a dark window never flashes white. (Not a module: runs at once.)
// Two themes remain: light and dark. A saved name from the removed themes falls back to its
// kind (dark ones to dark, light ones to light); anything else follows the system.
try {
  var t = JSON.parse(localStorage.getItem('cuse.theme'));
  var k = t === 'light' || t === 'dark' ? t
    : typeof t === 'string' && (t === 'black' || t === 'black2' || /-dark$/.test(t)) ? 'dark'
    : typeof t === 'string' && /-light$/.test(t) ? 'light' : null;
  if (k) document.documentElement.dataset.theme = k;
  // The frame style (docs/designs/app-site-design.md, section 4): Frames unless Steps was chosen.
  document.documentElement.dataset.frame = JSON.parse(localStorage.getItem('cuse.frame')) === 'steps' ? 'steps' : 'frames';
  document.documentElement.dataset.layout = JSON.parse(localStorage.getItem('cuse.layout')) === 'rail' ? 'rail' : 'sidebar';
  // The look chosen last (look.js, docs/designs/app-looks.md); a second window keeps its own.
  if (location.pathname === '/' && !/[?&]beside=1/.test(location.search) && JSON.parse(localStorage.getItem('cuse.look')) === 'classic') location.replace('/classic/' + location.search + location.hash);
  if (JSON.parse(localStorage.getItem('cuse.reduce-motion'))) document.documentElement.classList.add('reduce-motion');
} catch (e) { /* storage may be off */ }

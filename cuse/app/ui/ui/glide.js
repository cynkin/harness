// One highlight that glides between the rows of a list (menus, selects, the settings' pages): the
// list draws it (look.css, ::before) at --y, --h high. It jumps to the first row and glides after.
export function glide(list, row) {
  if (!row) return;
  const at = row.offsetTop, h = row.offsetHeight;
  if (!h) return;
  list.style.setProperty('--y', `${at}px`);
  list.style.setProperty('--h', `${h}px`);
  if (list.dataset.glide === 'on') return;
  list.dataset.glide = 'set';
  requestAnimationFrame(() => { list.dataset.glide = 'on'; });
}

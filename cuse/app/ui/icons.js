// The app's line icons (v5, 18 Nov): one set drawn for this app on a 20-unit grid with a 2-unit
// safe margin, round caps and joins, and a stroke that stays 1.5 device pixels at any size
// (non-scaling stroke), so a 14, 16 or 20 px icon has the same weight. Static, trusted markup.
const P = {
  // making and finding
  minus: '<path d="M4 10h12"/>',
  plus: '<path d="M10 4v12M4 10h12"/>',
  search: '<circle cx="8.75" cy="8.75" r="4.75"/><path d="M12.25 12.25L16 16"/>',
  tasks: '<path d="M7.5 5.5h8.5M7.5 10h8.5M7.5 14.5h5.5"/><circle cx="4.25" cy="5.5" r=".9"/><circle cx="4.25" cy="10" r=".9"/><circle cx="4.25" cy="14.5" r=".9"/>',
  list: '<path d="M8.5 5.5H16M8.5 10H16M8.5 14.5H16"/><path d="M3.5 5.5l1 1 1.75-2M3.5 10l1 1 1.75-2"/><circle cx="4.75" cy="14.5" r=".75"/>',
  command: '<path d="M7.5 7.5h5v5h-5z"/><path d="M7.5 7.5V6A1.75 1.75 0 1 0 5.75 7.75H7.5M12.5 7.5V6a1.75 1.75 0 1 1 1.75 1.75H12.5M7.5 12.5V14a1.75 1.75 0 1 1-1.75-1.75H7.5M12.5 12.5V14a1.75 1.75 0 1 0 1.75-1.75H12.5"/>',
  // places
  // A gear with eight square teeth and a wide hub: it must not read as a sun or a star.
  settings: '<path d="M8.06 4.85 L8.53 2.75 L11.47 2.75 L11.94 4.85 L12.27 4.99 L14.09 3.83 L16.17 5.91 L15.01 7.73 L15.15 8.06 L17.25 8.53 L17.25 11.47 L15.15 11.94 L15.01 12.27 L16.17 14.09 L14.09 16.17 L12.27 15.01 L11.94 15.15 L11.47 17.25 L8.53 17.25 L8.06 15.15 L7.73 15.01 L5.91 16.17 L3.83 14.09 L4.99 12.27 L4.85 11.94 L2.75 11.47 L2.75 8.53 L4.85 8.06 L4.99 7.73 L3.83 5.91 L5.91 3.83 L7.73 4.99Z"/><circle cx="10" cy="10" r="2.6"/>',
  gauge: '<path d="M3.5 13.5a6.5 6.5 0 1 1 13 0"/><path d="M10 13.5l3-4"/><circle cx="10" cy="13.5" r="1"/><path d="M5.4 9.2l.9.6M10 6.5v1M14.6 9.2l-.9.6"/>',
  panelLeft: '<rect x="3" y="4" width="14" height="12" rx="2"/><path d="M8 4v12"/>',
  panelRight: '<rect x="3" y="4" width="14" height="12" rx="2"/><path d="M12 4v12"/>',
  // v4 frame (app-v4.md, section 2): the bar's Layout button, and the sidebar footer's Plugins and Settings.
  layout: '<rect x="2.5" y="3.5" width="15" height="13" rx="2.5"/><path d="M12 3.5v13M12 10h5.5"/>',
  grid4: '<rect x="3" y="3" width="5.75" height="5.75" rx="1.25"/><rect x="11.25" y="3" width="5.75" height="5.75" rx="1.25"/><rect x="3" y="11.25" width="5.75" height="5.75" rx="1.25"/><rect x="11.25" y="11.25" width="5.75" height="5.75" rx="1.25"/>',
  sliders: '<path d="M3.5 5.5h13M3.5 10h13M3.5 14.5h13"/><circle cx="7.5" cy="5.5" r="1.75" fill="currentColor"/><circle cx="13" cy="10" r="1.75" fill="currentColor"/><circle cx="6.25" cy="14.5" r="1.75" fill="currentColor"/>',
  app: '<rect x="3" y="4" width="14" height="12" rx="2"/><path d="M3 7.5h14"/>',
  // states
  check: '<path d="M4.5 10.5l3.5 3.5 7.5-8"/>',
  x: '<path d="M5.5 5.5l9 9M14.5 5.5l-9 9"/>',
  alert: '<path d="M10 3.5l7 12.25H3z"/><path d="M10 8.25v3.25"/><circle cx="10" cy="13.75" r=".4"/>',
  info: '<circle cx="10" cy="10" r="6.75"/><path d="M10 9.25v4"/><circle cx="10" cy="6.75" r=".4"/>',
  question: '<circle cx="10" cy="10" r="6.75"/><path d="M8 8.1a2.05 2.05 0 0 1 4 .4c0 1.5-2 1.6-2 3"/><circle cx="10" cy="13.75" r=".4"/>',
  shield: '<path d="M10 3l5.75 2.25v4.2c0 3.5-2.4 6.1-5.75 7.3-3.35-1.2-5.75-3.8-5.75-7.3v-4.2z"/><path d="M7.75 10l1.6 1.6 2.9-3.1"/>',
  spark: '<path d="M10 3.5l1.6 4.9 4.9 1.6-4.9 1.6-1.6 4.9-1.6-4.9L3.5 10l4.9-1.6z"/>',
  dot: '<circle cx="10" cy="10" r="2"/>',
  dots: '<circle cx="5" cy="10" r=".6"/><circle cx="10" cy="10" r=".6"/><circle cx="15" cy="10" r=".6"/>',
  // run control
  play: '<path d="M7 4.75v10.5L15.5 10z"/>',
  pause: '<path d="M7.5 5v10M12.5 5v10"/>',
  stop: '<rect x="5" y="5" width="10" height="10" rx="2"/>',
  mic: '<rect x="7.5" y="3" width="5" height="9" rx="2.5"/><path d="M4.75 9.5a5.25 5.25 0 0 0 10.5 0M10 14.75V17"/>',
  send: '<path d="M10 16V4.5M5 9.5l5-5 5 5"/>',
  undo: '<path d="M7 5L3.75 8.25 7 11.5"/><path d="M3.75 8.25h7.5a4.25 4.25 0 0 1 0 8.5H9"/>',
  clock: '<circle cx="10" cy="10" r="6.75"/><path d="M10 6.25V10l2.5 1.75"/>',
  calendar: '<rect x="3.5" y="4.75" width="13" height="11.5" rx="2"/><path d="M3.5 8.5h13M7 3.25v3M13 3.25v3"/>',
  // things
  file: '<path d="M5.25 3.25h6l3.5 3.5v10H5.25z"/><path d="M11.25 3.25v3.5h3.5"/>',
  // the document viewer (doc-viewer.md): long lines wrap, onto the stage and back, the page's width, a picture, a passage
  files: '<path d="M4 5.5h12M4 10h12M4 14.5h12"/>',
  wrap: '<path d="M3.5 5.5h13M3.5 10h10.25a2.5 2.5 0 0 1 0 5H11M12.75 13l-2 2 2 2M3.5 15H7"/>',
  expand: '<path d="M11.75 3.75h4.5v4.5M16.25 3.75L11.5 8.5M8.25 16.25h-4.5v-4.5M3.75 16.25L8.5 11.5"/>',
  shrink: '<path d="M16.25 8.25h-4.5v-4.5M11.75 8.25L16.5 3.5M3.75 11.75h4.5v4.5M8.25 11.75L3.5 16.5"/>',
  fitWidth: '<path d="M3.5 4.5v11M16.5 4.5v11M6 10h8M8 8l-2 2 2 2M12 8l2 2-2 2"/>',
  image: '<rect x="3" y="4" width="14" height="12" rx="2"/><circle cx="7.25" cy="8" r="1.25"/><path d="M3.5 14.25l3.75-3.5 2.5 2.25 3.25-3.5 3.75 3.75"/>',
  quote: '<path d="M4 5.25h12v8.25H9.5L6.25 16.5v-3H4z"/><path d="M7 8.25h6M7 10.75h3.5"/>',
  paperclip: '<path d="M14.5 9.5l-5.2 5.2a3.25 3.25 0 01-4.6-4.6l5.6-5.6a2.1 2.1 0 013 3l-5.5 5.5a1 1 0 01-1.4-1.4l5-5"/>',
  fileEdit: '<path d="M9 16.75H5.25V3.25h6l3.5 3.5v2.5"/><path d="M11.25 3.25v3.5h3.5M11.5 16.75l.5-2 4-4 1.5 1.5-4 4z"/>',
  folderPlus: '<path d="M3 6a1.25 1.25 0 0 1 1.25-1.25H8l1.75 1.75h6A1.25 1.25 0 0 1 17 7.75v7A1.25 1.25 0 0 1 15.75 16H4.25A1.25 1.25 0 0 1 3 14.75z"/><path d="M10 9v4.5M7.75 11.25h4.5"/>',
  puzzle: '<path d="M8 3.5h4v2a1.5 1.5 0 0 0 3 0v-.5h1.5v4h-1a1.5 1.5 0 0 0 0 3h1v4.5H12v-1a1.5 1.5 0 0 0-3 0v1H4.5V12h1a1.5 1.5 0 0 0 0-3h-1V5H8z"/>',
  folder: '<path d="M3 6a1.25 1.25 0 0 1 1.25-1.25H8l1.75 1.75h6A1.25 1.25 0 0 1 17 7.75v7A1.25 1.25 0 0 1 15.75 16H4.25A1.25 1.25 0 0 1 3 14.75z"/>',
  terminal: '<rect x="3" y="4" width="14" height="12" rx="2"/><path d="M6.5 8.25L8.75 10 6.5 11.75M10.5 12.5h3"/>',
  globe: '<circle cx="10" cy="10" r="6.75"/><path d="M3.25 10h13.5M10 3.25c1.9 1.9 2.75 4.25 2.75 6.75S11.9 14.85 10 16.75M10 3.25C8.1 5.15 7.25 7.5 7.25 10s.85 4.85 2.75 6.75"/>',
  cursor: '<path d="M5 4l10 5-4.25 1.5L9 15z"/>',
  type: '<rect x="3" y="6" width="14" height="8" rx="2"/><path d="M6.5 10h3.5M13 8.25v3.5"/>',
  eye: '<path d="M2.75 10S5.5 5 10 5s7.25 5 7.25 5-2.75 5-7.25 5-7.25-5-7.25-5z"/><circle cx="10" cy="10" r="2.25"/>',
  note: '<path d="M4 16l.75-3 8.5-8.5 2.25 2.25-8.5 8.5z"/><path d="M11.5 6.25l2.25 2.25"/>',
  key: '<circle cx="7" cy="12.75" r="3.25"/><path d="M9.3 10.45L16 3.75M13.25 6.5l2 2M11.5 8.25l1.5 1.5"/>',
  scroll: '<path d="M6.5 3.5h8v10.25a2.25 2.25 0 0 1-2.25 2.25H5.75"/><path d="M6.5 3.5a2 2 0 0 0-2 2v1h2M5.75 16a2.25 2.25 0 0 0 2.25-2.25V12.5H3.5v1.25A2.25 2.25 0 0 0 5.75 16"/><path d="M9.5 7h3M9.5 9.75h3"/>',
  pin: '<path d="M7.25 3.5h5.5M8 3.5v4.25L5.5 10.5h9L12 7.75V3.5M10 10.5v6"/>',
  bookmark: '<path d="M6 3.5h8v13l-4-3-4 3z"/>',
  book: '<path d="M10 5.5c-1.5-1.25-3.5-1.75-6.5-1.5v11c3-.25 5 .25 6.5 1.5 1.5-1.25 3.5-1.75 6.5-1.5V4c-3-.25-5 .25-6.5 1.5zM10 5.5v11"/>',
  layers: '<path d="M10 3.5l7 3.75-7 3.75-7-3.75z"/><path d="M3 10.75l7 3.75 7-3.75"/>',
  branch: '<circle cx="6" cy="5" r="1.75"/><circle cx="6" cy="15" r="1.75"/><circle cx="14" cy="7.5" r="1.75"/><path d="M6 6.75v6.5M14 9.25c0 2.75-3 3.25-7 4.5"/>',
  cpu: '<rect x="5.5" y="5.5" width="9" height="9" rx="1.5"/><path d="M8 3v2.5M12 3v2.5M8 14.5V17M12 14.5V17M3 8h2.5M3 12h2.5M14.5 8H17M14.5 12H17"/>',
  sun: '<circle cx="10" cy="10" r="3.25"/><path d="M10 2.75v1.5M10 15.75v1.5M17.25 10h-1.5M4.25 10h-1.5M15.1 4.9l-1.05 1.05M5.95 14.05L4.9 15.1M15.1 15.1l-1.05-1.05M5.95 5.95L4.9 4.9"/>',
  retry: '<path d="M15.75 10a5.75 5.75 0 1 1-1.7-4.07"/><path d="M15.75 3.75v3.5h-3.5"/>',
  pencil: '<path d="M12.75 4.25l3 3L7.5 15.5l-3.75.75.75-3.75z"/>',
  copy: '<rect x="7" y="7" width="9.25" height="9.25" rx="1.75"/><path d="M13 7V5.5a1.75 1.75 0 0 0-1.75-1.75H5.5A1.75 1.75 0 0 0 3.75 5.5v5.75A1.75 1.75 0 0 0 5.5 13H7"/>',
  trash: '<path d="M3.75 5.75h12.5M8 5.75V4h4v1.75M5.5 5.75l.75 10.5h7.5l.75-10.5M8.5 9v4.5M11.5 9v4.5"/>',
  download: '<path d="M10 3.5v9M6 8.75l4 4 4-4M4 16.25h12"/>',
  external: '<path d="M11.5 3.75h4.75V8.5M16.25 3.75L9.5 10.5M14 11.5v3.25A1.25 1.25 0 0 1 12.75 16h-7.5A1.25 1.25 0 0 1 4 14.75v-7.5A1.25 1.25 0 0 1 5.25 6H8.5"/>',
  // research (research-pane.md): a page under a lens, a crawl's linked pages, a dataset, a link
  research: '<path d="M10 16.75H4.75V3.25h6l3.25 3.25V8.5"/><path d="M10.75 3.25V6.5H14"/><circle cx="13.25" cy="12.75" r="2.5"/><path d="M15.1 14.6l1.9 1.9"/>',
  crawl: '<circle cx="5" cy="5" r="1.75"/><circle cx="15" cy="6.5" r="1.75"/><circle cx="7.5" cy="15" r="1.75"/><circle cx="15.25" cy="15.25" r="1.25"/><path d="M6.7 5.3l6.6 1M5.5 6.7l1.5 6.6M9.25 15.1h4.75M15.05 8.25l.15 5.75"/>',
  table: '<rect x="3" y="4" width="14" height="12" rx="1.75"/><path d="M3 8h14M3 12h14M8 8v8"/>',
  link: '<path d="M8.75 11.25a3 3 0 0 0 4.25 0l2.5-2.5a3 3 0 0 0-4.25-4.25l-.9.9"/><path d="M11.25 8.75a3 3 0 0 0-4.25 0l-2.5 2.5a3 3 0 0 0 4.25 4.25l.9-.9"/>',
  // direction
  chevronLeft: '<path d="M12 5l-5 5 5 5"/>',
  chevronRight: '<path d="M8 5l5 5-5 5"/>',
  chevronUp: '<path d="M5 12l5-5 5 5"/>',
  chevronDown: '<path d="M5 8l5 5 5-5"/>',
  arrowDown: '<path d="M10 4v12M5 11l5 5 5-5"/>',
  arrowUp: '<path d="M10 16V4M5 9l5-5 5 5"/>',
  // A solid return arrow (the composer's send): filled, no stroke.
  enter: '<path fill="currentColor" stroke="none" d="M15.5 3.75a1 1 0 0 1 1 1v5.5a3.25 3.25 0 0 1-3.25 3.25H7.41l2.3 2.29a1 1 0 0 1-1.42 1.42l-4-4a1 1 0 0 1 0-1.42l4-4a1 1 0 1 1 1.42 1.42L7.41 11.5h5.84c.69 0 1.25-.56 1.25-1.25v-5.5a1 1 0 0 1 1-1z"/>',
  arrowLeft: '<path d="M16 10H4M9 5l-5 5 5 5"/>',
  arrowRight: '<path d="M4 10h12M11 5l5 5-5 5"/>',
};

export function icon(name, cls = '') {
  const t = document.createElement('template');
  t.innerHTML = `<svg class="icon ${cls}" viewBox="0 0 20 20" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">${P[name] || P.dot}</svg>`;
  const svg = t.content.firstChild;
  // One weight at every size: the stroke is measured in screen pixels, not grid units.
  for (const s of svg.children) s.setAttribute('vector-effect', 'non-scaling-stroke');
  return svg;
}

export const ICONS = Object.keys(P);

/** The cuse mark (docs/designs/app-site-design.md, section 2): a solid left half disc and an
 * outlined right half, raised apart. In currentColor (--mark). */
export function logo(cls = 'logo') {
  const t = document.createElement('template');
  t.innerHTML = `<svg class="${cls}" viewBox="8 8 92 92" width="18" height="18" aria-hidden="true" focusable="false"><path d="M48 18A36 36 0 0 0 48 90Z" fill="currentColor"/><path d="M56 13.5A33 33 0 0 1 56 79.5Z" fill="none" stroke="currentColor" stroke-width="7"/></svg>`;
  return t.content.firstChild;
}

# The app's old and new look, side by side (24 Dec 2026)

The owner asked for a new look of the app, a way back to the old one inside the app, and two
windows at once to compare them.

## How it works

- The new look is `cuse/app/ui`, served at `/`. The old one is frozen in `cuse/app/ui/classic`,
  served at `/classic/`. That folder holds only the files that differ: any other file comes from
  `cuse/app/ui` (`server.ui_file`; the mock server uses the same rule). **Before a file of the new
  look is changed so that the old look would change too, its old version is copied to `classic/`.**
- The new look's styles are in `look.css`, loaded after the shared `app.css` by its `index.html` only.
- `views/looks.js`: the section in Settings > Appearance and the two commands in Ctrl+K, one file for both looks.
- `ui/look.js`: `switchLook` (this window, Ctrl+Shift+L), `openBeside` (a second window).
  A switch keeps the task, the page and a half-written note. The look chosen last opens at the next
  start (`cuse.look` in the browser storage; `theme.js` redirects before the first paint).
- The second window is a page of the same server, so both show the same tasks live. It has
  `beside=1` in its address: it neither follows nor changes the look the app opens with. One at a
  time; asked again, the open one is reused. The two are placed on the halves of the screen.
  Closing the second stops nothing; closing the first ends the app.
- Shells: `cuse/app/window.py` (`Api.open_beside`) and `desktop/src-tauri/src/main.rs`
  (`cuse-open-beside`, only the words `new` and `classic`). In a browser it opens a tab.
- A release bundles both looks (`packaging/minify_ui.ps1`).

Not chosen: two servers (two apps over one home would both own its runs), and a switch in CSS only
(the new look also changes the views).

## Done when

- `/classic/` serves the old look, falls back to shared files, and lets no path out of the UI folder.
- A switch keeps the place and the note, and holds at the next start; a second window changes neither.
- Every file each look asks for exists.
- Closing the second window ends no run.
- Both looks can be reached by a visible control and by keyboard.
- Seen in the real development window, two at once.
- The desktop shell is built and tried (no Rust on the owner's laptop: build on `buildpc`).

## Open

- The desktop shell compiles (24 Dec, on `buildpc`); its second window has not been tried.
- When the old look can go: the owner says.

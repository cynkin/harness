# Shipping the app so it is hard to take apart (15 Nov 2026)

The owner wants the installer hard to reverse-engineer.

## What is true today

- The repository is private. The licence file is MIT; that matters only for what is published.
- The installer holds a PyInstaller one-folder build. PyInstaller stores Python bytecode
  (`.pyc`) in an archive. Free tools unpack it and turn it back into near-original source in
  minutes. The UI is plain HTML, CSS and JavaScript, readable as it is. The Tauri shell is
  compiled Rust and is the only part that is already hard to read.
- **Nothing makes a program that runs on someone's PC impossible to reverse-engineer.** The
  aim is to raise the cost from minutes to weeks, and to keep the things that matter (keys,
  anything secret) out of the app altogether.

## Decision

1. **Compile the Python to native code with Nuitka** in place of PyInstaller. Nuitka turns
   `cuse/` and `agent/` into C and then into one native binary; there is no bytecode to unpack
   and no source to recover, only machine code. Free, no recurring cost. Build time goes from
   one minute to ten or twenty, and it needs the C compiler that is already installed (Visual
   Studio Build Tools).
   - `--standalone`, not `--onefile` (one-file unpacks itself to a temp folder on every start
     and antivirus tools dislike it).
   - `--include-package=cuse,agent`, `--include-data-dir` for `cuse/app/ui`, `--python-flag=no_docstrings,no_asserts`
     so the docstrings (which explain the design) are not in the binary.
   - Third-party packages stay as they are; they are public anyway.
2. **Minify the UI** at build time (`esbuild --minify --bundle` into one file, no source maps).
   The source in the repo stays unbundled; the dev shell keeps serving it as files.
3. **Strip what explains the design from the installer:** no `docs/`, no tests, no bench, no
   `skills/` beyond the ones meant to ship, no `.pyc`, no `.py`.
4. **No secrets in the app.** There are none today (keys are the user's, stored with DPAPI).
   Keep it so: nothing that must stay secret may ever be shipped, compiled or not.
5. **The prompts and the tool descriptions cannot be hidden.** They are sent to the model
   provider on every call and anyone can read them off the wire with a proxy. Do not spend
   effort hiding them.
6. **Licence:** an app shipped closed should not carry MIT terms in the installer, since MIT
   lets anyone copy and resell it. Before publishing, the owner chooses: keep MIT (and accept
   that obfuscation is then only a speed bump, since the licence already allows copying), or
   ship the binary under a short proprietary end-user licence and keep the source private.
   **This is the owner's decision and is open.**

Not chosen: PyArmor (its free tier is limited and its protection of whole apps is a paid,
recurring licence); VMProtect and Themida (paid, and they trigger antivirus); rewriting the
harness in Rust (months).

## Code signing

Unchanged from `docs/designs/app.md`: unsigned for now, the download page gives the SHA-256.
Nuitka binaries without a signature are flagged by some antivirus tools more often than
PyInstaller's; test the build on VirusTotal before publishing and say what it shows.

## Work

- `packaging/build_server_nuitka.ps1` beside the PyInstaller script (kept as the fast dev
  build). `desktop/build.ps1 -Release` uses Nuitka and the minified UI.
- `packaging/minify_ui.ps1` (esbuild as a single downloaded binary, no Node project).
- The frozen server must still answer the handshake in `docs/designs/app.md` and find its UI.

Built (16 Nov): as above, plus `packaging/check_server.py` (handshake, token, UI smoke check)
and `desktop/build.ps1 -KeepServer`. Departures: winocr is a module, so it is included with
`--include-module`; third-party packages are compiled too (none failed, none excluded); the
page-injected `agent/web/observe.js` ships beside the UI as it is (it is not part of the UI).
Results in `docs/status/release-build.md`.

Built (16 Nov, trim): only `cuse/` and `agent/` (and the standard library, as bytecode inside the
exe) go through Nuitka; the third-party libraries ship as `.pyc` in `site-packages/` beside the exe
(`packaging/site_bundle.py`, chosen by a real import of the server, every tool module and the
lazily imported libraries; `server_entry.py` puts the folder on `sys.path` and sets `sys.frozen`).
Packages the harness never imports (laya, torch, tokenizers, hf_xet, huggingface_hub, numpy ...)
are left out. Server folder 436 MB to 114 MB (exe 338 MB to 19 MB). No `.py` or `.pyc` of `cuse/`
or `agent/` ships. `-Variant all` (everything compiled, same trim) is kept: 188 MB. A hidden
`--selftest` flag proves a build can load its tools.

## Done when

- The release installer contains no `.py`, no `.pyc`, no PyInstaller archive, no docstrings
  (`strings` on the binary finds none of three chosen docstring sentences), and one minified
  JS file.
- The built app passes the same checks as today: window opens, server starts, token is
  enforced, a real task runs, no process is left behind.
- Size and start time are recorded beside the PyInstaller numbers.

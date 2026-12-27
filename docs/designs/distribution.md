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
Results in `internal notes`.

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

## Updates (23 Nov 2026)

**Where things live.** The repository is private, so releases are published elsewhere: the
public Cloudflare R2 bucket `cuse`, served at `https://updates.cynkin.in/cuse/`. Each release puts
the NSIS installer there, then `latest.json` (the installer first, so the manifest never points at
a missing file). The shell's Tauri updater and the server both read
`https://updates.cynkin.in/cuse/latest.json`; neither needs any GitHub access.

**The manifest** is Tauri's `latest.json` with two more fields:

```json
{ "version": "0.1.2", "notes": "What changed", "pub_date": "2026-11-23T12:00:00Z",
  "critical": false, "min_version": "0.1.0",
  "platforms": { "windows-x86_64": { "url": "https://updates.cynkin.in/cuse/cuse_0.1.2_x64-setup.exe",
                                     "signature": "<contents of the .sig file>" } } }
```

**What the app does** (`cuse/app/updates.py`, `cuse/app/ui/ui/update.js`, the shell's
`install_on_request`):
- The server reads the manifest at start, when the window gets focus, and every three hours.
  Only the installed app checks: the shell passes `CUSE_APP_VERSION`, and `CUSE_UPDATE_URL` points
  at another manifest (a local file for checks). A checkout and the tests never reach the network.
- A newer release: a banner with "Update now" that can be dismissed (once per version).
- **Required** when the running version is below `min_version`, or the newer release is
  `critical`: a screen covers the whole app with only "Update now". Nothing behind it can be reached.
- The server enforces it as well: while an update is required, starting a run, resuming one and
  sending a message answer 426 with the reason, so an old page cannot skip the screen.
- "Update now" emits `cuse-update-now`; the shell checks, stops its server, downloads, verifies
  the signature against the public key in `tauri.conf.json`, installs and restarts. A tampered
  file is refused.
- A failed read (offline, nothing published yet) keeps the last answer; an offline PC is never
  locked out by a manifest it cannot read.

**Releasing** (`scripts/release.ps1`): raise `version` in `pyproject.toml`, then
`scripts\release.ps1 -Notes "..." [-Critical] [-MinVersion 0.1.2] -Upload`. It builds, signs,
writes `latest.json` with `critical` and `min_version`, and uploads with wrangler.

**Signing key (one time, by the owner).** The public key is already in `tauri.conf.json`, so a
key pair was made before. Use its private half; make a new pair only if it is lost, and then put
the new public key in `tauri.conf.json` (apps installed with the old key can no longer update
themselves and need one manual reinstall).
1. If there is no key: `npx tauri signer generate -w "$env:USERPROFILE\.tauri\cuse.key"` in
   `desktop\`, and choose a password. Keep the file outside the repository and back it up.
2. Before a build or release, in that terminal only:
   `$env:TAURI_SIGNING_PRIVATE_KEY = Get-Content "$env:USERPROFILE\.tauri\cuse.key" -Raw` and
   `$env:TAURI_SIGNING_PRIVATE_KEY_PASSWORD = "<the password>"`. The build reads these two;
   without them it stops at "signing the auto-update package" (the installers are still made).
3. The first time with `-Upload`, wrangler asks to log in to Cloudflare.
No session reads, prints, makes or commits this key.

**Re-read on start and on focus.** At start and whenever the window gets focus back, the page
reads `/api/state` (providers, keys saved, models, presets), the runs, the workspaces and the
update status again. The server reads `cuse.toml` on every `config()` call (no cache), also in the
frozen build.

Done when: the update tests pass (`tests/harness/test_app_updates.py`); a local fake manifest
with `critical: true` shows the blocking screen and the server answers 426 to a new run; a
non-critical one shows the banner; the shell compiles with `install_on_request`; a release with
the key set uploads a manifest the installed app reads.

## State on 7 Dec 2026 (job 7)

- **Built app's home.** The server seeds a new home itself: `cuse.app.store.ensure_home` writes
  `cuse.toml` and `policy.toml` from its own default text and, in a built app, copies the shipped
  skills (`defaults/skills` beside the server) when the home has no `skills` folder
  (`store.seed_skills`; the terminal path of `server_entry.py` calls the same function). The
  builds no longer ship the repository's own `cuse.toml` and `policy.toml`: they were never read,
  and they carry the owner's local settings. Proposals a run left in `skills/_proposed/` are not
  shipped either.
- **run_code in the built app.** `cuse/sandbox/site/cuse_tools.py` now ships beside
  `sitecustomize.py`. run_code still stays off in the built app, because it needs a plain Python
  interpreter (`cuse.code.python()`), which the frozen server is not. Using a Python found on the
  PC is a change to what the app runs and waits for the owner's word.
- **Links that open a new window** (`target=_blank`, `window.open`) go to the default browser;
  the main window and the approval overlay never make a second webview (`on_new_window`).
- **Updater.** Built on 23 Nov (section above): the public key is in `tauri.conf.json` and its
  private half exists outside the repository. No new key pair was made: a new pair would stop every
  installed app from updating itself. Signing and publishing stay the owner's
  (`docs/releasing.md`).
- **Licence: the owner's decision, still open.**
  - MIT: anyone may copy, change and resell the program; obfuscation then only slows that down.
  - A proprietary end-user licence: only the binary is licensed, copying and resale are not
    allowed, and `pyproject.toml`, the wheel and the installer's licence page must be changed first.

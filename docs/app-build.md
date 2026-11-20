# Building the desktop app

The app is two pieces: the cuse server (Python, frozen with PyInstaller into one folder) and a
small native window (Tauri 2, in `desktop/`). The window starts the server with
`--no-window --parent-pid <its pid>`, reads its `{"port", "token"}` line, and loads
`http://127.0.0.1:<port>/?token=...`. The server exits when the window's process is gone.

## Needs

- Python venv in `.venv` (PyInstaller is installed into it by the build).
- Node 22 + npm, Rust (rustup, MSVC toolchain).
- **Visual Studio Build Tools with the "Desktop development with C++" workload** (MSVC v143 and a
  Windows 10/11 SDK). Rust links with MSVC's `link.exe`; without it `cargo build` fails with
  "linker `link.exe` not found".
- WebView2 runtime (in Windows 11 already).

## Build (three commands)

    cd desktop
    npm install
    powershell -ExecutionPolicy Bypass -File build.ps1

`build.ps1` freezes the server (`packaging/build_server.ps1`, output `dist/cuse-server/`), then runs
`npm run tauri build`, which also downloads NSIS and WiX the first time. At the end it prints each
file with its size and SHA-256.

## Release build (compiled)

    powershell -ExecutionPolicy Bypass -File desktop\build.ps1 -Release

Uses `packaging/build_server_nuitka.ps1` in place of PyInstaller: Nuitka compiles `cuse/` and
`agent/` to native code (no `.py`, no `.pyc`, no docstrings of ours) into
`dist/cuse-server-release/`; the third-party libraries they use ship beside the exe as ordinary
bytecode in `site-packages/` (`packaging/site_bundle.py` picks them by a real import of the server,
every tool module and the lazily imported libraries). `-Variant all` compiles those too (bigger,
slower to build). The packages the harness never imports (laya, torch, tokenizers, numpy ...) are
left out either way. And
`packaging/minify_ui.ps1` replaces the UI inside it with one bundled, minified `app.js`, a
minified `app.css` and `index.html` (theme script inlined). esbuild is a single binary downloaded
into `packaging/tools/` (git-ignored). Nuitka is installed into `.venv`; the C compiler is Visual
Studio Build Tools. The server build takes about twenty minutes. `-KeepServer` reuses the server
folder already built and only rebuilds the shell and installers.
`.venv\Scripts\python.exe packaging\check_server.py <folder>\cuse-server.exe` checks a built
server: `--selftest` (a hidden flag of `packaging/server_entry.py`: imports `cuse.loop`, every tool
module and the lazily imported libraries, prints what failed), handshake time, token refused
without it, page and script load, `/api/doctor` runs its checks.

## What is produced

- `desktop/src-tauri/target/release/cuse.exe` — the shell, runnable in place (it finds the server in
  `target/release/server/`).
- `desktop/src-tauri/target/release/bundle/nsis/cuse_<version>_x64-setup.exe` — installer,
  per-machine (asks for admin), Start-menu shortcut, uninstaller in Apps.
- `desktop/src-tauri/target/release/bundle/msi/cuse_<version>_x64_en-US.msi` — the same as an MSI.

The installed app keeps its settings, keys and runs in `%APPDATA%\cuse`; the server's log is in
`%LOCALAPPDATA%\dev.cuse.app\logs\server.log`.

The server folder is bundled as a Tauri *resource* (`server/`), not a sidecar ("external binary"):
a sidecar is one file, and a one-folder PyInstaller build is a folder (it starts faster and draws
fewer antivirus false alarms than one-file).

## Development window

    .venv\Scripts\python.exe -m cuse.app

That opens the interface in a pywebview window over the same server, with no build.

## Unsigned

Nothing is code-signed. On first run of the installer, SmartScreen shows "Windows protected your
PC" with an unknown publisher; "More info" then "Run anyway" continues. Signing needs a code-signing
certificate (set `bundle.windows.certificateThumbprint` or a `signCommand` in
`desktop/src-tauri/tauri.conf.json`); reputation then builds over downloads.

## Making a release

1. Bump `version` in `pyproject.toml` (the build passes it to Tauri; the shell's `Cargo.toml`
   version is cosmetic).
2. Run `desktop/build.ps1`.
3. Publish the `.exe` and `.msi` with the SHA-256 lines it printed.

## An updater, later

Tauri's updater plugin would need: a signing key pair (`tauri signer generate`, public key in
`tauri.conf.json`, private key kept off the repo), `createUpdaterArtifacts` turned on in the bundle
config, an HTTPS place that serves a small JSON (version, notes, URL and signature per platform),
and the updater permission given to the shell, not to the page.

## Releasing an update (W14, 21 Nov 2026)

One time:
1. `npx tauri signer generate -w %USERPROFILE%\.tauri\cuse.key` in `desktop\`. Keep the private
   key and its password to yourself (never the repo). Paste the **public** key into
   `desktop/src-tauri/tauri.conf.json` → `plugins.updater.pubkey`.
2. Cloudflare: R2 → Create bucket `cuse-updates` (Standard class). Settings → Custom Domains →
   connect `updates.cynkin.in`. Files are then served at `https://updates.cynkin.in/<key>`.

Each release:
1. Bump `version` in `tauri.conf.json` and `Cargo.toml`.
2. Build with the key in the environment:
   `$env:TAURI_SIGNING_PRIVATE_KEY = Get-Content $env:USERPROFILE\.tauri\cuse.key -Raw;`
   `$env:TAURI_SIGNING_PRIVATE_KEY_PASSWORD = '<yours>'; powershell -File desktop\build.ps1`.
   The NSIS bundle folder then holds `cuse_<v>_x64-setup.exe` and its `.sig`.
3. Upload the setup exe to R2 as `cuse/cuse_<v>_x64-setup.exe`.
4. Write `cuse/latest.json` and upload it last:
   ```json
   {"version": "<v>", "notes": "what changed", "pub_date": "<RFC 3339 time>",
    "platforms": {"windows-x86_64": {"signature": "<contents of the .sig file>",
                                      "url": "https://updates.cynkin.in/cuse/cuse_<v>_x64-setup.exe"}}}
   ```
The app checks at start and once a day, asks before installing, and refuses a file whose
signature does not match the public key. Sessions and settings in `%APPDATA%\cuse` stay.

Done by `scripts\release.ps1 -Notes "..." [-Upload]` (21 Nov 2026): it builds with `-Release`, takes
the NSIS installer and its `.sig`, writes `dist\release\latest.json`, and with `-Upload` puts the
installer and then `latest.json` into the R2 bucket `cuse` under `cuse/` with wrangler. Bucket
`cuse` (APAC) with `updates.cynkin.in` connected is live. Set its minimum TLS to 1.2.

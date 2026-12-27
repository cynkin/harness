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
  per-machine (asks for admin), Start-menu shortcut, uninstaller in Apps. Uninstalling removes the program, the run files in `%LOCALAPPDATA%\cuse\runs`
  and the Windows tasks this copy made for schedules (`installer-hooks.nsh`; the MSI: `wix/uninstall-cleanup.wxs`).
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

The island (`island/`, about 132 MB, needs the .NET 10 SDK) is carried only by a build made with `build.ps1 -Island`. 0.3.1 is
built without it; without the program, `[island] use = "on"` does nothing.

## Other people's work

`THIRD_PARTY_NOTICES.md` names what the app ships and under which licence; both builds put it and `LICENSE` into the server
folder. After a change of a Python dependency, of a `Cargo.lock` or of a vendored file, write it again:

    .venv\Scripts\python.exe packaging\notices.py

pyautogui also asks for MouseInfo and PyMsgBox, which are marked GPL. Neither is loaded or shipped (`NOT_SHIPPED` in
`packaging/server_entry.py`), and the self-test of a built server fails when it holds one.

## Making a release

**A release is built from the public source**, a clone of `cynkin/harness`, never from the private
repository: the installer then holds exactly the code that is published. `build.ps1 -Release` checks it
(`packaging/check_edition.py`): the source before the build, and the built server after it, also with
`-KeepServer`. Anything but the public edition stops the build before an installer is made. The fast build
without `-Release` is not checked: use it on your own PC only, and never publish it.

**Where the version comes from.** `pyproject.toml`. `build.ps1` passes it to Tauri as a config overlay, so it
names the installer and is what the app shows and the updater compares; it is also written to `VERSION` in
the server folder, for the `cuse` command. `release.ps1` puts the same one in `latest.json`.
`tauri.conf.json`, `Cargo.toml`, `Cargo.lock` and the newest entry of `CHANGELOG.md` carry it too, and
`tests/harness/test_release_version.py` fails when they differ. `desktop/package.json` and its lock file
name no release; leave them.

On the PC with the private repository:

1. Raise the version in those five places, write the `CHANGELOG.md` entry, and run the tests.
2. Publish the export to `cynkin/harness` (`scripts/export_public.py`).

On the build PC, which needs the tools under "Needs", Git, and the update key in
`%USERPROFILE%\.tauri\cuse.key`, in PowerShell:

3. Get the published source into a new folder, and make its Python environment:

       git clone https://github.com/cynkin/harness cuse-release
       cd cuse-release
       python -m venv .venv
       .venv\Scripts\python.exe -m pip install -e .[remote,documents]

4. Check that it is the public edition and the right version:

       .venv\Scripts\python.exe packaging\check_edition.py
       Select-String '^version' pyproject.toml

   The first has to print `edition: public`.
5. Build, without uploading. The password is typed, so it is not kept in the history:

       $env:TAURI_SIGNING_PRIVATE_KEY = Get-Content "$env:USERPROFILE\.tauri\cuse.key" -Raw
       $env:TAURI_SIGNING_PRIVATE_KEY_PASSWORD = [Net.NetworkCredential]::new('', (Read-Host 'Key password' -AsSecureString)).Password
       powershell -ExecutionPolicy Bypass -File scripts\release.ps1 -Notes "what changed"

   It prints `edition: public` twice, and leaves the installer and `latest.json` in `dist\release\`.
6. Check the server that went in, then install the setup file on a PC that has the version before, and on one
   without cuse. Look at Settings > About, run one task, and uninstall:

       .venv\Scripts\python.exe packaging\check_server.py dist\cuse-server-release\cuse-server.exe

7. Upload the files you tested. Do not run `release.ps1` again with `-Upload` for this: it builds again, and
   other files than the tested ones would go out. The installer goes first and `latest.json` last, because
   from then on every installed app offers the update:

       $v = "0.3.1"
       cd desktop
       npx wrangler r2 object put "cuse/cuse/cuse_${v}_x64-setup.exe" --file "..\dist\release\cuse_${v}_x64-setup.exe" --remote
       npx wrangler r2 object put "cuse/cuse/cuse-setup.exe" --file "..\dist\release\cuse_${v}_x64-setup.exe" --content-disposition "attachment; filename=cuse_${v}_x64-setup.exe" --remote
       npx wrangler r2 object put "cuse/cuse/latest.json" --file "..\dist\release\latest.json" --content-type "application/json" --remote

8. Look at <https://updates.cynkin.in/cuse/latest.json>, and press Update in an installed older version.

`docs/releasing.md` has the later steps for pip and winget.

## The updater

One time (done):
1. `npx tauri signer generate -w %USERPROFILE%\.tauri\cuse.key` in `desktop\`. Keep the private
   key and its password to yourself (never the repo). Paste the **public** key into
   `desktop/src-tauri/tauri.conf.json` → `plugins.updater.pubkey`.
2. Cloudflare: R2 → Create bucket `cuse` (Standard class). Settings → Custom Domains →
   connect `updates.cynkin.in`. Files are then served at `https://updates.cynkin.in/<key>`.

The app checks at start, when its window comes to the front and every three hours, asks before installing, and refuses a file whose
signature does not match the public key. Sessions and settings in `%APPDATA%\cuse` stay.

`scripts\release.ps1 -Notes "..." [-Upload]` builds with `-Release`, takes the NSIS installer and its `.sig`, writes
`dist\release\latest.json`, and with `-Upload` puts both into the R2 bucket `cuse`, under `cuse/`, with wrangler.

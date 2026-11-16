# Release build (W8), 16 Nov 2026

Design: `docs/designs/distribution.md`. Build: `desktop\build.ps1 -Release` (`-KeepServer` reuses
`dist\cuse-server-release`).

## Built

- `packaging/build_server_nuitka.ps1`: Nuitka 4.3.5 on Python 3.14.7, MSVC 14.3, `--standalone`,
  `no_docstrings,no_asserts`, into `dist\cuse-server-release`. About 20 minutes. Nothing failed to
  compile; no package was excluded. `winocr` is a module, so `--include-module` (not package data).
- `packaging/minify_ui.ps1`: esbuild 0.24.2 (single binary in `packaging/tools/`, git-ignored).
  One bundled `app.js` (93.7 KB), `app.css` (58.1 KB), `index.html` with theme.js inlined.
- `packaging/check_server.py`: starts a built server as its own child, times the handshake,
  checks the token and the UI, stops it by process id.
- `desktop/build.ps1 -Release`: overlay swaps the bundled resource to the Nuitka folder (merge
  patch, `null` drops the PyInstaller entry); clears `target\release\server` first (stale
  PyInstaller files were mixing in otherwise).

## Checks (on the bundle folder Tauri builds from, `target\release\server`)

| Check | Result |
|---|---|
| `.py` / `.pyc` / `.pyz` files | 0 |
| PyInstaller `_internal` folder | absent |
| Docstring sentences in `cuse-server.exe` (3 chosen, from `server_entry.py` and `cuse/app/server.py`) | none found; control literals ("Missing or wrong token.") found, so the search works |
| JS files | one UI file (`cuse/app/ui/app.js`, minified) plus `agent/web/observe.js` (page-injected script of the device layer, not UI) |
| Handshake line (port, token) | yes |
| `/api/state` without token | 401; with token 200 |
| UI page and `app.js` load | 200 |
| Process left behind after stop | none |
| `pytest tests/harness` | 1053 passed, 6 skipped |

The text "PyInstaller" occurs in the binary (a literal inside some compiled third-party
package); there is no PyInstaller archive.

## Size and start time

| | PyInstaller (dev) | Nuitka (release) |
|---|---|---|
| Server folder | 95.9 MB | 436.2 MB (exe alone 337.9 MB) |
| Handshake after start | 0.37 to 0.54 s | 0.23 to 0.73 s (first start slower) |
| NSIS installer | not re-measured | 91.7 MB |
| MSI | not re-measured | 147.2 MB |

The first Nuitka folder was 4.5x larger because every imported third-party package was compiled
into the exe, including ones the harness never imports. Trimmed the same day, below.

## Trim (16 Nov)

What the old build held and why (largest third-party, from `dist\cuse-server-release`):

| Package | Pulled in by | Used at run time |
|---|---|---|
| numpy (26 MB with numpy.libs) | `agent/laya.py` -> laya; PIL's optional paths | no |
| PIL (13 MB) | `agent` screen capture, `PIL.ImageGrab` | yes |
| cryptography (9 MB) | `mcp` (pyjwt[crypto]), lazy in `cuse/tools` MCP client | yes, when MCP loads |
| hf_xet (9 MB), tokenizers (8 MB), huggingface_hub, safetensors, regex, yaml | laya only | no |
| pydantic_core / pydantic (5 MB) | `mcp` | yes, when MCP loads |
| winrt (2 MB) | `winocr` (lazy) | yes |
| wcwidth, prompt_toolkit, rich | `cuse/tui` (doctor checks) | yes |
| zstandard | Nuitka's own install | no |
| torch, langgraph | laya / legacy extras (already excluded) | no |

Lazily imported libraries (inside functions in `cuse/`, `agent/`), all kept: mcp, prompt_toolkit,
psutil, pypdf, rich, winocr/winrt, PIL.ImageGrab, tkinter (the Browse folder dialog), websockets,
requests, uiautomation, comtypes.

| Variant | Server folder | Exe | Handshake | `--selftest` | check_server |
|---|---|---|---|---|---|
| Before (all compiled, nothing excluded) | 436.2 MB | 337.9 MB | 0.23-0.73 s | no flag | ok |
| `sitepkgs` (recommended, default): own code compiled, third party as `.pyc` | 113.6 MB | 18.6 MB | 0.18-0.26 s | 0 failed | ok |
| `all`: everything compiled, same exclusions | 187.7 MB | 129.5 MB | 0.20-0.24 s | 0 failed | ok |

Builds made: 3 (the first `sitepkgs` failed its selftest: dotenv's `find_dotenv` asserted without
`sys.frozen`, pywin32 looked for its DLL on `sys.path`, and the stable-ABI `.pyd`s of
cryptography and psutil needed `python3.dll`; all fixed in `server_entry.py` / `site_bundle.py`,
the last checked by adding the DLL to the built folder rather than a fourth build).
Fixes found on the way: `agent.panel` was excluded whole, but `agent/hands/consent.py`,
`notify.py`, `primitives.py`, `usage.py` import it, so the doctor's browser check failed in the
release build ("actively excluded"); now only `agent.panel.window` and `__main__` are excluded,
and `--no-deployment-flag=excluded-module-usage` lets excluded names fall through to the
bundled site-packages. `site-packages` drops tests, demos, Pythonwin, `.chm`, `.pyi`, `.exe`.

Installers rebuilt from it (`desktop\build.ps1 -Release -KeepServer`): NSIS 31.3 MB (was 91.7),
MSI 47.0 MB (was 147.2). Not installed, not published. check_server on the bundled
`target\release\server` folder: ok, selftest 0 failed.

Checks on the recommended folder: 0 `.py`/`.pyc` outside `site-packages`; no `cuse`/`agent` in
`site-packages`; a docstring sentence of `server_entry.py` not found in the exe.

## Not done (owner's steps)

- Installing the installer (needs administrator rights); window opening and a real task run in
  the installed app.
- VirusTotal scan before publishing; licence choice. Nothing was published.

# Package managers: pip, uv and winget (1 Dec 2026)

The owner wants `cuse` installable and updatable from package managers: **pip and uv** (PyPI) and
**winget** now; snap and pacman later (they need a Linux build, not covered here). Decisions of 1 Dec:

- **Compiled only.** What is published is the Nuitka-compiled program (`distribution.md`), never the
  Python source. The repository stays private.
- **PyPI name `cuse-cli`** (`cuse` is taken by an unrelated project). The command stays `cuse`.

## 1. One compiled program for the app and the command line

The release server build (`packaging/build_server_nuitka.ps1`, `dist/cuse-server-release/`) already
holds all of cuse compiled. `packaging/server_entry.py` gains one dispatch: `cuse-server.exe cli
[args…]` runs `cuse.cli.main(args)` (the terminal interface, the subcommands, `cuse key`), with the
console's own stdin, stdout and exit code. Everything else stays as it is (the app server, scheduled
runs, the administrator helper). One build, one version, for the desktop app, pip, uv and winget.

**Console copy (built 1 Dec).** `cuse-server.exe` is window-less (the shell starts it hidden and reads its
stdout), so a terminal's stdin, pipes and redirection do not reach it (Nuitka's "attach" mode loses
redirection and would break the shell's handshake). The build therefore also writes `cuse-cli.exe`:
the same file with the PE subsystem set to console (`packaging/make_cli_exe.py`). The launcher in the
wheel and `cuse.cmd` run `cuse-cli.exe cli ...`; in that mode the program points `sys.executable` back
at `cuse-server.exe`, so scheduled runs and helpers it starts stay window-less.

## 2. pip and uv: a platform wheel that carries the program

Like tools that ship a native binary through PyPI, the wheel `cuse_cli-<version>-py3-none-win_amd64.whl`
contains:

- `cuse_cli/__init__.py`: a launcher of a few lines, the only Python in the wheel. `main()` runs
  `cuse_cli/bin/cuse-server.exe cli <args>` with inherited handles and exits with its code
  (Ctrl+C reaches the child; the launcher ignores it and waits).
- `cuse_cli/bin/`: the compiled folder, as built (no `.py`, no docstrings, minified UI).
- Metadata: `[project.scripts] cuse = "cuse_cli:main"`, `requires-python >= 3.9`, no dependencies
  (everything is inside the build), the licence the owner chooses (`distribution.md`, decision 6).

Built by `packaging/build_wheel.py` from the release folder (a plain zip with the right `RECORD`,
`WHEEL` and `METADATA`; no setuptools involvement, so no source can slip in). A check lists the wheel
and fails on any `.py` other than the launcher, any `.pyc` of `cuse`/`agent`, `docs/` or `tests/`.

PyPI's default limit is 100 MB per file. If the wheel is larger, the release script stops and says
so: the owner asks PyPI for a larger limit for `cuse-cli` (a form on pypi.org), or the build drops
more (`--nofollow-import-to` list).

Install and update: `uv tool install cuse-cli` / `uv tool upgrade cuse-cli`, or
`pip install cuse-cli` / `pip install -U cuse-cli`. Windows x64 only; other platforms get "no
matching distribution" until a Linux build exists.

## 3. winget: the desktop installer, with `cuse` on PATH

- The package is the NSIS installer the desktop build already makes (release build, signed for
  the updater), from the public bucket `https://updates.cynkin.in/cuse/` (`distribution.md`,
  Updates). No public GitHub release is needed.
- The installer adds the command: `cuse.cmd` in the install folder (`@"%~dp0server\cuse-server.exe" cli %*`)
  and that folder on the user's PATH; the uninstaller removes both (the NSIS hooks that already
  delete the runs folder).
- Manifests (`packaging/winget/<version>/`: version, installer and default-locale files, schema
  1.9): identifier `Cynkin.Cuse` (the owner may pick another), installer type `nullsoft`, scope
  user, silent switch `/S`, the SHA-256 of the installer, the `cuse` command listed under
  `Commands`. `winget validate` must pass.
- Publishing to winget is a pull request to `microsoft/winget-pkgs`, opened by the owner (their
  GitHub account; `wingetcreate submit` or by hand). Microsoft's checks run the installer in a
  sandbox; an unsigned installer is accepted but SmartScreen warns users until it has reputation or
  a code-signing certificate (`distribution.md`, Code signing).
- Update: `winget upgrade Cynkin.Cuse`; the app's own updater keeps working as before.

## 3a. Updates for the command (8 Dec)

The app's updater never touches a pip or uv copy, so the command checks on its own at start
(`cuse/update_notice.py`): it reads the same `latest.json` as the app (`cuse/app/updates.py`,
`decide()`), at most once in `updates.every` (3 hours, kept in `<root>/update-check.json`, 3 s
timeout). A newer release prints one line on stderr with the command that updates this copy
(`uv tool upgrade cuse-cli` for the wheel, the app's Update or `winget upgrade` for the desktop
install). A required one (critical, or below `min_version`) prints the reason and refuses new
tasks with exit code 3, as the app refuses runs; subcommands still work. Offline, the last answer
stands; with none, the command runs. Only an installed copy checks: the build writes `VERSION`
beside `cuse-server.exe` (`desktop/build.ps1`, and `packaging/build_wheel.py` for the wheel).

Done when: a pip or uv copy one release behind prints the notice; a critical release stops new
tasks; a checkout never checks (`tests/harness/test_update_notice.py`).

## 4. Releasing

`scripts/release.ps1` (exists for the desktop app) gains `-Packages`: after the release build and the
installer upload it builds the wheel, checks it, writes the winget manifests with the uploaded
installer's URL and hash, and runs `winget validate`. Uploading to PyPI is done by the owner in
their own terminal (`uv publish dist\cuse_cli-*.whl`, their PyPI token typed there, never in chat),
like the installer signing.

## 5. Not covered

snap and pacman (need a Linux build of the device layer); macOS; a code-signing certificate.

## Done when

- `cuse-server.exe cli --help` and `cuse-server.exe cli doctor` work from the release build.
- In a fresh folder, `uv tool install <the wheel file>` gives a `cuse` command that starts the first
  run (paste the key) and runs a goal; `uv tool uninstall cuse-cli` removes it.
- The wheel check finds no source: only the launcher is Python.
- The NSIS installer puts `cuse` on PATH and the uninstaller takes it off.
- `winget validate packaging/winget/<version>` passes.
- Owner steps written in `docs/releasing.md`: PyPI account and token, `uv publish`, the winget pull
  request, and the licence decision before the first public upload.

# Releasing cuse: what only the owner does (1 Dec 2026)

`scripts\release.ps1` does the building. These steps need your accounts, your tokens and your
decisions, so they are yours, typed in your own terminal. No session reads, makes or stores a token.
The design is `docs/designs/packages.md`; the app's own update flow is in `docs/designs/distribution.md`.

## Every release

1. Follow `docs/app-build.md`, "Making a release": the version, the public source, the build, the test, the upload.
   A release is only ever built from a clone of the public repository.
2. For pip and winget, in that clone, in a terminal where the Tauri signing key is set (`distribution.md`, Signing key):
   `powershell -ExecutionPolicy Bypass -File scripts\release.ps1 -Notes "what changed" -Packages`
   This builds again, uploads nothing, then builds
   `dist\cuse_cli-<version>-py3-none-win_amd64.whl`, checks it (only the launcher may be Python, size
   under 100 MB) and writes `packaging\winget\<version>\`, validated with `winget validate`.
   `-Packages` uploads nothing. Run it after the installer is live, because the winget files name
   the installer's public address and carry its hash.
3. Publish the wheel (below) and open the winget pull request (below).

## pip and uv: PyPI

One time:
1. Make an account at pypi.org and turn on two-factor sign-in.
2. Account settings, API tokens, "Add API token". For the very first upload the token has to be for the
   whole account (the project does not exist yet); after the first upload, make a new token limited to
   the project `cuse-cli` and delete the account-wide one.
3. Keep the token in your password manager. Never paste it in a chat or a file in the repository.

Every release, in your terminal:

```
uv publish dist\cuse_cli-<version>-py3-none-win_amd64.whl
```

`uv` asks for the username `__token__` and the token, or reads `$env:UV_PUBLISH_TOKEN` set in that
terminal only. Then `uv tool install cuse-cli` and `pip install cuse-cli` work for everyone on Windows x64.
A version can never be uploaded twice, so raise the version for any fix. To try first without risk, use
`uv publish --publish-url https://test.pypi.org/legacy/ ...` with a TestPyPI token.

If PyPI refuses the file as too large (over 100 MB), `release.ps1 -Packages` has already stopped and
said so. Either ask PyPI for a larger limit for `cuse-cli` (the "request a file size limit increase"
form linked from the project's page on pypi.org), or trim the build (`--nofollow-import-to` in
`packaging\build_server_nuitka.ps1`).

The PyPI name is `cuse-cli` (`cuse` belongs to someone else). The command is still `cuse`.

## winget

The manifests are in `packaging\winget\<version>\`. The installer behind them is the one on
`https://updates.cynkin.in/cuse/`. Microsoft's checks install it in a sandbox, and an unsigned
installer passes but SmartScreen warns users until it has reputation or a signing certificate.

Easiest, with `wingetcreate` (`winget install wingetcreate`):

```
wingetcreate update Cynkin.Cuse --version <version> --urls https://updates.cynkin.in/cuse/<installer file> --submit
```

The first release has no existing package to update, so use `wingetcreate new <installer url>`, or do
it by hand: fork `microsoft/winget-pkgs` on GitHub, copy the three files to
`manifests\c\Cynkin\Cuse\<version>\`, and open a pull request titled `New package: Cynkin.Cuse version <version>`.
Sign in to GitHub in that terminal or browser yourself. If you prefer another identifier than
`Cynkin.Cuse`, run `packaging\winget\make_manifests.py --identifier ...` again and rename the folder path.

After the pull request merges: `winget install Cynkin.Cuse` and `winget upgrade Cynkin.Cuse`.

Check the scope: the installer installs per machine (`installMode` in `tauri.conf.json`), so the
manifest says `Scope: machine` and the install asks Windows for administrator rights once.

## The licence decision (open, before the first public upload)

`pyproject.toml` says MIT and the wheel carries that. Once the wheel is on PyPI, anyone may copy it,
and MIT also lets them resell it. Decide before the first upload (`distribution.md`, decision 6):

- Keep MIT: nothing to change. Obfuscation is then only a speed bump, since the licence allows copying.
- Ship the program under a short proprietary end-user licence: change `license` and `license-files` in
  `pyproject.toml` (the wheel and the winget locale file read them), put the licence text in the file
  named there, and the installer's licence page. The source stays private.

Also the project name on PyPI and the winget publisher name become public with the first upload.
A published version cannot be changed, only yanked.

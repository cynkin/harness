# Linux: Ubuntu, Arch and WSL (1 Dec 2026)

The owner wants cuse on Linux as well as Windows: under WSL on this PC, on an Ubuntu machine, and on
Arch, for the freedom it gives. This file is the plan for that. It builds on what exists (`W3 Ubuntu`,
`internal notes`; `sandbox.md`, "Ubuntu: bubblewrap"; `next-features.md`, the `systemd --user`
timers; `terminal.md`, "Ubuntu") and does not repeat it.

## The rule that shapes everything

**There is no Ubuntu code and no Arch code. There is Linux code, and two display servers.**

- Every distro runs the same kernel, the same `bash`, the same Chrome DevTools Protocol, the same
  AT-SPI accessibility bus and the same freedesktop portals. cuse targets those, never a distro.
- What does differ is the display (X11 or Wayland) and, for Wayland, the compositor (GNOME's Mutter,
  KDE's KWin, wlroots ones like Hyprland and Sway). The device layer picks a backend by what it
  finds at run time (`XDG_SESSION_TYPE`, `WAYLAND_DISPLAY`, `DISPLAY`), never by reading
  `/etc/os-release`.
- Distros differ only in packaging (section 8) and in where a few programs live (section 3). Those
  are lookups, not branches.
- No rule may name a distro, a desktop or an app (`no-hardcoding.md`), as on Windows.

The three places it runs:

| Place | Display | What is expected there |
|---|---|---|
| WSL 2 (Ubuntu now, Arch with `ArchWSL` or the official `archlinux` WSL image) | WSLg: Wayland with XWayland, no desktop shell | core, shell, files, web, browser; Linux GUI apps through XWayland for testing |
| Ubuntu 24.04 and later, desktop | GNOME on Wayland by default, X11 on request | everything |
| Arch, desktop | whatever the owner chose: KDE, GNOME, Hyprland, Sway, i3 (X11) | everything the compositor allows; section 4 says what each allows |

A headless server (no display) gets the core, shell, files, web and the headless browser, and the
`app` and `screen` tool sets say they are unavailable, as they already do off Windows.

## 1. Where it stands (from `internal notes`, checked 1 Dec)

- Works under WSL Ubuntu: the terminal, `cuse doctor`, sessions, the files and shell tools (bash), a
  live run. `tests/harness/test_tui_portable.py` still passes (tools load with `winreg`,
  `uiautomation`, `pyautogui` and `ctypes.windll` blocked).
- Open: the system prompt says "Windows PC" (`cuse/prompts.py:10`, `:167`); `agent/clipboard.py:13`
  uses `windll` at import; about 75 tests are written for Windows and fail rather than skip.
- About 37 modules call Windows-only code. Most are the device layer (`agent/native`, the panel, own
  desktop, the admin helper) and get a Linux counterpart, not a fix.
- **The gate is Windows-shaped** (section 2). That is the most important finding and comes first.

## 2. The gate on Linux (Opus, second-Opus review: `gate.py`, `agent/hands/risk.py`, `agent/commands.py`)

The gate fails closed, but its lists of what to protect name only Windows folders. On Linux today
`SYSTEM_ROOT` is `C:\Windows`, `risk.SYSTEM_DIRS` are Windows folders, and `PROTECTED` names
`OneDrive` and `Documents` but not `/etc`. The command rules already know `sudo`, `su`, `doas`,
`pkexec`, `mkfs`, `dd`, `wipefs` and `apt install`. Added, all platform-selected in one place
(`cuse/platform_paths.py`, below), never by distro:

- **System folders** (deleting is refused, writing is high): `/`, `/boot`, `/etc`, `/usr`, `/bin`,
  `/sbin`, `/lib`, `/lib64`, `/opt`, `/var` (except `/var/tmp`), `/srv`, `/root`, `/proc`, `/sys`,
  `/dev`, `/efi`, `/snap`, and each mount point under `/mnt` and `/media` itself.
- **The person's folders:** `$HOME` and the XDG user folders read from `~/.config/user-dirs.dirs`
  (`xdg-user-dir DESKTOP` and so on), so a translated "Schreibtisch" is protected like "Desktop".
- **Secrets and credential stores** (never written, never read by a tool): add `.kube`,
  `.docker/config.json`, `.password-store`, `.local/share/keyrings`, `.mozilla/*/logins.json` and
  `key4.db`, `.config/*/Login Data` (already caught by `/login data`), `.netrc` (already),
  `/etc/shadow`, `/etc/sudoers*`, `/etc/ssh/*_key`.
- **WSL: the Windows drives.** `/mnt/c`, `/mnt/d` … are the owner's Windows disks. Inside WSL every
  rule written for Windows paths applies to their `/mnt/<letter>/` form too: `/mnt/c/Windows` is
  the system folder, `/mnt/c/Users/<name>/AppData/Roaming/Microsoft/Credentials` a credential store,
  `/mnt/c/Users/<name>` the person's home. `platform_paths.windows_view(p)` turns a `/mnt/x/...`
  path into `X:\...` and the existing Windows rules judge it as well. A WSL run whose working
  folder is on `/mnt/<letter>` works there, as the owner's projects are on `D:`.
- **Packages:** the system's package managers change software for the whole machine, so they are
  the `install` kind (asked), not `package` (a library from a registry, allowed): `pacman -S/-U/-R`
  (its searches `-Ss -Si -Sl -Sg` and queries `-Q` are reads), `dpkg -i/-r`, `apt remove/purge/
  upgrade`, `dnf`, `zypper`, `snap`, `flatpak`, `apk`, `nix-env`. AUR helpers (`yay`, `paru`,
  `pikaur`, `trizen`, `aura`) and `makepkg` run the package's own build script and the question
  says "AUR". `pipx install` stays `package` and `uv tool install` stays `install`, as on Windows.
  With `sudo` in front any of these is already a hard deny.
- **Hard denies added:** `rm` of `/` or a system folder with `--no-preserve-root` or any spelling;
  `chmod`/`chown -R` on a system folder; writing `/dev/sd*`, `/dev/nvme*`, `/dev/mmcblk*`;
  `echo b > /proc/sysrq-trigger`; `systemctl` `poweroff`/`reboot`/`halt` (asked, not denied, as on
  Windows `shutdown` is); `crontab -r`; editing `/etc/fstab`, bootloader entries and
  `/etc/pacman.conf`/`/etc/apt/sources.list*` (high, always asked).
- **Processes:** `pkill`, `killall`, `kill -9 -1` join the never-by-name rule.

Tests: every rule above has a case in `tests/harness/test_gate_linux.py`, judged with the path
logic of POSIX (`PurePosixPath`) so it runs on Windows too, and under WSL with real paths.

### As built (1 Dec)

- `cuse/platform_paths.py`: `is_wsl`, `xdg_user_dirs`, `windows_view`, `system_dirs`, `in_system`,
  `protected_root`. Pure path logic with a `posix` switch, so the Linux rules run on Windows tests.
- `cuse/gate.py`: `protected_root` and the file tools' system check ask `platform_paths` off
  Windows (the Windows branches are unchanged); the secret folders, credential stores, `CRED_DIR`
  and `CRED_CALL` gained the Linux entries above; one hard-deny line for the Linux cases; the
  installs above; the system-change message names the platform.
- `agent/hands/risk.py`: `SYSTEM_DIRS` and `for_write` off Windows use `platform_paths`; `SYSTEM`
  gained the Linux system commands (power and services through `systemctl`, boot and kernel,
  users and `passwd` as a command, clock, firewall, mounts and partitions). `cat /etc/passwd`,
  `systemctl status`, `mountpoint` stay reads.
- The `chmod`/`chown -R` rule is case-sensitive, so `chmod -r` (remove read) is not taken for
  recursive.
- **After the review (Opus, 1 Dec):** a wildcard name (`rm -rf /*`, `cd / && rm -rf *`,
  `rm -rf ~/*`) is judged by its folder, and `find ... -delete` / `-exec rm` deletes its start
  folders, so wiping from a root is a hard deny (it was an askable delete on every platform).
  `/etc/shadow`, `/etc/sudoers`, `/etc/ssh/ssh_host_*` count only at their real place and
  `.docker/config.json` only in the home, so copies inside a project are ordinary files. The Linux
  system commands are their own pattern, `risk.LINUX_SYSTEM`, matched only as the command being
  run (not `grep shutdown`, `docker run --mount`), never their listings (`mount`, `fdisk -l`,
  `iptables -L`), and only off Windows. The `chmod -R` rule also takes `--recursive`, `//etc`,
  `/etc/.`, `/etc/*` and `~`; `crontab -ri` is caught.
- Waiting (from the review): a shell write into a system folder (`cp x /etc/hosts`) is
  `outside_workdir`, not `system`, as on Windows; the person sees the Windows wording of the
  `system` kind on Linux.
- Not done here: `/etc/fstab`, bootloader entries and package-manager configs are not their own
  rule; writing them is a write into `/etc`, which is already `system` (and needs `sudo`, which is
  denied).

## 3. Phase 1: the core on Linux (Sonnet jobs, Opus splits)

Finishes W3 and keeps it finished.

- `cuse/platform_paths.py`: one module that answers, per platform, the questions that are asked in
  many places today: home and config folders (exists in `config.home()`, moves here), system
  folders, person's folders, secret folders, where browsers live, the shell, the clipboard command.
  Every other module asks it rather than testing `sys.platform` itself.
- `cuse/prompts.py`: "their Windows PC" becomes the platform's name and desktop, from
  `platform_paths.describe()`: "a Linux PC (Arch, KDE on Wayland)", "WSL (Ubuntu 24.04) on a
  Windows PC". The prompt tells the model the shell is bash and paths are POSIX.
- `agent/clipboard.py`: Windows code behind `sys.platform == "win32"`; on Linux `wl-copy`/`wl-paste`
  under Wayland, `xclip` or `xsel` under X11, and under WSL `clip.exe` and
  `powershell.exe Get-Clipboard` (the owner's Windows clipboard, which is the one they use).
  Missing program: the tool says which package gives it.
- **Tests:** a `windows_only` marker (`pytest.mark.skipif(sys.platform != "win32")`) on every test
  that needs PowerShell, Windows paths, DPAPI or UI Automation; a `linux_only` marker for the new
  ones. The rule for new tests: a test that can be written for both is.
- **CI** (`.github/workflows/linux.yml`, the repository's first): the suite in an `ubuntu:24.04`
  container (Python 3.12) and an `archlinux:latest` container (the newest Python; Arch moves first,
  so breakage shows there first). No display, no model key: the suite already runs without them.
  The repository is private; Actions minutes on a private repo are limited, so it runs on pushes to
  `harness` and on demand, not on every branch.
- **Install from source** (README, "Linux"): `uv tool install -e .` or `pipx install -e .`. Both
  Ubuntu (23.04+) and Arch mark the system Python as externally managed (PEP 668), so a bare
  `pip install` is refused; the README never suggests `--break-system-packages`.

**Done when:** the full suite (`python scripts/test_shards.py`) passes on Windows unchanged; in both CI containers it passes with only
`windows_only` tests skipped; under WSL Ubuntu, `cuse "write uname -a to sys.txt"` and the bench's
`files` set run; the prompt names Linux; the clipboard tools work under WSL.

## 4. Phase 2: the browser (Sonnet, Opus reads the launch)

CDP is the same on every platform; `agent/web` mostly works already. What changes:

- **Finding the browser** (`platform_paths.browsers()`): `google-chrome-stable`, `google-chrome`,
  `chromium`, `chromium-browser`, `brave`, `microsoft-edge-stable`, `vivaldi-stable` on `PATH`, in
  that order, then `[browser] path` in `cuse.toml`. Firefox is not a target (no CDP).
- **Snap Chromium (Ubuntu's default `chromium`)** cannot use a profile folder outside `$HOME/snap`
  and its debugging port is confined. If the only browser found is the snap, cuse puts its profiles
  under `~/snap/chromium/common/cuse/` and says once that a `.deb` Chrome or Flatpak-free Chromium
  works better. Flatpak browsers are the same story (`~/.var/app/...`) and are used only when
  nothing else is there.
- **Profiles:** `seed_profile` stays a no-op off Windows (Chrome on Linux keeps its keys in the
  Secret Service or a basic store and does not touch the system sign-in), so the lockout rule in
  CLAUDE.md is Windows-only. The rule "one browser at a time" stays.
- **Headless:** `--headless=new` needs no display; it is what WSL without WSLg and servers use.
- **Visible under WSL:** WSLg shows a Linux Chrome window. Better, when the owner prefers it, a
  WSL run can drive **the owner's Windows Chrome** over CDP: WSL 2 in mirrored networking mode
  (`networkingMode=mirrored` in `.wslconfig`) reaches the Windows `127.0.0.1`. That is a setting,
  `[browser] host = "windows"`, off by default; the Windows browser is started by
  `cmd.exe /c start` with the same seeded profile code as on Windows, so the lockout rule applies.

**Done when:** the `web` bench set runs headless in WSL Ubuntu and in an Arch container with
`chromium` installed; one visible run under WSLg; one run against the Windows Chrome from WSL;
`cuse doctor` names the browser it found and warns about a snap.

## 5. Phase 3: desktop apps (Opus designs the backend split; Opus and Sonnet build)

The biggest job. The `app_*` and `screen_*` tools keep their names, arguments and results; only the
device layer under them changes. Today `cuse/tools/app.py` talks to `agent.native.window.Window`
(UI Automation) directly. First a seam, then the Linux backend:

### 5a. The seam

`agent/native/backend.py`: an interface for what the tools need: list top-level windows (id,
process id, title, app), read a window's controls as a tree (role, name, value, states, bounds,
actions), act on a control (press, set text, select, toggle, expand, scroll), send keys and text,
capture a window or the screen, close a window by id, tell whether the person's hands are busy.
`agent/native/windows.py` wraps the existing `Window` with no behaviour change (the Windows bench
results must be identical). `agent/native/linux/` is the new backend. `app.py` and `screen.py` call
the interface; ids stay the tools' own, as now.

### 5b. Reading and acting: AT-SPI2

- AT-SPI2 is Linux's accessibility bus; GTK 3/4, Qt 5/6, Electron and Chromium (with
  `--force-renderer-accessibility` or `ACCESSIBILITY_ENABLED=1`), Firefox, LibreOffice and Java
  apps expose trees on it. It is the counterpart of UI Automation: roles, names, values, states,
  and actions (`Action`, `EditableText`, `Selection`, `Value` interfaces) that work **without
  real input and without focus**, like UIA patterns.
- Library: `gi.repository.Atspi` (PyGObject), from the distro (`python3-gi gir1.2-atspi-2.0` on
  Ubuntu, `python-gobject at-spi2-core` on Arch); the venv is made with
  `--system-site-packages` or `pygobject` from PyPI (needs the build headers). `cuse doctor`
  checks it and the bus (`org.a11y.Bus`).
- Toolkits that draw themselves (games, some Electron builds without accessibility, Java Swing
  without the bridge) have no tree: `screen_*` takes them, as on Windows.
- Ids: AT-SPI objects have no stable runtime id; the backend keys a control by its path of child
  indexes plus role and name, re-checked before each act.

### 5c. Seeing and input: by display

| | X11 (i3, KDE/GNOME on X, XWayland windows) | Wayland: GNOME | Wayland: KDE | Wayland: wlroots (Hyprland, Sway) |
|---|---|---|---|---|
| list windows, their pid and bounds | Xlib, `_NET_CLIENT_LIST`, `_NET_WM_PID` | AT-SPI only (no global window list) | AT-SPI; KWin scripting for bounds | `hyprctl clients -j`, `swaymsg -t get_tree` |
| capture a window | `XGetImage`/XComposite (`mss` for the screen) | ScreenCast portal (asks once per session) | ScreenCast portal; `spectacle` | `grim -g` with the window's bounds |
| real pointer and keys | XTest (`python-xlib`) | RemoteDesktop portal (asks once) | RemoteDesktop portal | `wtype`, or `ydotool` (needs `uinput`, a system service) |
| background input | AT-SPI actions | AT-SPI actions | AT-SPI actions | AT-SPI actions |

- **Wayland is built so one program cannot watch or drive another.** That matches cuse's own idea:
  the person grants it, once, in their desktop's own dialog. The portal asks are never answered by
  cuse, never clicked by the agent, and a "no" makes the `screen` tools unavailable for the run,
  said plainly. The portal's restore token is kept (`<home>/portal.json`) so the person is asked
  once per desktop, not once per run, when the portal allows that.
- `ydotool` writes to `/dev/uinput`, which needs root or a group; cuse never sets that up itself.
  `cuse doctor` says what the person can do and why it is a wide permission.
- Order inside the backend, cheapest first, as on Windows: AT-SPI action → AT-SPI text set →
  real input (the result says so) → `screen_*`.
- **OCR:** see 5d.
- **The person's hands** (`agent/presence.py`): X11 `XScreenSaverQueryInfo` idle time; on Wayland
  the `ext-idle-notify` protocol where the compositor has it, else unknown, and unknown means
  "assume busy, ask before real input".
- **Own desktop** (`own_desktop.py`): the Linux counterpart is a nested, headless compositor
  (`cage` or `weston --backend=headless`, or `Xvfb` for X11 apps) that cuse starts per run with
  `WAYLAND_DISPLAY`/`DISPLAY` pointing at it. Apps opened there never touch the person's screen and
  real input is safe. It is simpler than the Windows one; it is built after 5b and 5c.
- **WSL:** WSLg has no desktop shell and no portals. Linux GUI apps run through XWayland, so the
  X11 column applies and is the test bed. Driving **Windows** apps from WSL is the existing Windows
  backend over the bridge (`bridge.md`), not this one, and is out of scope here.

### 5d. OCR

OCR is the one piece of the sight ladder that is the same on every Linux: only capturing the picture
differs by display (5c). Everything above one function is already portable: `agent/native/ocr.py`
`_read(image)` returns Windows OCR's lines (`[{"words": [{"text", "bounding_rect": {x, y, width,
height}}]}]`), and `items`, `bands`, `inside`, `screen_*` route 2, the blank-tree fallback in the
app backend and `agent/investigate` only see `(text, box)` rows.

- **Engines behind `_read`, in order:** Windows OCR on Windows (as now: about 0.2 s, built in);
  **RapidOCR** (`rapidocr` + `onnxruntime`, PaddleOCR's detection and recognition models in ONNX,
  about 15 MB, installed from pip the same way on every distro, word boxes with
  `return_word_box`) as the Linux default; **Tesseract** (`tesseract` on `PATH` with
  `pytesseract`, `image_to_data` grouped by block, paragraph and line) when RapidOCR is not
  installed. Neither: `_read` returns `[]` and the vision model reads the region, as on Windows
  without the language pack.
- **One adapter per engine** turns its output into the `_read` shape; nothing above `_read`
  changes. `[screen] ocr = "auto" | "windows" | "rapidocr" | "tesseract" | "off"` in `cuse.toml`,
  `auto` by default (the order above). RapidOCR and Tesseract are for
  Linux only since 24 Dec; on Windows their names read as `auto`.
- **Preparing the picture** is the engine's adapter's job, not the caller's: Tesseract gets the
  image upscaled 2x and, when its mean brightness is low, inverted (it reads dark text on light);
  RapidOCR gets it as grabbed. Boxes are scaled back to the grabbed image's pixels.
- **Model files:** RapidOCR's wheel carries its models; nothing is downloaded at run time. The
  first `_read` loads them once per process (about 1 s), on the OCR thread that exists today.
- **Install:** `cuse[ocr]` = `rapidocr`, `onnxruntime`. The AUR package lists `tesseract` and
  `tesseract-data-eng` as optional; the `.deb` suggests `tesseract-ocr`.
- **`cuse doctor`** names the engine in use and its version, or says none is installed and what to
  install.

**As built (1 Dec).** `agent/native/ocr.py`: `_read` tries `ENGINES` in order (or the one named
by `CUSE_OCR`; the `cuse.toml` key and `cuse doctor` are not wired yet), with `rapid_lines` and
`tesseract_lines` as the adapters and `engine()` naming the one in use. `pyproject.toml` extras
`ocr` and `tesseract`. Measured under WSL (`cuse-ubuntu`, 14 cores, RapidOCR 3.10 with the
PP-OCRv6 small models, Tesseract 5.3.4), on the 1600x1000 screenshots in `tests/fixtures/screens/`:

| | time | what it read |
|---|---|---|
| RapidOCR | 1.1 s | 13 items: the window title, the path, "Action required", every field label |
| Tesseract (2x, inverted when dark) | 0.3 s | 10-13 items: missed the title, split and garbled the path ("ests/fix") |

Drawn light and dark text: both engines find every word with its box in place. RapidOCR stays the
default for its accuracy; the models are in its wheel, nothing is downloaded. Install on a Linux
machine with `scripts/install-linux.sh` (pacman or apt for Python, git and Tesseract, then a venv
with `cuse[dev,ocr,tesseract]`).

**Done when:** `tests/harness/test_ocr_engines.py` runs each installed engine on the screenshots in
`bench/` (light and dark, menus, a toolbar, a dialog) and checks that the expected words are found
with boxes within a few pixels; the measured time per engine on this PC and on the owner's Arch
machine is written into this section; `screen_find` by text finishes one task on Linux with no
vision model call.

**Done when:** the interface exists and the Windows `app` and `desktop` bench sets give the same
results as before; under X11 (WSLg or Arch i3) and under GNOME Wayland (Ubuntu), an app task on
gedit or GNOME Text Editor, a settings dialog, and LibreOffice Calc each finish with AT-SPI alone;
one canvas task finishes through `screen_*`; a refused portal leaves `screen_*` unavailable and
the run says so; Hyprland is tried once on the owner's Arch machine and the result written down.

## 6. Phase 4: the platform services

Each replaces one Windows piece behind the same interface; each is a Sonnet job unless marked.

| Windows | Linux | Notes |
|---|---|---|
| AppContainer sandbox (`cuse/sandbox/windows.py`) | bubblewrap (`linux.py`) | **Opus, second-Opus review.** As `sandbox.md` says. Ubuntu 24.04 restricts unprivileged user namespaces through AppArmor: `bwrap` from the distro has a profile and works; a copied `bwrap` does not. Arch allows them. WSL allows them. The S1-S8 attack set is re-run under Linux before it can be on by default. |
| DPAPI key store (`cuse/app/store.py`) | the Secret Service (`keyring` with SecretStorage: GNOME Keyring, KWallet, KeePassXC) | No Secret Service (WSL, servers, i3 without a keyring): a `keys.dat` in the home, mode `0600`, and `cuse doctor` says it is protected only by file permissions. Never a plain key in `cuse.toml`. **A second Opus agent reads it.** |
| Windows Hello for high actions (`agent/hands/consent.py`) | polkit (`pkcheck`/`pkexec` with an action that only checks, no command) | The person's own password or fingerprint (fprintd) in the desktop's own dialog. No polkit agent (WSL, headless): high actions are asked in the terminal or app and the card says "no system check on this machine". **Opus, second-Opus review.** |
| Admin helper (`cuse/elevated.py`) | the same helper started once by `pkexec`, or `sudo` in the terminal | One prompt, the desktop's or sudo's own; cuse never reads, stores or types the password. Every action still goes through the gate. **Opus, second-Opus review.** |
| Task Scheduler | `systemd --user` timers | Already designed and partly built in `cuse/schedule.py`; WSL has systemd when `/etc/wsl.conf` has `systemd=true` (the default on new Ubuntu images). |
| Power request (`cuse/awake.py`) | `systemd-inhibit --what=idle:sleep` for the run, or the portal's Inhibit | |
| The panel window (pywebview, WebView2) | pywebview with GTK (WebKitGTK) or Qt | `pywebview` stops being Windows-only in `pyproject.toml`; its GTK extra needs the system's `gir1.2-webkit2-4.1`. |
| Desktop app (Tauri) | Tauri's Linux build (WebKitGTK) | `desktop/build.sh` beside `build.ps1`; the frozen server for Linux (section 8). |
| `cloudflared` for the phone relay | the same program, Linux build | Found on `PATH`; nothing else changes. |
| Toasts (`agent/notify.py`) | `notify-send` / the Notifications portal | |

## 7. What is not done

- macOS. The seam in 5a makes it possible later; nothing here builds it.
- Driving Windows apps from inside WSL through the Linux backend (use the Windows harness, or the
  bridge).
- Distro-specific code of any kind.
- Setting up `uinput`, `ydotool` services, AppArmor profiles or user groups for the person.

## 8. Phase 5: packaging (after phases 1-3 pass)

Follows `packages.md` and `distribution.md`: compiled only, never the source.

- **The compiled program:** `packaging/build_server_nuitka.sh`, built in a `manylinux_2_28`
  container (glibc 2.28: runs on Ubuntu 20.04+ and every Arch). One build, x86_64 first, aarch64
  later. The device layer's system libraries (AT-SPI, GTK, WebKitGTK) are **not** bundled; they are
  the distro's and the packages below depend on them.
- **PyPI (`cuse-cli`):** a `manylinux_2_28_x86_64` wheel beside the Windows one. `uv tool install
  cuse-cli` then works on Ubuntu, Arch and WSL alike. This is the main way in.
- **Arch:** `cuse-bin` on the AUR, a `PKGBUILD` that downloads the release archive and checks its
  sha256, with `depends=(at-spi2-core python-gobject webkit2gtk-4.1)` and `optdepends` for
  `chromium`, `tesseract`, `wl-clipboard`, `xclip`, `grim`, `bubblewrap`. Kept in
  `packaging/aur/`.
- **Ubuntu:** a `.deb` from the same archive (`packaging/deb/`), published as a GitHub release
  asset; a PPA or snap later. A snap would confine cuse itself, which fights its purpose; classic
  confinement needs Canonical's review, so it waits.
- **AppImage** of the desktop app (Tauri makes one) for any other distro.
- **Updates:** `uv tool upgrade cuse-cli`, the AUR helper, `apt` from the release's `.deb`. cuse
  never updates itself as root.

**Done when:** a clean Ubuntu 24.04 container and a clean Arch container each install from the
wheel and run `cuse doctor` and a files goal; the AUR package builds with `makepkg` in a clean
chroot (`extra-x86_64-build`); the `.deb` installs with `apt install ./cuse_*.deb`.

## 9. Order of building

1. **Section 2, the gate** (Opus, second-Opus review). Nothing else lands on Linux until the gate protects Linux
   folders and the WSL view of the Windows drives. Tests first.
2. **Phase 1** (Opus splits into: `platform_paths` and the prompt; clipboard; test markers; CI).
   Run under WSL Ubuntu and in both containers. Status in `internal notes`, renamed
   `internal notes`.
3. **Phase 2**, the browser.
4. **Phase 3a**, the seam, with the Windows bench unchanged as its proof.
5. **Phase 3b and 3c** under WSLg (X11) first, then on the owner's Ubuntu and Arch desktops.
6. **Phase 4**: the sandbox (it is already designed) and the key store first; consent and the
   admin helper with a second-Opus review; the rest as small jobs.
7. **Phase 5**, packaging.

Each phase ends as every job here ends: tests, a live run or the bench on Linux, the status file,
the handoff, then commit and push.

## Done when (the whole design)

- On WSL Ubuntu, a clean Ubuntu 24.04 desktop and an Arch desktop, `cuse` installs from a package,
  `cuse doctor` names the platform, the display and what is available, and the `files`, `web` and
  `mixed` bench sets run.
- On the two desktops, the `app` bench tasks that have a Linux counterpart run through AT-SPI.
- The gate refuses the Linux and WSL cases of section 2, by test.
- The sandbox passes its attack set under Linux and is on by default where `bwrap` works.
- The Windows suite and bench are unchanged.

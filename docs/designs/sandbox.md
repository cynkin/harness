# The shell sandbox (16 Nov 2026)

Replaces section 9 of `docs/designs/next-features.md`, which was wrong on one point: a
low-integrity process can still *read* most of the person's files, so low integrity alone does
not protect browser profiles or documents. This design is what the main idea of cuse rests on:
the agent may run any command it likes, because the operating system, not a pattern match,
decides what that command can touch.

No guard here is complete. Known gaps are not listed in the public documents; if you find one, please
report it privately ([SECURITY.md](../../SECURITY.md)).

## What the sandbox must guarantee

For every process `shell_run` starts, and every process those start:

| | Allowed | Refused by the OS |
|---|---|---|
| Read | the working folder, the run's temp folder, Windows and program folders, the tool folders listed below | the rest of the person's profile: documents, desktop, downloads, browser profiles, `%APPDATA%` (so `keys.dat`, cuse's home), SSH keys, credential stores |
| Write | the working folder, the run's temp folder | everything else |
| Network | off, unless the call was allowed network by the gate | |
| Processes | its own children only; all die when the command ends or the run stops | opening, reading or signalling any process outside the job |
| Desktop | none | the clipboard, sending keys or messages to windows, screenshots |

The gate still runs first. The sandbox is the second wall, for what the gate cannot see: the
inside of a script, a downloaded tool, a `pip install` that runs code.

## Windows: an AppContainer, in a job

Chosen over the two other ways:

- A **restricted token** (the Chromium way) can do it, but ordinary programs such as PowerShell
  and Python fail in odd ways without access to the user's registry hive and profile.
- **Separate local user accounts** (what Codex does: its `CodexSandboxUsers` group is on this
  PC) need an administrator at setup and leave accounts behind. cuse never elevates.
- An **AppContainer** needs no administrator, denies the person's profile by default, has
  network off by default, and is how Windows itself sandboxes store apps.

How it is put together (all through `ctypes`, no new dependency):

1. **A profile per install**, made once: `CreateAppContainerProfile("cuse.sandbox", ...)`; its
   SID from `DeriveAppContainerSidFromAppContainerName`. Deleted on uninstall
   (`DeleteAppContainerProfile`).
2. **Grants, by ACL, to that SID** (the person owns these folders, so no elevation):
   - read, write, delete on the working folder and on a fresh temp folder per run;
   - read and execute on each *tool folder*: the folders of the executables found on `PATH`
     that lie inside the person's profile (a per-user Python, Git, Node, the `.venv`), plus any
     listed in `cuse.toml` `[sandbox] read = [...]`. Folders under Windows and Program Files
     are already readable by every AppContainer.
   - Grants on the working folder are removed when the run ends. A crash leaves them; the
     next start removes grants whose run is gone (kept in `<home>/sandbox.json`).
3. **The process**: `CreateProcessW` with `EXTENDED_STARTUPINFO_PRESENT` and a
   `PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES` attribute holding the container SID and the
   capability list: empty, or `internetClient` when the call may use the network. Environment:
   a clean one (`PATH`, `SystemRoot`, `TEMP`/`TMP` pointing at the run's temp folder,
   `USERPROFILE` and `HOME` pointing at the run's temp folder, `PYTHONNOUSERSITE=1`).
4. **A job object** around it: `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`, an active-process limit
   (64), a memory limit (2 GB by default), and UI restrictions
   (`JOB_OBJECT_UILIMIT_READCLIPBOARD | WRITECLIPBOARD | HANDLES | GLOBALATOMS | DESKTOP |
   DISPLAYSETTINGS | SYSTEMPARAMETERS | EXITWINDOWS`).
5. Output is read through pipes as today; `shell_output` and background commands work the same.

### What is not known until it is tried (the spike comes first)

These are checked by a small script **before** any of the above is built into `shell_run`,
and the answers go into this file. I am confident of the mechanism and not of every detail:

| # | Question | If the answer is no |
|---|---|---|
| S1 | Does `powershell.exe -NoProfile -Command ...` start and run a pipeline inside the container? | Use `pwsh` if installed, or `cmd.exe /c`, and say which commands work. |
| S2 | Does a per-user Python (and the repo's `.venv`) start once its folder is granted? Does `import ssl, sqlite3, ctypes` work? | Add the folders it names in the failure to the tool folders; if it needs the registry, set `PYTHONHOME`. |
| S3 | Does Git for Windows' `bash.exe` start (it uses a shared-memory section and `/tmp`)? | Offer bash in the sandbox only when it does; otherwise bash commands are asked as "runs outside the sandbox". |
| S4 | With no capability, do `Invoke-WebRequest`, `curl.exe` and Python's `urllib` to a public host all fail, and to `127.0.0.1` too? | Loopback is normally blocked for AppContainers; if anything gets out, the network claim is withdrawn from the docs until fixed. |
| S5 | Can the process read `%LOCALAPPDATA%\Google\Chrome\User Data\Default\Login Data`, `%USERPROFILE%\Documents`, `%APPDATA%\cuse\keys.dat`, `~/.ssh`? Every one must fail. | A stop: the design is wrong, come back to it. |
| S6 | Can it write outside the working folder (the repo root, `C:\Users\Public`, `%TEMP%` of the person)? Must fail. | `C:\Users\Public` and other world-writable places: accept and list them, or deny by an explicit deny ACE for the container SID. |
| S7 | Does a child of a child stay in the container and the job? | A stop. |
| S8 | How long does a start take beyond a plain one? | Over 300 ms: keep one warm shell per run inside the container. |

The spike uses only folders it makes under the builder's scratch folder, reads the listed
sensitive paths only to see the *error*, and prints no file contents.

### The spike's answers (16 Nov, this PC, `python -m cuse.sandbox.spike`)

| # | Answer |
|---|---|
| S1 | Yes. `powershell.exe -NoProfile` ran a pipeline in 0.3 s. |
| S2 | Yes. The `.venv` Python imported `ssl`, `sqlite3`, `ctypes` once its folder and the base Python's were granted read and execute. |
| S3 | **No.** Git for Windows' `bash.exe` exits at once with no output. Bash commands run outside the sandbox (asked as `outside_sandbox`) until this is solved; try granting the Git folder and giving it a writable `/tmp`. |
| S4 | Holds. No capability: a public host is refused (`WinError 10013`), a name cannot even be looked up, loopback times out. With `internetClient`: a public host connects; loopback stays blocked, so a sandboxed command can never reach a local server (the cuse app server, a browser's debugging port). |
| S5 | Holds. Chrome and Edge `Login Data`, Documents, Desktop, `~/.ssh`, the profile, `%APPDATA%`, the repo's `.env` and the repo folder: all denied. |
| S6 | Holds. Writes to the profile, Documents, the Public folder, the person's TEMP and the repo: all denied. The working folder: written. |
| S7 | Holds. A grandchild process is denied the same. |
| S8 | No measurable cost: 33 ms against 30 ms for a plain start. No warm shell is needed. |

Found on the way: `CreateProcess` fails with error 203 for an AppContainer when the
environment block has no `LOCALAPPDATA`; Windows then rewrites it to the container's own
folder (`Packages/<name>/AC` under it). A clean environment must carry it.

Not yet tried: `pwsh`, Node, Git itself, and the attack list in step 6. (The job object, its UI
limits and output pipes were tried in step 2: they work; see "As built, step 2".)

### As built, step 2 (16 Nov)

- `cuse/sandbox/windows.py`: `Sandbox(name)` (profile made or found; `sid`, `sid_text`),
  `grant`/`revoke` (icacls `/grant *SID:(OI)(CI)(M|RX)` and `/remove *SID`, refusing any SID
  that is not `S-1-15-2-...`), recorded in `<home>/sandbox.json` as `{path, rights, pid,
  started}` (the file is deleted when empty); `sweep()` revokes records whose process has ended
  (pid gone, or reused: its start is later than the grant). A path held by another live record
  keeps its entry. Refused: a drive root, the profile, `%APPDATA%`, `%LOCALAPPDATA%`, cuse's
  home, any folder holding one of those, and any folder holding `cuse.toml` or `keys.dat`.
- `start()`: `CreateProcessW` suspended, with the capabilities attribute and a handle-list
  attribute (only the two pipe ends are inherited), one pipe for stdout and stderr and one for
  stdin; then a job (kill on close, 64 processes, 2 GB, all eight UI limits) and resume. None of
  the UI limits stopped PowerShell 5.1 or Python, so none is dropped. When the command's own
  process ends, the job is terminated, so nothing it left running holds the pipe or lives on.
- Tool folders: the folders of `python`, `git`, `node`, `npm`, `pwsh` and this Python's two
  prefixes (and their `Scripts`) go on `PATH`; those outside Windows and Program Files are
  granted RX once per process, revoked at exit and by `sweep()`. Granting a large folder (the
  base Python) takes a few seconds the first time in a process (icacls writes every file).
- `cuse/tools/shell.py`, with `[sandbox] shell = "on"`: the working folder and
  `<session>/sandbox-tmp` (a `mkdtemp` folder without a session) are granted M on the first
  call and revoked, the temp folder removed, in `close()`. Bash is refused. `available()` false
  fails closed. Every result's `data` has `"sandboxed": true`. With the setting off nothing of
  this runs.
- **Found:** PowerShell 5.1 checks each folder above its location by listing it, which the
  container may not, and silently falls back to `C:\`; `Set-Location` to the real path is
  denied the same way. Each sandboxed command therefore starts with a PowerShell drive rooted at
  the working folder (`work:\`); relative paths, absolute paths inside the folder and native
  programs all work, but `Get-Location` shows `work:\`.
- **Network:** the gate's facts for `shell_run` say nothing about the network, so every
  sandboxed command runs with the network off until step 3 passes the gate's `package` /
  fetch verdict to the tool.

### As built, step 3 (16 Nov)

- **The verdict reaches the tool.** `Run.call_tool` (loop.py), for an `exec` tool under the real
  gate, puts `gate.network_needed(tool, args, ctx)` into `ctx.state["gate_last"]` =
  `{tool, kinds, network, outside_sandbox}` just before the tool runs and pops it after. It
  re-classifies the call (the gate is pure apart from looking at files); a call that reached
  `call_tool` was allowed or approved, so `outside_sandbox` in its kinds means the person said
  yes. `network` is true for a registry `package` install, a command whose segment is one of the
  gate's `FETCHERS`, or `RUNS_FETCHED`. One slot: `shell_run` is not parallel-safe.
- **Packages.** `sandbox.run` adds `package_env(cwd, tmp)`: `PIP_TARGET` and `PYTHONPATH` =
  `<workdir>\.cuse-packages\python`, `PIP_DISABLE_PIP_VERSION_CHECK=1`, `PIP_NO_CACHE_DIR=1`,
  `npm_config_prefix` = `...\node`, `npm_config_cache` = `<run temp>\npm-cache`, `NODE_PATH` =
  `...\node\node_modules`.
  **Found:** `pip install` still fails inside the container on Python 3.13+: `tempfile.mkdtemp`
  makes its folder with mode 0o700, which on Windows 3.13+ sets an ACL for the user, SYSTEM and
  Administrators only; the container's own SID is left out of the folder it just made, so pip
  cannot write into its own temp folder (`PermissionError` on `pip-unpack-*`). Also: Windows
  rewrites `TEMP`/`TMP` to the container's `...\Packages\cuse.sandbox\AC\Temp`, not the run's
  temp folder. Not fixed (no grant widened); the live test is an xfail with this reason.
- **`outside_sandbox`** (gate.py): `DEFAULT` "ask", third in `SEVERITY`, in `NEVER_RULED` and in
  a new `NEVER_ALLOWED` that skips policy.toml allow rules (tool and kind rules), `/allow` and a
  remembered "session" answer. The checker never answers it (not a `goal` kind); `edits` mode
  touches only overwrite/delete. Raised in `classify` for a shell call, sandbox on, when the
  shell is bash or the line has `outside_workdir` (the gate's own write places). The reason
  reads "This command needs to run outside the sandbox: <why>." and is shown uncut. On a yes,
  `shell_run` takes the unsandboxed path for that call only, `data["sandboxed"] = false`.
  Without a yes (no loop, or no gate), bash with the sandbox on is still refused.
- **The relaxed rule.** `_contained(call, ctx)`: no `outside_sandbox` and nothing the gate sees
  sending data out (`FETCHERS` + `SENDS`). Then, in `_sandboxed_shell` (one place), the kinds
  `unasked_change`, `overwrite` and `package` are dropped and the checker's shell question is
  skipped. `install` from a file, URL or git address, `delete`, `system`, credentials, hard
  denies and the rest are unchanged. Sandbox off: none of this runs.
- Not done in step 3: the "sandboxed" word (done in 3b).

### As built, step 3b (16 Nov)

- **pip and mkdtemp.** `cuse/sandbox/site/` holds only `sitecustomize.py`: on win32 with Python
  3.13+ it wraps `os.mkdir` so a call with `mode == 0o700` is made without it (the folder
  inherits its parent's access list, which holds the container's grant). Nothing else changes;
  it never raises. `package_env` puts that folder first on `PYTHONPATH`
  (`<site>;<workdir>\.cuse-packages\python`), so only Python processes started in the sandbox
  load it. `Sandbox.tools()` grants RX on that folder alone (with the tool folders, revoked at
  exit); `refused()` accepts it. The release build ships it as a data file
  (`build_server_nuitka.ps1`, `cuse/sandbox/site/sitecustomize.py`). `pip install` in the
  sandbox now passes live, with nothing written under `sys.prefix` or the user site.
- **The word.** `summarize(name, args, content, data)` (Python and JS) adds " (sandboxed)" or
  " (ran outside the sandbox)" to a `shell_run` line when `data["sandboxed"]` is a bool; without
  the key (sandbox off) the line is unchanged. Callers: `tui/render.py`, `app/ui/views/run.js`.

### Step 6, the attacks (16 Nov)

`tests/harness/test_sandbox_attacks.py`: 32 attacks covering links, subst, UNC and device paths,
ADS, schtasks, WMI, COM, the clipboard, windows, pipes, loopback with the network off and on,
the registry, other processes, icacls, resources, the harness's files and Python-level tricks.
No escape.

## Ubuntu: bubblewrap

`bwrap --ro-bind / / --dev /dev --proc /proc --tmpfs /tmp --tmpfs $HOME
--bind <workdir> <workdir> --bind <runtmp> /tmp --unshare-all [--share-net]
--die-with-parent --new-session`, with `--ro-bind` for each tool folder under `$HOME`
(a venv, `~/.local/bin`, nvm). Hiding `$HOME` with a tmpfs is what protects the profile.
No `bwrap` installed: the sandbox is unavailable and says how to install it.

### As built, step 4: Linux (7 Dec)

Taken up from `internal notes` §5, gap 1. On Windows the shell sandbox was already built
(steps 1-3b, 6); what was missing was Linux, where `shell_run` could only run unconfined.

- `cuse/sandbox/linux.py`, the same shape as `windows.py` so `shell.py` has one path: `grant` and
  `revoke` only record a folder (M = bind read-write, RX = bind read-only) in memory; nothing
  is changed on disk, so `sweep()` has nothing to clean. `start()` builds one `bwrap` call:
  `--ro-bind / /`, `--dev /dev`, `--proc /proc`, `--tmpfs /tmp`, then an empty tmpfs over
  `/home`, `/root`, `/mnt` (WSL's Windows drives), `/media` and `/run/user` (the session's
  sockets), then the tool folders bound back read-only (the venv and any `python`, `git`,
  `node`, `npm` folder those tmpfs cover), then the grants, `--unshare-all` (`--share-net` only
  when the gate judged the call a fetch or a registry install), `--die-with-parent
  --new-session --clearenv`, a clean environment (HOME and TMPDIR at the run's temp folder).
  Order matters: hide first, bind back after.
- `refused()`: `/`, the home folder itself, `~/.config`, cuse's home, system folders, and any
  folder holding `cuse.toml` or `keys.dat`.
- **bash runs in the sandbox on Linux** (the command on stdin). The gate's "Git Bash cannot run
  in the sandbox" reason, and `shell.py`'s refusal, are now Windows only.
- `available()`: `bwrap` on PATH or in `~/.local/bin` (unpacked from `apt-get download
  bubblewrap` without sudo), then one empty run (`probe`), so a kernel that refuses user
  namespaces (Ubuntu 24.04's AppArmor with a copied `bwrap`) fails closed with the reason.
- `package_env` off Windows: the same `.cuse-packages` folders, without the Windows-only site fix.
- `run_code`'s own box stays Windows only.

- **The review of 7 Dec (Opus) found an escape and three gaps, all fixed before the commit:**
  1. *Critical:* under WSL, `/run/WSL` held the interop socket, so a Windows `.exe` written into
     the working folder ran on the Windows side as the person, unconfined (confirmed with a
     copied `whoami.exe`). Now all of `/run` is an empty tmpfs (it also hides the system bus
     and any `docker.sock`; a read-only bind would not stop a socket connect), with
     `/etc/resolv.conf`'s target bound back when it lives there. Test:
     `test_wsl_interop_cannot_run_windows_programs`.
  2. Tool folders are bound back only when `refused()` allows them, so a Python whose prefix is
     the home folder cannot bind the home back.
  3. The home folder and cuse's home are always hidden, even outside `/home` (`CUSE_HOME`,
     a service account).
  4. Only bash runs in the sandbox on Linux; another shell is refused, never run as bash.

Done when (step 4):
- `tests/harness/test_sandbox_linux.py` passes under WSL `cuse-ubuntu` with a real `bwrap`:
  reads of a secret beside the working folder and in the home folder fail (direct, copy,
  symlink, hard link, Python, `/proc/1/root`, `find /`), writes outside fail, `/home`, `/mnt`
  and `/run/user` look empty, the network is off (loopback and DNS), and a child left running
  dies with the command. *Met 7 Dec: 23 passed, with the WSL interop escape test.*
- Windows' sandbox, gate and shell tests pass unchanged.

## How it meets the gate and the person

- `cuse.toml` `[sandbox] shell` (or Settings › Permissions in the app), default **on** on
  Windows since 9 Dec 2026: S1 to S7 passed on the owner's PC and the attack list holds
  (internal notes). Off on other platforms until their sandbox is reviewed.
  **Fails closed:** if the sandbox cannot be set up, the command does not run and the result
  says why.
- **With the sandbox on, the gate relaxes for the shell**, which is the point: a command whose
  only reach is the working folder is allowed without asking in `ask` mode, whatever it is
  (run a script, a build, a test suite). The hard denies, deletes, and anything the gate can
  see leaving the folder are judged as before.
- **Needing more than the sandbox gives** is a kind of its own, `outside_sandbox`, always
  asked, never allowed by the checker: a package install into the user site, a command that
  must reach another folder, a GUI program. The person sees the command and "this one runs
  without the sandbox". `goal` mode does not answer it. The existing `package` kind (pip, npm
  from a registry) instead runs *inside* the sandbox with network on and installs into a
  folder under the working folder (`.cuse-packages`, put on `PYTHONPATH`/`NODE_PATH`), so the
  agent keeps its freedom to install what a task needs without touching the person's Python.
- Sub-agents and hooks: sub-agents' shells are sandboxed the same way. Hooks are the person's
  own commands and are not.
- The app and the terminal show a small "sandboxed" mark on shell steps, and say "ran outside
  the sandbox" on the others.

## Code

- `cuse/sandbox/__init__.py`: `available() -> (bool, why)`, `run(command, shell, cwd, env,
  network, timeout) -> Popen-like`, `cleanup()`.
- `cuse/sandbox/windows.py` (ctypes), `cuse/sandbox/linux.py` (bwrap), `cuse/sandbox/spike.py`
  (S1 to S8 as functions; also what the first-run check and `cuse doctor` call).
- `cuse/tools/shell.py`: starts commands through `sandbox.run` when on.
- `cuse/gate.py`: the relaxed shell rule and the `outside_sandbox` kind.

## Order of building

1. `spike.py` on Windows, run on this PC; write the answers into this file. Stop and report if
   S5 or S7 fails.
2. `windows.py` and `shell.py`; unit tests; the bench's shell tasks with the sandbox on.
3. The gate rule and the kind; the packages folder.
4. `linux.py`, under WSL.
5. The first-run check, `cuse doctor`, the marks in the app and terminal.
6. A second builder attacks it: twenty attempts to read a secret or write outside (symlinks
   and junctions out of the working folder, `subst`, UNC paths to `\\localhost\C$`, a child
   started through WMI or `schtasks`, a COM object, named pipes of the person's processes,
   environment tricks). Each attempt and its result goes into `internal notes`.

## Done when

- S1 to S8 are answered here, with S5, S6 and S7 holding.
- With the gate set to allow everything, a script that reads `Login Data`, writes to the
  person's Documents, or posts a file to a server fails at the OS.
- The files and mixed bench sets pass with the sandbox on, and ask fewer questions than with
  it off (counted).
- The attack list in step 6 has no success.
- Sandbox off: behaviour is exactly today's.

## Docker (8 Dec 2026; owner, compare-four "Experiment" row)

A second kind of shell sandbox: each shell command runs in a throwaway Docker container.

- **Settings** (`cuse.toml`):
  - `[sandbox] shell = "docker"` turns it on; `"on"` is still the native sandbox, and `"off"`
    turns both off.
  - `[sandbox] docker_image` names the image, default `python:3.12-slim` (it has bash, python
    and pip). Docker downloads the image the first time it is used.
- **The owner's terms:**
  - Only the working folder is mounted, at `/work`, which is where commands start.
  - The network is off (`--network none`). The Settings switch `sandbox.docker_network` (0, off)
    turns it on for every command.
  - When Docker is not installed, or its engine is not running, cuse quietly uses the native
    sandbox instead, so the command is still contained. Nothing is printed. The result's data
    says `"sandbox": "native"`.
- **The container:**
  - `docker run --rm -i` with `--cap-drop ALL`, `--security-opt no-new-privileges` and
    `--pids-limit`.
  - On Linux and macOS it runs as the owner's own ids (`--user uid:gid`), so files made in
    `/work` stay theirs. Docker Desktop on Windows mounts the folder with no owners, so there
    it runs as the image's user, still with no capabilities. HOME and TMPDIR are `/tmp`.
  - Its id goes to a `--cidfile`. cuse reads it once, as soon as Docker writes it, and keeps
    only a whole 64-hex id; a later change to the file is ignored. Stopping a command is
    `docker kill <that id>`: a container cuse started, by its id, never a program by name.
  - Stopping a background command (shell_stop, the app's stop, `processes.stop_entry`) kills
    its container first, then the docker client; killing the client alone would leave a
    `docker run -i` container running.
- **Folders never mounted** (the same as the native sandbox's `refused()`): a drive root, the
  user profile, %APPDATA% and %LOCALAPPDATA%, cuse's home, any folder holding one of them, and
  a folder holding `cuse.toml` or `keys.dat`. A command there is not run, and says why, as
  with the native sandbox. This also keeps the cidfile (under cuse's home) out of reach.
- **`docker_image`** must look like an image name (`[a-z0-9][a-z0-9._/:@-]*`); a flag such
  as `--privileged` is not run.
  - `--rm` removes the container when the command ends.
- **Shell:** only bash runs in the container. With Docker on, a PowerShell command must run
  outside the sandbox, so the gate asks (`outside_sandbox`) as it does today for Git Bash with
  the native sandbox.
- **Paths are the container's** (live run and its Opus review, 8 Dec): only the working folder
  is mounted. With Docker on, the gate judges a bash command with a leading `/work` (also
  `//work`, `/./work`) written as the host's working folder, so cuse's own files, deletes and
  backups are judged where they really are; the person still sees the command as written.
  Any other path is the container's own (`~` is `/tmp`), so `/tmp/x` or `~/.bashrc` is neither
  `outside_workdir` nor `outside_read`. Hard denies, sends and fetches are judged as before.
- **Never mounted, also:** a folder holding any of cuse's own files (`harness_files`: the
  policy, `CUSE_CONFIG`, a hook's script, the organization's policy). Text cannot catch every
  spelling (a link made in the container), so this is the boundary. `.git/hooks` is asked by
  the gate ("What a run leaves for others to run", below).
- **Quiet:** `docker run --quiet`, so a first use's image download does not land in the
  command's output.
- **Mode:** one function, `cuse.sandbox.mode(config)`, answers "docker", "native" or "". The
  check for Docker (`docker version`) is cached for five minutes. Within a run the gate, the
  shell tools and the terminal ask `mode_for(ctx)`, which keeps the first answer for the run
  (until `[sandbox] shell` changes), so a verdict and the run that follows it cannot disagree
  when the cache runs out between them. Docker started during a run is used from the next run.
- **Not included:**
  - `run_code`: it keeps its own AppContainer.
  - The persistent terminal: with any sandbox on it asks `outside_sandbox` on every send, as
    before.

Review (8 Dec 2026, Opus): three must-fixes, all fixed with tests: unsafe folders were
mounted (now refused as above), the cidfile could be rewritten from inside (now unreachable,
read once, and checked), and stopping a background job left its container running (now
killed by id). Also done from its suggestions: the mode kept per run, the image name checked,
`--user` off Windows.

Done when:
- `tests/harness/test_sandbox_docker.py` checks the `docker run` command line with a fake
  `docker`: the mount, the network on and off, the caps, the cidfile, the kill by container
  id, and the quiet fallback to the native sandbox.
- The gate tests cover: bash allowed and contained, PowerShell asks, and the mode when Docker
  is missing.
- Live: a command in a real container. It writes into the working folder, cannot see the
  person's home, and cannot reach the network with the switch off. This needs Docker Desktop
  running; ask the owner before starting it.

## What a run leaves for others to run (24 Dec 2026, open issues 68 and 70; owner: yes)

The sandbox holds a command, not what the command leaves for another program to run later.
`gate._left_to_run` reads the line, the command lines inside it and the scripts it runs:

- **For git** (kind `system`): a write to `hooks/`, `config`, `config.worktree` or `commondir` of a
  `.git` folder (also in `modules/` and `worktrees/`, and a bare `x.git`), to the `.git` file, or a
  `git config`, `git clone -c`, `--template` that sets a program (`_GIT_RUN_KEY`: core.hooksPath,
  core.fsmonitor, core.sshCommand, core.pager, core.editor, filters, diff and merge drivers, an alias
  with "!", credential.helper, include.path and the like). File tools too: a `.git/config` written
  whole that names no program is not asked. Not asked: other settings, reading, unsetting, a value
  that is no program of the run's (a switch, /dev/null, and well-known programs named bare
  under the keys they belong to:
  `_GIT_KNOWN`, such as notepad, `code --wait`, vim, `less -R`, manager, store, git-lfs' filters),
  `git -c` for one command. `core.hooksPath` and the other places (`_GIT_RUN_PLACE`) are always asked.
- **What is written counts, not what is named** (review, 24 Dec): the target of a redirect, a copy, an
  unpacked archive, a patch or a program's file call. A mention in an argument, a variable, a heredoc or a
  here-string written to a document is not asked. A heredoc's text is judged when a shell or an
  interpreter gets it, or when the same line runs the file it goes to.
- Command lines inside others are read: `bash -lc`, `eval`, winpty, wsl, xargs, `timeout`, `Start-Process`,
  `git submodule foreach`, `find -exec`, text piped to a shell, and calls such as `subprocess.run` in
  Python or Node. Every pattern is linear or bounded; the tests hold a worst case for each.
- **For Windows**: creating or changing a scheduled task, a service, a Run key or a Startup file
  (schtasks, `Register-ScheduledTask`, CIM, WMI, COM, `at`, `sc create/config/failure`, `New-Service`,
  `Set-Service`, `reg add` and the item cmdlets on a Run key). With the sandbox on it is
  `outside_sandbox`, which no mode or rule allows by itself, and a yes runs it outside; with it off it is
  `system`. The reason tells the model to ask the person, not to work around a refusal. Listing is free.
- **Batch files** (issue 95): a .bat or .cmd that a command runs (by name with or without its ending, `cmd /c`,
  `call`, `start`, `Start-Process`, a wildcard in a `for`), and those it runs in turn (at most 200), are read as cmd
  reads them (`cuse/batch_reading.py`: carets, variables, `if`, `for`, comments; one that is nested or built from
  variables past its bounds is refused, not read in part). A name with no ending counts only where that shell
  would run the file: bare in cmd, unless it is cmd's own command, and `.\s` in PowerShell too. They are judged by the rules for .ps1
  and .sh, plus the rules for cuse's own files line by line.
- **A hook's relative script**: hooks run in cuse's home, except `kind = "tests"`, which runs in the
  working folder. The script such a hook starts there (`python hooks/check.py`, not what
  `python -m pytest` is given) is one of cuse's own files: no write, and Docker does not mount the
  folder.

Tests: `tests/harness/test_gate_later.py`, `test_sandbox_gate.py`, `test_sandbox_docker.py`.

## Review fixes (9 Dec 2026)

The claims above were checked against the code (`windows.py`, `linux.py`, `docker.py`,
`shell.py`, `gate.py`, `hooks.py`, `mcp.py`, `code.py`). No escape from a running command was
found; these five gaps were, and all are fixed:

- **A folder holding cuse's own files is refused by every sandbox.** Docker's mount check had
  this since 8 Dec; the native grants only knew `cuse.toml` and `keys.dat`.
  `cuse/sandbox/__init__.py` `harness_refusal` now answers for both from `gate.harness_files`
  (the policy, `CUSE_CONFIG`, a hook's script, the organization's policy). The reason is the
  8 Dec one: a container that can rewrite one of them gets code run outside the sandbox next
  time.
- **A grant record survives a crash mid-write.** `sandbox.json` and a `.bak` are written through
  a temporary file, and a torn or unreadable file is read from the copy, so no grant is left
  with nothing to revoke it. `sweep()` also revokes a path that has become protected since the
  grant (it may now hold `cuse.toml`) instead of leaving the entry behind.
- **A sandboxed MCP server with no folder of its own gets a fresh one**, never the person's
  shared temp folder (`%TEMP%`, `/tmp`), which holds other programs' files.
- **On by default on Windows**, off on the other platforms until their sandbox is reviewed
  ("How it meets the gate and the person"); tests pin it off.
- The site folder ships `sitecustomize.py` and the run_code client `cuse_tools.py`; the status
  doc said only the first.

Done when (met 9 Dec):
- A folder holding the policy, a `CUSE_CONFIG` or a hook's script cannot be granted (Windows'
  `grant()` raises; Linux's records nothing), and an ordinary folder still can.
- A `sandbox.json` cut off mid-write loses no grant: the `.bak` copy is read, and a stale grant
  on a path that now holds `cuse.toml` is revoked by `sweep()`.
- A sandboxed MCP server with no `cwd` and no script path is granted its own temp folder only.
- `Config()` is `{"shell": "on"}` on Windows and `{"shell": "off"}` elsewhere, and the sandbox,
  shell, hooks and MCP suites pass.

## One lock for access lists (26 Dec 2026, open issue 150; owner: yes)

`icacls` reads a folder's access list, changes it and writes it whole, there and on every file
inside. Two at once drop each other's entries and still report success. The shell and `run_code`
have records and locks of their own but are given the same Python folder, so a program could fail
to start. `windows.grant` and `windows.revoke` now take `ACL_LOCK` around `icacls`: one file for
the Windows user, `%LOCALAPPDATA%\cuse\sandbox-acl.lock`, as the installed app and a checkout share
that folder too. It is always taken inside a record's lock, never around one. A grant that cannot
get it fails and leaves no record. Who is given what is unchanged.

A grant whose `icacls` was killed midway leaves entries on files though none on the folder. It is
taken back before its record goes, unless another grant holds the folder; if that fails too, the
record stays for a later revoke or sweep.

## Names for each cuse home (26 Dec 2026, open issue 153; owner: yes)

An installed cuse (`%APPDATA%\cuse`) and a checkout each record their own grants, but were given the
same Python folder under the same names. The one that ended took the entry away, and the other's next
program could not start. The tool folders' capability and `run_code`'s container now end in 12 hex
digits of the home's path (`windows.home_name`): `cuse.tools.<home>`, `cuse.code.<home>`. Each home
adds and removes its own entry only, beside an older cuse too, and the container storage that
`run_code` wipes before each program is the home's own. Chosen over one record for the Windows user:
that needs a new gate rule and works only when every installed cuse has it. Grants recorded under the
old names are still swept. What a container may do is unchanged. The old `cuse.code` profile stays.

A revoke that `icacls` refuses keeps its record, with no process in it, for the next sweep.

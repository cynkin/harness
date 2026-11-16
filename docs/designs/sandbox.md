# The shell sandbox (16 Nov 2026)

Replaces section 9 of `docs/designs/next-features.md`, which was wrong on one point: a
low-integrity process can still *read* most of the person's files, so low integrity alone does
not protect browser profiles or documents. This design is what the main idea of cuse rests on:
the agent may run any command it likes, because the operating system, not a pattern match,
decides what that command can touch.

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
  shell is bash or the line has `outside_workdir` (the gate's own write places). A program with
  a window: the gate knows nothing of it for the shell, so that case is left out. The reason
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
No escape. Results and findings are in `docs/status/sandbox-attacks.md` (it replaces "into
`docs/status/sandbox.md`" below).

## Ubuntu: bubblewrap

`bwrap --ro-bind / / --dev /dev --proc /proc --tmpfs /tmp --tmpfs $HOME
--bind <workdir> <workdir> --bind <runtmp> /tmp --unshare-all [--share-net]
--die-with-parent --new-session`, with `--ro-bind` for each tool folder under `$HOME`
(a venv, `~/.local/bin`, nvm). Hiding `$HOME` with a tmpfs is what protects the profile.
No `bwrap` installed: the sandbox is unavailable and says how to install it.

## How it meets the gate and the person

- `cuse.toml`: `[sandbox] shell = "on" | "off"`, default **on** once S1 to S7 pass on the
  person's PC (a first-run check runs them quietly and records the result). **Fails closed:**
  if the sandbox cannot be set up, the command does not run and the result says why.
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
   environment tricks). Each attempt and its result goes into `docs/status/sandbox.md`.

## Done when

- S1 to S8 are answered here, with S5, S6 and S7 holding.
- With the gate set to allow everything, a script that reads `Login Data`, writes to the
  person's Documents, or posts a file to a server fails at the OS.
- The files and mixed bench sets pass with the sandbox on, and ask fewer questions than with
  it off (counted).
- The attack list in step 6 has no success.
- Sandbox off: behaviour is exactly today's.

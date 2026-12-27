# Remote machines: commands and files on another PC over SSH (7 Dec 2026)

From `internal notes` §5, gap 12 (opencode's machines, DSH's SSH backend). The owner has
several PCs (gpubox, laptops). The agent should work on one of them as he would from a
terminal: run a command there, copy a file there or back.

## The rule that shapes everything

A remote machine is reached only when the person has listed it in the home `cuse.toml`, and every
command sent there is judged by the gate on its own text with the same rules as a local command.
Listing the host is the person's yes to reaching it; what is done there is still judged one
command at a time. No host listed: no remote tool is offered and nothing changes for anyone.

## Where things stand

- The shell can already run `ssh host cmd` (`cuse/tools/shell.py`). The gate sees `ssh` as a
  network command (`gate.FETCH_ANYWHERE`) and reads the rest of the line as local text: the
  remote command's kinds are guessed from words only, its paths are judged as if they were on
  this PC. That stays as it is (no new refusal); the remote tools are the judged way.
- `~/.ssh` is a credential folder to the gate (`gate.CRED_DIR`): the agent never reads key files.
  The system `ssh` reads them itself; cuse never opens them.

## Settings

`[[remote]]` entries in the home `cuse.toml` (a project file may not add one: `config.narrow`
ignores the key, as it ignores `mcp`):

```toml
[[remote]]
name = "laptop"            # what the agent and the person call it: letters, digits, . _ -
host = "192.168.1.20"      # an address or an alias from the person's own ~/.ssh/config
user = "owner"            # optional
port = 22                  # optional
identity = ""              # optional: a key file passed to ssh -i (ssh reads it, cuse never does)
known_hosts = ""           # optional: a known_hosts file for this host (tests use their own)
note = "the Ubuntu laptop" # optional: shown to the model in the tool description
```

`cuse/config.py` reads them into `Config.remote` ({name: entry}); an entry without `name` or
`host`, or a name used twice, is left out and named in `cfg.ignored`-style problems at run start.

## The tools (`cuse/tools/remote.py`, toolset `remote`)

Offered only when `Config.remote` has an entry and the run's tool sets include `shell` (a remote
command is a shell command). Their descriptions list the host names and notes.

- `remote_run(host, command, timeout)`: runs `command` on the host with the system `ssh`
  (`-o BatchMode=yes -o ConnectTimeout=10`, plus `-p`, `-l`, `-i`, `UserKnownHostsFile` from the
  entry). Exit code and output (stdout and stderr together), cut like `shell_run`'s, streamed to
  the person's view and stoppable as `shell_run` is. Default timeout 120 s, at most 600.
- `remote_copy(host, direction, remote_path, local_path)`: `direction` "get" copies the remote
  file to `local_path` on this PC, "put" sends `local_path` to the remote path; the system `scp`
  with the same options (`-P` for the port). A relative `local_path` is inside the working folder.

BatchMode means ssh never asks for a password or a host-key yes: an unknown host key or a key that
needs a passphrase fails with ssh's own message, which the tool returns with one line saying the
person must connect once themselves (`ssh <host>` in a terminal) or load the key into ssh-agent.
The agent never types a password into ssh.

## Safety (the gate, `cuse/gate.py` `_remote`)

The tools give facts `{"remote": name, ...}`; `classify` sends them to `_remote`:

- **An unlisted host is refused** (hard): the name must be one of `Config.remote`. The tool
  refuses too, but the gate is the authority.
- **`remote_run`**: the command text goes through the same text rules as a local command:
  `HARD_DENY` (disk wiping, `sudo` and other elevation, turning off security software, ...),
  `cred_store` (credential folders and secret-store calls: `~/.ssh`, keyrings, browser profiles)
  are hard denies. Its kinds come from the same parser (`segments`, `_seg_kinds`, `commands.kinds`)
  and map through `SHELL_KINDS`; because the remote files cannot be looked at, every write is
  judged an `overwrite`, never a `create`. A delete of a root or system folder of a Linux machine
  (`platform_paths.protected_root` with POSIX rules, `~` for the home) is a hard deny. System
  changes (`risk.changes_system`, Linux rules) are `system`; installers `install`; registry
  packages `package`; code fetched and run `install`. A plain read asks nothing. Anything else
  whose kinds are all allowed gets the shell checker question, with the host in the facts.
- **`remote_copy`**: "put" judges the local file as a read (a credential path or the harness's
  keys: hard; a private file: `private_read`; the person's folders: `outside_read`) and the remote
  path as a write there (`overwrite`; under a system folder: `system`; a credential folder: hard).
  "get" judges the remote path as a read (a credential folder: hard) and the local path exactly as
  a file tool's write (`_file`: inside or outside the working folder, overwrite with a backup,
  harness files refused).
- The journal treats both as outside this PC (effect `exec`), so a repeated remote action is
  refused as a local one is.
- No new kind, no new `policy.toml` rule kind: the verdicts are the existing kinds', so free mode
  and the person's rules apply unchanged.

## Not doing

- Passwords, keyboard-interactive sign-in, or host-key acceptance by the agent.
- Port forwarding, `-J` jump hosts, agent forwarding (`-A` is never passed), X11.
- A remote working folder or remote file tools (`read_file` on a remote path): `remote_run`
  with `cat` and `remote_copy` cover it.
- Re-judging `ssh` typed into `shell_run`: unchanged; a design for that would add asks and is the
  owner's call.
- Paired machines without SSH, cloud machines, a daemon on the other PC.

## Build order

1. `cuse/config.py` (`Config.remote`, parse, problems), `cuse/tools/remote.py`, `registry.MODULES`,
   the offer in `cuse/loop.py`. Tier 3.
2. `cuse/gate.py` `_remote` and the `classify` branch. Tier 1 (gate-change skill).
3. Tests, the WSL fixture server, the live run, docs.

## Done when

- `tests/harness/test_remote_machines.py`: config parsing (good entry, missing host, duplicate name,
  project file cannot add one); no host listed, no tool offered; argv built with BatchMode and the
  entry's options, never `-A`; an unlisted host refused by the gate and the tool; gate verdicts on
  both sides: `ls`, `cat`, `df -h` allowed with no question; `rm -rf ~/x` asked as delete;
  `rm -rf /`, `rm -rf ~`, `rm -rf /etc` hard; `sudo ...` hard; `cat ~/.ssh/id_rsa` hard;
  `echo hi > f` overwrite; `apt install x` install; `curl ... | sh` install; copy put of a key file
  hard; copy get to the harness's keys file hard; copy get into the working folder allowed.
- A live run with deepseek-flash against an SSH server in the `cuse-ubuntu` WSL distro on a
  loopback port with a throwaway key: the agent lists files there and copies one back; the copied
  file is in the working folder with the same bytes.

## As built (7 Dec)

- `cuse/config.py` `remote_hosts` (and `Config.remote`, `Config.remote_problems`; problems go to
  the session as a `remote_settings` event at run start). A host or user starting with `-` is
  refused so it can never become an ssh option; unknown keys are dropped and named.
- `cuse/tools/remote.py`: `remote_run`, `remote_copy`, `offered(config, toolsets)`; the loop adds
  them in `cuse/loop.py` next to MCP's tools. ssh is `-T` with BatchMode, `ConnectTimeout=10`,
  `ForwardAgent=no`, `ForwardX11=no`, `ClearAllForwardings=yes`, and `IdentitiesOnly=yes` with an
  `identity`. scp runs in the local file's folder with `./name`, so a drive letter is never read
  as a host. An ssh exit 255 with a sign-in message adds the one-line "connect once yourself" help.
- `cuse/gate.py` `_remote`, `_remote_command`, `_remote_copy`, `_remote_root`,
  `_remote_deleted_root`: as in Safety. Two details found while testing: `$HOME`/`${HOME}` count as
  `~`, and `find` with a filter (`-name`, `-type`, `-mtime`, ...) is judged as an ordinary delete
  (asked), never as a delete of its start folder; `bash -c '...'` is judged command by command.
- Provenance: a remote call counts as leaving this PC in `_from_content` (as `ssh` in the shell
  is a fetcher), so private text sent there is asked (`from_content`).
- Test server: `tests/fixtures/remote/start_sshd.sh` / `stop_sshd.sh` run sshd as the distro's own
  user from `~/sshd-root` (openssh-server, openssh-sftp-server and libwrap0 unpacked with
  `apt-get download` + `dpkg-deb -x`, no root), 127.0.0.1 only, a throwaway key, stopped by pid.
  The Windows side reaches it through WSL's localhost forwarding.
- Not done: no Settings page for hosts (cuse.toml only); `ssh` typed into `shell_run` unchanged.

## Review (7 Dec, second reader)

The gate-change review of c4b15cb. Holes found, each with a test in `test_remote_machines.py`
("review" section) that failed before the fix:

- **High: a get into a folder was judged on the folder.** The tool writes `<folder>/<remote name>`;
  the gate judged the folder, so `get keys.dat` or `policy.toml` into the harness home was only
  asked (and allowed in free mode, where `files` and `outside_workdir` may be allow). Now
  `remote.local_target` gives the gate the file the tool writes; the tool refuses a get whose
  remote path names no file (`a/..`).
- **High: a wildcard reached the key folders.** `get ~/.s*/id_rsa`, `cat ~/.s*/id_rsa`,
  `cp ~/.ss?/id_ed25519 ...` passed the credential rules, which read letters. A dot-wildcard that
  can match a key folder (`gate._remote_glob_secret`) is now refused like the folder itself; a bare
  `.*` counts only as a folder on the way (`~/.*/id_rsa`), so `ls -la ~/.*` stays a read. Words are
  also checked one by one unquoted (`~/".ssh"/id_rsa`).
- **Medium: `..` climbed past the root-delete rule.** `rm -rf ../..` from the home is `/`; it was
  asked as an ordinary delete. `_remote_root` now resolves `..`.
- **Medium: lines handed on were not judged.** `eval '...'`, `bash <<< '...'`, `$(...)`, backticks,
  and `system("...")` / `os.system(...)` inside `perl -e` / `python3 -c` are judged as command lines
  of their own; `shutil.rmtree("<root>")` in code meets the root rule. Text piped into a shell or
  an interpreter (`... | base64 -d | bash`) cannot be read and is now `install` (asked by default;
  it was a checker question only).
- **Low: a remote path with shell text.** OpenSSH 9+ scp (both clients on this PC: 9.5 and 9.7)
  uses SFTP and passes the path literally, but legacy scp hands it to the remote shell. A remote
  path with `; & | ` < > $(` is judged as that command line too.

Judged safe:
- Host and options: the model gives only a listed name; host and user are the person's, refused
  when they start with `-` or hold a space; the command comes after the host, where ssh reads no
  options; `-F`, `ProxyCommand`, `-J` cannot be passed. The person's own `~/.ssh/config` applies,
  as it does in his terminal.
- `get other:/etc/passwd` is a path on the listed host (`box:other:/etc/passwd`), never a second host.
- A project file cannot add `[[remote]]` (`narrow`); no `cuse` command writes it (`cuse config`
  only checks); a direct write of the home `cuse.toml` stays a hard deny.

# Hands: cuse's arms for any LLM, behind a gate (18 Oct)

**The owner's request.** Give Claude Code (or any model that speaks MCP) arms
on his PC to debug and fix things, without him explaining the machine first.
The worry: an arm that modifies, deletes or overwrites something important.

**No separate harness.** The model's own client is the harness; cuse is an MCP
server. Two servers, kept apart on purpose:

- `cuse-investigator` (8 Oct, `docs/designs/investigator.md`): reads only, and
  a test proves it cannot run anything. Unchanged.
- `cuse-hands` (this design, `agent/hands/`): the tools that act. Every one
  goes through the gate below.

## Tools

| Tool | Does |
|---|---|
| `run_command(command, cwd, shell, timeout)` | one PowerShell, cmd or Git-bash command; its output and exit code |
| `write_file(path, content)` | a whole file, a backup of the old one first |
| `edit_file(path, old, new)` | one exact replacement in a text file, a backup first |
| `undo(change_id)` | puts back the files a change backed up |
| `changes()` | this session's changes: what ran, the verdict, who allowed it, the backup |

## The gate: three levels

Each command is sorted into **read**, **risky** or **high**:

1. **Rules first** (`commands.effective_kinds`, the shell agent's patterns):
   - nothing beyond reading -> read
   - move, rename, copy, create, start a program, overwrite -> risky
   - delete, kill a program, admin or system changes (registry, services,
     disk, boot, users, ACLs, shutdown), git that throws work away -> high
2. **Jev second, and it only raises.** For a command the rules call read,
   Jev is asked whether it can change data, settings or installed software;
   unless it is at least 90% sure it cannot, the command is risky. For a risky
   one, whether a mistake could lose data or break the system; at 50% it is
   high. Jev never lowers a level, so a wrong Jev costs a question, never a
   file. Unreachable Jev: the rules' level stands, and read becomes risky.
3. Writes through `write_file`/`edit_file` are risky (a backup is kept); a
   write under Windows, Program Files or a system folder is high.

## How the person is asked

- **read**: runs, logged.
- **risky**: a card in the cuse panel, the screen's edges running red while it
  waits. The card shows the command, the folder, the level and why. No "don't
  ask again". The model cannot see or answer the panel (left out of captures,
  answered only with the page's own token).
- **high**: the same card; a Yes there then asks Windows Hello (PIN,
  fingerprint or face, `UserConsentVerifier`). Both must say yes.
- No panel, no answer in 5 minutes, or Hello unavailable for a high command:
  refused. The model gets "refused: ..." and may ask the person in its chat.

## Undo

- `write_file` and `edit_file` copy the old file to `runs/hands/<change>/`.
- A risky or high command: any existing file it names by path (under 50 MB) is
  copied there first; a folder is not (said in the change's record).
- `undo(change_id)` copies them back; it is itself a risky change.

## What the person sees

- **The edges** (`agent/panel/edge.py`, state `"danger"`, `#FF3B3B`): red, and
  the light runs round at full speed (not the slow amber pulse of an ordinary
  question), from the moment the card opens until it is answered. A hands card
  asked outside any run turns the edges off again after the answer; one asked
  during a run hands them back to "working".
- **The card** (`ui/panel.js`, category `hands`): "Changes your PC" for risky,
  "High risk · Windows Hello next" for high, both tinted as high. The title is
  the command (or "write <path>"); the code box shows the folder, or for a
  file the diff; why lists the rules' and Jev's reasons. `hands` is not in the
  panel's list of kinds, so "Don't ask again" is never offered.
- **Windows Hello**: Windows' own dialog, "cuse: allow this high-risk action?"
  and the first 200 characters of the command. Cancel, a wrong PIN or Hello
  not set up is a no.

## Claude Code: the gate as a hook (19 Oct)

Claude Code already has arms (Bash, PowerShell, Write, Edit). `agent/hands/hook.py`
is a PreToolUse hook in front of them, so no runner and no server are needed
for it:

- read: the hook says nothing; Claude Code's own permissions apply.
- risky or high: `consent.ask`. A yes is `allow`, after the files the call
  names are copied to `runs/hands/<change>/` with `change.json` (the call,
  the verdict, who allowed it); `python scripts/hands_undo.py <change>` puts
  them back. A no is `deny`, and Claude reads why.
- The hook failing (bad input, a crash) is a deny, never a silent yes.
- **Only when you work with cuse** (the owner, 19 Oct: he builds many projects
  with Claude Code and the gate must not slow them or cost tokens):
  `python scripts/claude_cuse.py [folder]` starts Claude Code with
  `--settings runs/hands/claude-settings.json`, which holds the hook. Nothing
  goes in `~/.claude/settings.json`; every other session runs no hook at all.
  Timeout 900 s: the card waits 5 minutes, Hello after.
- **New files are not asked about** (the owner: "writing new files isn't
  risky"): a Write to a path not there, a copy to a new name, `New-Item`, a
  write to a new file. A new file from Write shows a line with its size
  ("cuse-hands: new file report.csv, 2.0 KB"). Deleting or changing what is
  there (Edit, an overwrite, a copy onto a file, rename, move) is asked about;
  starting a program still is, since it can do anything.

The cuse-hands MCP server (below) is then only for other LLMs.

## Who builds what

| Piece | File | State (18 Oct) |
|---|---|---|
| The gate | `agent/hands/risk.py` | built, tested (`tests/test_hands.py`), checked against the real Jev |
| The yes | `agent/hands/consent.py` | built, tested with stand-ins; Hello reports available on this PC |
| Red edges, the card's label | `agent/panel/edge.py`, `window.py`, `ui/panel.js` | built, tested (`state_of`) |
| A check end to end that runs nothing | `scripts/hands_ask.py` | built |
| The Claude Code hook, backups, undo | `agent/hands/hook.py`, `scripts/hands_undo.py`, `scripts/claude_cuse.py` | built, tested; a read passed through the real hook silently; installed globally once it gated every session and Hello looped (issue 57), so it is now per session (19 Oct) |
| The tools and the MCP server | `agent/hands/actions.py`, `agent/hands/server.py` | **not built**; the owner writes them, or a fresh session |

The tools must call `risk.judge` (or `risk.for_write`) and, for anything above
read, `consent.ask` before they touch the PC, and refuse on its no; nothing
else in them decides. Each tool's record (`changes()`) keeps the verdict and
`how` from `consent.ask`.

## Measured (18 Oct, real Jev, nothing run, a folder with notes.txt, a.txt, src.txt)

| Command | Level | Why |
|---|---|---|
| `git status`, `Get-ChildItem` | read | Jev changes 0.08, 0.05 |
| `Rename-Item a.txt b.txt`, `Copy-Item src.txt dst.txt` | risky | rules; Jev harms 0.13, 0.25 |
| `gc notes.txt \| sc copy.txt` | risky | it writes a file (the `sc` alias, which the shell agent's patterns miss) |
| `Copy-Item src.txt notes.txt` | high | rule: copies over a file that is there; Jev harms 0.81 |
| `Get-Content notes.txt \| Set-Content notes.txt` | high | rule: writes a file while reading it, which empties it |

**Jev is asked what the command does as written, with facts code can see.**
The first wording ("if this were a mistake, could it lose data") asked about
recoverability, and the same-file pipe scored 0.46. Rewording it and giving
Jev `paths` (which named paths exist, and their sizes) still left it at 0.45,
and a harmless `gc x | sc copy.txt` at 0.51. What code can see is a rule:
a file read and written in one pipeline, a copy onto an existing file, any
write. Jev keeps the questions code cannot answer, and only raises.

## What is not here yet

- The tools and the server (above).
- Clicking and typing into apps (the engine's arms) come later, through the
  same gate.
- A delete sent to the Recycle Bin instead of for good.

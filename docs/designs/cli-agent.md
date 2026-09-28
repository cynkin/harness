# Design: the command-line agent — files, search, scripts, processes

**Status: built 28 Sept 2026** (`agent/shell.py`, `agent/sandbox.py`,
`commands.gate`). Replaces `tools-beyond-gui.md`, written for the retired
loop engine.

**Teaches:** ReAct (think, act, read the result, act again); tool routing (a
planner step that needs no window goes to a tool that has none); gates that
read the action, never the model's reasons; a sandbox and what it can and
cannot promise; a small local model first and a hosted one when it is stuck;
checking a model's claims against what the tools printed.

## What the owner asked (28 Sept)

A command-line agent for file-system work, intelligent search, organising
files and pulling content out of them: read, create, move, rename and delete,
with permission controls. It must use grep, sed, awk and Windows' own
commands; write and run bash or PowerShell scripts; start a process or make a
file or folder from the command line instead of the GUI when that is faster;
and work in terminal-only workflows. Tested in a sandbox. A local model when
no screen needs reading (qwen3:14b or deepseek-r1:8b, with MAI-UI and
qwen3:4b unloaded), DeepSeek flash when the local ones are too weak.

His examples, all in `scripts/bench_shell.py`:

- Find the largest PDF in my Downloads folder and move it into a folder called Reports.
- Find duplicate files in the Downloads folder and list them without deleting anything.
- Find all images downloaded this week and create a folder called Weekly Images, then move them there.
- Write a script to check if valorant is running on wdesktop every minute.

## The loop (`shell.run`)

One command a turn. The model sees the goal, the PC (two shells and what each
has, the person's folders in both path forms, today's date and the Monday the
week began, the PCs in `~/.ssh/config`), and every turn so far with its exit
code and output. It answers with one JSON step:

| do | what happens |
|---|---|
| `run` | one command in `powershell` (5.1) or `bash` (Git's: grep, sed, awk, find, sha256sum, pdftotext) |
| `script` | a .ps1 or .sh saved (PowerShell's with a BOM, bash's with LF); run with a later `run` |
| `ask` | a question to the person, when the goal can mean two things |
| `done` | the answer: what was found or done |

Every command is a fresh process in the home folder, killed with the processes
it started after 60 s (by PID: never a program by name). Output is cut to
2,000 characters, the start and the end kept. PowerShell's error records
come back as text, not CLIXML.

Checks in code on each step (`shell.problems`), each said back to the model:
a missing command or file; the same command a third time; "done" right after
a change that nobody has looked at (list the result once); an answer with a
number of three digits or more that no command printed. The two checks on
"done" are put once each: a model that says done again is taken at its word
(qwen3:14b said done four times over rather than list).

## The gate (`commands.gate`)

The command's words, sorted into kinds (`commands.KINDS`): admin, kill,
delete, overwrite, move, rename, copy, create, start. Reading is no kind.

| kind | runs unasked when | else |
|---|---|---|
| move, rename, copy, create, start | the person's words ask for that kind ("move them", "a folder called", "write a script") | asked |
| delete, overwrite, kill, admin, a scheduled task | never | asked; unattended, no |
| delete, in a goal that says "without deleting" | never | refused, not asked |

- A `>` to a file not there yet creates; to one that is, overwrites; `> $null` is nothing.
- A script's content is gated when it is run: `bash wipe.sh` with `rm -rf` in it is a delete.
- A move or copy of several items (a pipeline into Move-Item) into a path
  that is not a folder is refused (`shell.into_nothing`): Move-Item renames the
  first item to it. Live, 28 Sept: qwen3:14b moved the person's Project Alpha
  folder whole to Documents, and alpha2.txt became a file named Project Alpha.
  Nothing was lost; both were put back by hand.
- A script the run itself wrote may be rewritten: its own draft, not an overwrite.
- In a plan, the gate hears the person's words, not the step's (`said`): a
  planner that wrote "move" into a step would otherwise say the yes itself.
- "in the Downloads folder" asks for no new folder; "into a folder called Reports" does.
- A rename is a move within a folder: `mv a b` is let by "rename".
- The model is told when it is refused and must not get round it: qwen3:14b
  once tried `mv setup.exe temp_setup.exe` after `rm` was refused.

## The sandbox (`agent/sandbox.py`)

`sandbox.make(name)` builds runs/sandbox/<name>/ with Desktop, Documents,
Downloads, Pictures and files like a person's: four PDFs (the largest neither
newest nor first by name), the same bytes under two names twice, images from
this week and from before it (creation and change times both set, never ahead
of now), a todo list, a setup.exe. Commands run with USERPROFILE, HOME and TEMP
there. ssh still reaches wdesktop: the sandbox's `~/.ssh/config` names the
person's keys and known hosts where they are (none is copied).

The fence (`sandbox.outside`) refuses a command with a path outside the
sandbox (C:\\..., /c/..., `..` out of it, `\\\\server`), or one that asks Windows
for the real folders (GetFolderPath, `$env:OneDrive`). What runs on another
PC over ssh is not read. It is a fence of words, not an OS jail: Windows
Sandbox needs Windows Pro and this PC has Home, and a path built at run time
gets past it. So the bench also lists the person's real folders before and
after, two levels deep, and fails if anything changed.

## Models

qwen3:14b (`CUSE_SHELL_MODEL`) on the host, 8k context. The host's 16 GB
holds it or MAI-UI Q8 (11.1 GB), not both, so `make_room` unloads whatever is
loaded first; the next screen step loads MAI-UI again (a cold load, seconds).
DeepSeek flash takes the rest of the run after the first command that fails
(the owner, 28 Sept), two replies it could not use, or half the turns gone.

qwen3:14b against deepseek-r1:8b on the bench: see the table in
`docs/status/features.md`.

## In a plan

The planner has a `shell` tool: "files, folders, scripts and processes, done
with commands, no window". A plan of shell steps alone becomes one step with
the request's own words (`planner.one_shell`): qwen3:4b split the valorant
goal into "check if 'valo' is running", then "start 'valo'". A step that opens
File Explorer, a terminal or Notepad for a file job fails the plan's checks
unless the request names that app.

## Browser and files together

The owner, 28 Sept: files were built so that browser-and-file workflows work.
A plan's browser steps (`app`, `read`) find a value; a later `shell` step gets
it filled in as {name} and does the file work. Checks in code: a shell step
doing web work (Google, a website) fails, since the shell has no browser; a
shell lookup a later step needs must keep its result; shell steps side by side
are merged into one job; a search engine the request names is the one used.
A download lands in the person's real Downloads, not a sandbox's: a mixed plan
is tried on the real folders, with the gate asking before every delete.

## Running it

    python scripts/demo.py --shell --sandbox "Find duplicate files in Downloads and list them"
    python scripts/demo.py --shell "Find the largest PDF in my Downloads"       # the person's own folders
    python scripts/bench_shell.py [--model deepseek-r1:8b | --deepseek] [--case NAME] [--reps N]

## Not in scope

- An OS-level jail (Windows Sandbox, a container): the fence and the before-and-after listing instead.
- Deleting to the Recycle Bin instead of for good: every delete is asked.
- Scheduling a script (schtasks, Register-ScheduledTask): asked, like anything as administrator.
- Replanning a failed shell step: the step's own loop already retries, and the run stops and says why.

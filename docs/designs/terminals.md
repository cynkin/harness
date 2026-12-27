# Terminals that stay open (7 Dec 2026)

compare-four: DSH has persistent PTY terminals (`terminal_*`). cuse's `shell_run` starts a new
shell for every command, so a `cd`, a variable, an activated virtual environment or a function
is gone at the next call, and a program that asks for input (a Python prompt, a setup wizard)
cannot be answered. A terminal here is one long-lived shell the agent writes to.

## Tools (toolset `terminal`, off until turned on)

Off so that existing runs keep the same tools (and the same tokens). **Question for the owner:**
turn the toolset on by default?

- **`terminal_open {shell?}`**: starts PowerShell (or Git bash; bash off Windows) in the working
  folder and returns an id (`t1`, ...). At most `terminal.most` (4) at once in a run.
- **`terminal_send {id, text, wait?}`**: when the terminal is at its prompt, `text` is one
  command (several lines are one script). It runs in the shell's own scope, so state stays; the
  call waits until it finishes or for `wait` seconds (default `terminal.wait_seconds`, 10; at
  most `terminal.max_wait`, 120) and returns the new output, the exit status and the folder the
  shell is now in. When a command is still running at the end of the wait (a server, or a
  program waiting for input), the terminal is busy, and the next `terminal_send` is typed into
  that program as one line.
- **`terminal_read {id, wait?}`**: the output since the last read; waits up to `wait` seconds
  for the command to finish.
- **`terminal_close {id}`**: stops the shell and everything it started, by process id. Every
  terminal of a run is closed when the run ends (with `shell.close`).

How a command's end is seen: each command is sent as one line that runs it (PowerShell: a
dot-sourced script block from base64; bash: `eval` of base64) and then prints a marker with a
per-terminal random word, the status and the folder. The program a command starts reads the
same input, so a later send reaches it. This is a pipe, not a pseudo-terminal: programs that
insist on a real terminal (full-screen ones, some password prompts) do not work, and the tool
says to use the app or the owner for those.

## The gate

- At the prompt, `text` is judged exactly as `shell_run`'s command is, in the folder the shell
  is in now (not the working folder it started in).
- Input to a running program is also judged as a command text: the gate's rules still see
  `rm -rf ~` or a credential path in it, but not what the program does with it (the same limit
  as `python -c`). So input to a running program asks the person (kind `program_input`): the
  Settings switch `terminal.ask_program_input`, on by default (owner, 8 Dec); off, such a send is judged as command text only.
- With the shell sandbox on (`[sandbox] shell = "on"`), a terminal runs outside it, so every
  send asks (`outside_sandbox`, as for a command the sandbox cannot hold); nothing is relaxed
  as "contained". The gate reads a facts flag `unsandboxed` for this.

## Done when

- `tests/harness/test_terminal.py`: state stays between sends (a variable and `cd`), the exit
  status and folder come back, a command still running makes the terminal busy and the next
  send reaches the program, close stops the process tree, the limit on open terminals, and the
  facts (the folder now, `program_input` only with the switch on, `unsandboxed` with the
  sandbox on). Gate tests for both new paths.
- Live: one run that opens a terminal, sets a variable and changes folder, and reads both back.

## Review (8 Dec, second reader) and what changed

- Must-fix, fixed: the gate crashed (and so refused) any shell call once the run had started a
  process, because `started_pids` holds dicts; this hit `shell_run` after `background=true` too.
- Must-fix, fixed: a command can print a fake marker, and the folder was taken from the shell's
  own words. Now every command first enters the folder the gate judged it in (`Set-Location` or
  `cd`, and it does not run when that fails), so the gate and the shell never disagree on where
  it runs. `terminal_send` also sends only when the terminal is in exactly the state the gate
  saw (busy or not, the folder); otherwise nothing is sent and it says to send again.
- Must-fix, fixed: text sent while a command runs can be input to that program or a line the
  shell runs later, in a folder the program left it in. It is judged in an unknown folder
  (`<drive>\cuse-unknown-folder`), so relative paths count as outside the working folder.
- Text typed into an interpreter is judged as shell text, which cannot see what Python does
  with it; that is why `terminal.ask_program_input` is on by default and makes it ask. With the sandbox on, every send asks `outside_sandbox`, which cannot be remembered, even
  a "y" into a prompt.
- `terminal_close` marks the process stopped in the run's list of processes.

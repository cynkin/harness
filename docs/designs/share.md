# /share: a session as a link (8 Dec 2026)

compare-four row 40 (pi has `/share`). The page goes to a secret gist on
the owner's own GitHub account. The owner approves each share, and keys and personal paths
are taken out first.

## What it does

- `cuse share [id]` in a terminal, and `/share [n|id]` in cuse's terminal view, build the page
  `cuse export` builds (session-tree.md), then clean it:
  - **Keys:**
    - every value of an environment variable whose name says KEY, TOKEN, SECRET or PASSWORD
      (8 characters or more);
    - every provider key cuse can find;
    - text shaped like a key (`sk-...`, `ghp_` / `github_pat_`, `AKIA...`, `xox?-`,
      `AIza...`, `Bearer <token>`, and a `-----BEGIN ... PRIVATE KEY-----` block).
    - Each becomes `[key removed]`.
  - **Personal paths:**
    - the home folder, in its `\`, `\\` and `/` spellings, becomes `~`;
    - any other `C:\Users\<name>`, `/home/<name>` or `/Users/<name>` becomes `~`;
    - the user name, where it stands on its own, becomes `<user>`.
- Then it shows what will go and asks: the file, its size, and how many keys and paths were
  taken out. The question is "Upload this page as a secret gist on your GitHub account
  (anyone with the link can open it)? [y/N]". Only a typed `y` uploads. With no terminal to
  ask in, nothing is uploaded.
  - In the terminal view, `/share` shows the same summary and uploads only after
    `/share yes`, typed next.
- **Full auto** (owner, 8 Dec): when the mode is full auto (`goal`), the y is given
  automatically: `cuse share` uploads without the question, and `/share` uploads at once with
  no `/share yes`. Every other mode asks as above. Full auto is read only from what the owner
  set (the home `cuse.toml`, a harness file no run may write; `/mode` in the terminal view), and
  a cuse that a run started (run-job.md) never counts as full auto. `cuse share` still needs a
  real terminal in every mode, so a run's shell can never upload.
- The upload is `gh gist create <file> --desc "cuse session <id>"`. That makes a secret gist
  (no `--public`) and prints its address. `gh` must be installed and signed in; otherwise the
  command says so and uploads nothing.
- `--file` writes the cleaned page and stops, so the owner can read it first.
- The agent has no tool for this: only the owner, typing the command, shares.

## Done when

- `tests/harness/test_share.py`:
  - keys of each shape and the environment's key values are removed, and so are home paths in
    every spelling and other users' folders;
  - nothing uploads without the `y`, in every mode but full auto;
  - full auto uploads with no question, still only from a real terminal, and never in a cuse a
    run started;
  - the `gh` command line has no `--public`;
  - a missing `gh` says so.
- Live: a real session cleaned with `--file` and read; the upload itself only when the owner
  approves it.

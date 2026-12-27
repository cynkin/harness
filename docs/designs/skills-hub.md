# A skills hub: search and import skills (7 Dec 2026)

From `internal notes` (Hermes skills hub, DSH `plugin_market`) and the owner's list (7 Dec).

## What there is

Skills are `skills/<name>/SKILL.md` in the home folder (and a project's and plugins'). A run gets
the index (names and descriptions) in its first message and reads a body on demand
(`skill_view`). Prompt templates and user slash commands are built (`cuse/commands.py`). The
guard (`skills.scan`, `skills._blocked`) holds any skill not written by cuse whose text does
something risky, until `cuse skills approve <name>` (a yes typed by the person).

## What this adds

- **Hubs**: `[skills] hubs` in `cuse.toml`, a list of git repositories (https) or local folders
  holding skills (`<any>/SKILL.md` with name and description front matter). **Empty by
  default**: which hubs to trust is the owner's call (asked 7 Dec).
- `cuse skills hub refresh`: a shallow `git clone --depth 1` (or `git pull` when it is there)
  of each git hub into `<home>/skills/_hubs/<slug>/`, on the person's command only. Local
  folders are read where they are.
- `cuse skills search <words>`: the hub skills whose name or description holds every word, one
  line each: `hub/name: description`, marking those already imported.
- `cuse skills import <hub/name | folder | path to SKILL.md> [--as NAME]`: copies the skill's
  `SKILL.md` and its other plain text files (`.md .txt .json .yaml .yml .toml .csv`, at most
  200 KB in all; anything else is listed and left behind) into `skills/<name>/`, and writes
  `skills/<name>/.source` (where it came from, when, the commit if a git hub). Never over an
  existing skill (add, never replace): it says so and stops. The existing guard then applies
  unchanged: an imported skill is not cuse's own, so a risky one is held until approved.
- These commands change the home folder's skills: like `cuse skills approve`, they are the
  person's (a run's shell is refused `cuse skills` by the gate; whether to keep that is asked).

## Done when

- Tests (`tests/harness/test_skills_hub.py`), no network: a local folder hub and a local git
  repository made in the test serve as hubs; refresh clones it; search finds by description;
  import copies text files only, writes `.source`, refuses to overwrite, and a skill with a
  risky line is held by the guard after import; an http (not https) or `file://` remote hub is
  refused.
- Live: `cuse skills hub refresh` with a public skills repository named on the command line in
  an isolated home, one search, one import, and a run that lists the imported skill.

## As built (7 Dec 2026)

- `cuse/skills.py` (hub functions), `cuse skills hub refresh | search | import` in `cuse/cli.py`,
  `[skills] hubs` in `config.py` and `schema.py`. A local folder hub that is a git repository is
  read in place, not cloned. `import` prints the guard's findings when it holds the skill.
- Live, isolated home, hub `https://github.com/anthropics/skills` named in its cuse.toml:
  refresh cloned it, `search pdf` found three, `import .../pdf` copied 4 text files and left 8
  scripts behind, a second import was refused, and the run's skill index lists `pdf`.

## 8 Dec 2026: no hub is trusted by default

The owner accepted the recommendation: no hub is trusted by default. `cuse skills hub add <https URL or
folder>` adds one after a yes the person types at a real terminal (a piped or run-typed `y` is refused,
issue 63). `hub list` and `hub remove` are there too. A run asks for one through the settings tool
`skills_hub_add` (gate kind `settings_change`: asked in every mode but full auto). Every import still
goes through the skill guard. Tests: `tests/harness/test_settings_tools.py`.

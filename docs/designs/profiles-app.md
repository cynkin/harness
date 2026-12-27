# Profiles, hooks and MCP in the app (8 Dec 2026)

The owner's request: "More options" on the New task screen did not look good; group the
settings by profile, any number of profiles; move the wordmark up; edit hooks and MCP servers in
Settings instead of in a file. Builds on run profiles (`platform.md`, section 7, W18).

## What a profile holds

The owner's rule: what can change from one prompt to the next is not in a profile; what stays
the same across tasks is.

- **In a profile:** the browser (`browser = "headless" | "own" | "everyday"`), the tool sets
  (`toolsets`), which MCP servers run (`[mcp] servers`) and which hooks run (`[hooks] enabled`,
  hook names). A key left out means "as Settings says".
- **Per task, never in a profile from the app:** mode, model, effort, plan first, and the three
  one-off ticks (sign-ins, administrator commands, bot checks; still off for every new task,
  `bridge.md` 4). A profile file written by hand may still set mode, effort, models, limits;
  the task's own choices override them, as before.
- **Default:** `default` is always listed. With no `profiles/default.toml` it is "the settings
  as they are"; editing it in the app writes the file.
- Profiles are `<home>/profiles/<name>.toml` (editable). A working folder's or a plugin's are
  listed and usable, read-only, and may only narrow (as before).

## Applying

- `browser`: home profiles set `cfg.browser["use"]`; a project profile may only pick
  `headless` (narrower).
- `[hooks] enabled = [names]`: home profiles only (a project file turning off the person's
  guard hook would widen). Hooks are matched by a new optional `name` key on `[[hooks]]`; an
  unnamed hook is off under a profile that lists hooks. Left out: every hook runs.
- `[mcp] servers`: as before (only ever fewer).

## New task screen

- The composer row keeps mode, model, send. Under it: workspace, folder, attach, **profile chip**
  ("Profile: default"), **Task options**, Schedule. The last profile used is remembered on this
  device. "Edit profiles" in the chip's list opens Settings › Profiles.
- **Task options** folds: effort, plan first, the three one-off ticks. Browser and tool sets
  are gone from here; the sign-ins tick reads the chosen profile's browser.
- The wordmark sits 84 px (three 28 px grid cells) higher.

## Settings

- **Profiles** (new page): the list (each with its level), and an editor for a home profile:
  name, description, browser, tool sets, MCP servers ticked, hooks ticked. New, duplicate,
  rename, delete (not `default`'s name). A read-only note for a project or plugin profile.
- **Hooks and MCP** (was Connections): each hook as a row (name, event, kind, match, command or
  path, timeout) with edit and delete, and Add hook; each MCP server with its live state, edit
  and delete, and Add server (name, command and arguments, or URL; effect; tools allowlist;
  timeout; environment). Saved to `cuse.toml`, checked first with `hooks.load` and `mcp.check`:
  nothing is written when an entry is wrong. Comments inside the rewritten entries are not kept.
- The new write routes are laptop-only and need the person's own press (answer_guard: every
  route the phone table does not name). A new or changed MCP tool still waits for approval on
  first use (pinning, `mcp.md`).

## Routes

`GET /api/profiles` (adds `browser`, `editable`), `GET|PUT|DELETE /api/profiles/{name}`
(PUT body: `description, browser, toolsets, mcp, hooks, rename`), `PUT /api/hooks` (the whole
list), `PUT|DELETE /api/mcp/{name}` (PUT body: the entry, `rename`).

## Done when

- A profile made in Settings › Profiles with a browser, tool sets, one MCP server and one hook,
  chosen on the New task screen, starts a run with exactly those (session `profile` event, the
  run's browser and tool sets), and the mode, model and effort chosen on the composer.
- A hook and an MCP server added, edited and deleted in Settings land in `cuse.toml`; a bad
  entry is refused with the reason and the file is unchanged.
- Tests for the profile file round trip, apply (browser, hooks, narrowing), and the hook and MCP
  writes; screenshots of the New task screen and both Settings pages, dark and light.

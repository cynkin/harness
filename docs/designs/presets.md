# Presets

Presets are run profiles (`docs/designs/platform.md`, section 7) shipped in `profiles/`.

- New: `creator` (may write skills, slash commands, agent definitions and plugins into the home
  folders as it needs them; writes outside the working folder are `outside_workdir` and so pass
  the gate), `research`, `coder`, `quick`.
- New profile key `brief`: one paragraph added to the run's first message ("This run's preset:
  ..."), `{home}` replaced with the cuse home. Only a home profile's brief is used; a project or
  plugin profile's brief is ignored.
- `POST /api/presets` (`profiles.create`) saves a settings body as `<home>/profiles/<name>.toml`:
  name, description, brief, mode, toolsets, effort, limits (incl. `limit_by` and `cost`), memory.
  It is checked by applying it to a fresh Config first; nothing is written when it is wrong. An
  existing name needs `overwrite: true`.

## Done when

`tests/test_presets.py`: each shipped preset applies; a preset made from settings applies back;
bad bodies write nothing.

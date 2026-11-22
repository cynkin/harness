# Making plugins, and the shipped ones

- `plugins.create(root, name, description)` (CLI `cuse plugin new <name> [description]`, API
  `POST /api/plugins {name, description}`) writes a source folder at
  `<home>/plugin-sources/<name>` (plugin.toml 0.1.0, one skill, one command to fill in) and
  installs it with `add`, which writes the lock entry. An installed plugin whose files change
  turns itself off, so edits go in the source: raise the version, then `cuse plugin update <folder>`.
- Shipped plugins live in `plugins/defaults/<name>/` (prompt-only: skills and commands).
  `cuse plugin defaults` (API `POST /api/plugins {defaults: true}`) installs those not installed.
  - `page-tools`: skill `page-to-markdown`; commands `/page-md <url> [file]`, `/links <url>`.
  - `form-helpers`: skill `form-fill`; commands `/fill-form <url> <details>` (never submits),
    `/form-fields <url>`.

## Done when

`tests/test_plugin_create.py`: a new plugin is scaffolded, locked, intact and its command and
skill load; the defaults install once and their skills and commands load.

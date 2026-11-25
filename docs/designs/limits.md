# Every limit editable in Settings › Limits

The owner's decision of 25 Nov 2026: every cap in cuse is editable in Settings, for complete
customisability. No cap is hidden in code.

## The catalogue (`cuse/limits.py`)

- **One catalogue holds every limit.** Each entry gives:
  - `key` (the `[limits]` name);
  - default;
  - group;
  - unit: count, chars, tokens, bytes, seconds, ms, px, ratio or switch;
  - a one-line description in plain words;
  - `off`: whether 0 means "no limit";
  - optional `floor`, `ceiling` and `platform` notes.
- **Reading a limit:** code reads `limits.get(config, key)`. The module constant stays as the
  default in the catalogue, so a missing setting behaves exactly as today.
- **Defaults:** they stay as today, except output caps that only guard space. Those default to
  0 (off), starting with the artifact size.
- **Groups:**
  - Run;
  - Model calls;
  - Context and memory;
  - Files and search;
  - Web and browser;
  - Apps and sight;
  - Shell and code;
  - Sub-agents and plans;
  - Review;
  - Schedule;
  - Phone, Telegram and the pane;
  - App server;
  - Safety counters.
- **Not in the catalogue:** truncation of error text and display labels, protocol and crypto sizes,
  Windows API constants, window layout, and the retired engine's own `policy.toml [limits]`. That
  table stays in its Settings section.

## Floors that stay (shown in the UI, never hidden)

- **Platform limits:**
  - Telegram's message length of 4,096 is a ceiling. Longer messages are split, not cut.
  - The 200-character limit on a button-press answer is a ceiling.
- **Security counters:** wrong phone-password tries, unseal failures, pairing tries, the
  fingerprint check and the minimum password length.
  - They can be raised or lowered, but 0 never means "unlimited guesses". Their floor is 1, or 8
    for the password length.
  - The key-stretching iterations can be raised, never lowered below 600,000.
- **Body and size caps that protect the PC from outside requests:** the remote and app body caps,
  remote connections, and the replay memory. They are editable, and 0 means the built-in
  maximum, not unlimited.
- **The gate's own input caps:**
  - the text the checker reads, the script read for judging, and the confidence thresholds;
  - they are editable only as stricter.

  Loosening the gate stays in `policy.toml`, not in limits.

## The page

- **Settings › Limits:** one page, grouped and collapsible, with a search box. Each row shows:
  - the description, the value and its unit, and "0 = no limit" where that applies;
  - the default and a Reset button;
  - a floor note where there is one.
- **Saving:**
  - It goes through `store.save_settings` `{limits: {...}}`, validated against the catalogue.
  - A changed value shows as changed; "Reset all" restores the defaults.
  - Values take effect at the next run, or at once for app-server settings where the
    description says so.
- **The API:** `GET /api/limits` returns the catalogue with the current values;
  `PUT /api/limits` saves.

## Done when

- Every catalogue key is read through `limits.get`, and no module keeps its own number for it.
- A test walks the catalogue:
  - every key has a reader;
  - changing a key changes the behaviour, which is sampled for one key per group;
  - floors and ceilings are enforced.
- The page lists every key, saves, and resets.
- The suite passes, status is updated, and the work is pushed.

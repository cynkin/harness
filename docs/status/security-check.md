# Security check (W10, next-features.md 8) — 16 Nov 2026

`cuse doctor --security` (also `/doctor security`): `cuse/doctor.py`, `security(config)`.
Read-only, no model calls, no network. Exit code 1 when any finding is high.

## Built

Eight checks, one function each: `allow_rules`, `goal_mode`, `plain_keys`, `debug_port`,
`unseeded_profiles`, `writable_commands`, `schedule_yes`, `home_writable`.

Tests (`tests/harness/test_doctor_security.py`, 4 pass): five planted faults (1, 2, 3, 5, 6)
each found and nothing else; a clean temp home finds none; the home listing is the same before
and after; a seeded profile and a loopback port are fine while `0.0.0.0` is high; `--yes` in
`schedules.toml` is found. Full suite: 939 passed, 5 skipped.

## Real run against this checkout (not fixed)

```
  high  the home folder E:\PROJECTS\cuse can be written by other users of this PC
        fix: remove write access for other users on E:\PROJECTS\cuse (icacls / chmod go-w)
exit=1
```

`icacls E:\PROJECTS\cuse` shows Modify for `NT AUTHORITY\Authenticated Users` (inherited from
the drive root), the local group `CodexSandboxUsers`, and three unresolved SIDs. The same group
and SIDs also have Modify on `%TEMP%`.

## Notes

- A `cuse-` folder counts as a browser profile only when it is empty or holds `Default` or
  `Local State`; the first real run flagged `dist\cuse-server` and `build\pyinstaller\cuse-server`
  (build output), which the rule now skips.
- Untested: the process check against a live browser (tested on given command lines only);
  mode-bit branch off Windows; the Settings, About button (not in this order).

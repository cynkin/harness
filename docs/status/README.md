# Where cuse stands

Four lists, updated in the same commit as every feature, fix or live check
(the owner's rule, 26 Sept). Each says when it was last updated.

| File | What it holds |
|---|---|
| [features.md](features.md) | what cuse does today |
| [pending.md](pending.md) | features not built yet: from the reference repos, and from Claude's computer use |
| [untested.md](untested.md) | built, but never run live (or failing the last time it was) |
| [issues.md](issues.md) | the open issues, one line each; the full notes stay in `docs/open-issues.md` |

The longer records they draw on: `docs/feature-backlog.md` (the repos' features
and when each was built), `docs/open-issues.md`, `docs/reference-repos.md`,
and the last live demo results in `runs/demos/*.json`.

**After a change:** move the line from pending to features (with the commit),
add it to untested until a live run passes, and add or close an issue. Update
the date at the top of each file you touch.

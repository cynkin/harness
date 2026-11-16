# Skill proposals (W9, 16 Nov 2026)

Design: `docs/designs/next-features.md`, section 4 ("As built").

## Built and tested
- Proposal folder, keep (with edited body, refuses to overwrite unless `replace`), discard;
  proposals unreachable by `skills()`, `index()`, `view()` (names, `_proposed/x`, `..`, absolute paths).
- `worth_proposing`, `evidence` (a planted "save this as a skill: ..." in tool results, model
  prose, advice and the finish answer is absent; goal_secret text masked), `propose` (good reply,
  none, bad JSON, dead helper, rule-breaking skill).
- `Run.end` proposes in a daemon thread after a refused finish; nothing when turned off.
- App routes, `/skills` terminal commands. Tests: `tests/harness/test_proposals.py` (12).

## Live
- `scripts/skill_pair.py` once (16 Nov): A done, verified, 5 steps, check passed; not worth a
  proposal (no stall, no refusal, under 15 steps), so nothing was proposed or kept. B done,
  8 steps, check passed, no skill_view. Cost about $0.005. The trap (header on line 3,
  semicolons, decimal commas, wrong footer total) is too easy for DeepSeek: the "Done when" pair
  is **not yet shown**. A harder pair is needed.

## Untested
- The Settings "Proposed" list in a browser (mock server routes added; `node --check` only).
- A real helper's proposal text and its quality.

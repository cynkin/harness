# Next batch: what the comparisons found missing (29 Nov 2026)

From `docs/compare-three.md` Â§11 (Hermes), `compare-claude-code.md` Â§8 and
`compare-computer-use.md` Â§9. Each part is one job with files that do not overlap. Caps are in
`cuse/limits.py` (added with this file, so jobs only read them).

## 1. A learning pass after each run (Hermes `background_review`)

- After a run ends `done` (not stopped, not failed), and when `[limits] learn.on` is on (default on),
  one extra model call forked on the driver's cached conversation asks: "is there a memory or a
  skill worth saving or fixing from this run?" The answer is JSON: up to `learn.max_writes` items,
  each `{kind: memory|skill, name, text, why}` or nothing.
- Writes go through the same path as `remember` / `skill_save` (the gate, the secret scan). A skill
  that exists is updated only if the new text is a strict improvement the model states.
- Children (`depth > 0`), scheduled runs, plan runs and runs under `--yes` do not learn.
- The pass is shown as one line in the run's end ("Learned: 1 memory, 1 skill") and logged.
- Done when: a done run writes a memory through the gate; a stopped run writes nothing; the call
  reuses the cache (forked prefix); off switch works; a secret in the proposed text is refused.

## 2. Skill curator and imported-skill guard (Hermes `curator`, `skills_guard`)

- **Curator:** `cuse skills tidy` and an idle pass at app start (once a day at most): skills not
  used for `curator.unused_days` are moved to `skills/_archive/`, never deleted; two skills whose
  descriptions are near-duplicates are reported for the owner to merge (no automatic merge).
  Use counts come from the session logs (`skill_read` calls).
- **Guard:** a skill that comes from outside (a plugin, a copied folder, a download) is scanned
  before it is offered: commands that delete, exfiltrate (curl/iwr to a URL with file content),
  change security settings, or read credential stores; prompt-injection phrases. A flagged skill
  is offered only after the owner approves it (trust store by hash, as hooks).
- Done when: tidy archives an unused skill and reports a duplicate pair; a planted bad skill is
  held and a clean one passes; approval by hash lets it through; a changed file is held again.

## 3. Model calls: repetition guard, cost-aware empty retry, cache breakpoints

- **Repetition guard:** while a reply streams, if the last `model.repeat_window` characters repeat
  `model.repeat_times` times in a row, the stream is cut and the reply ends with a note; the step
  counts as a failed reply (retried once with a nudge).
- **Cost-aware empty retry:** an empty reply that used at least `model.empty_expensive_tokens`
  completion tokens is retried at most once (not `run.retries` times).
- **Cache breakpoints:** for a provider marked `cache = "anthropic"` (Claude models over an
  Anthropic-style API), the request carries `cache_control` breakpoints on the system prompt, the
  tool list and the last stable message. No effect on DeepSeek or OpenAI-style providers.
- Done when: a looping fake stream is cut; an expensive empty reply is retried once; the breakpoint
  shape is in the request only for that provider kind.

## 4. Prefix stagger for parallel sub-agents (Hermes `delegate_tool_prefix_gate`)

- When several fresh sub-agents with the same model start together (parallel `delegate`, a
  `workflow` stage, `task_start`), the first starts at once and the others wait until its first
  reply has begun (or `agents.stagger_seconds`), so they hit the cache it just wrote.
- Done when: in a fake three-child start, children 2 and 3 begin after child 1's first token;
  a child that fails to start releases the others; the wait never exceeds the cap.

## 5. Automatic checkpoints and rewind in the terminal

- The app already has checkpoints and rewind (`app/runs.py` `rewind`, `undo.restore_after`).
  Add: an automatic checkpoint at the start of every follow-up turn (`run.auto_checkpoint`, on),
  and `/rewind [n]` in the terminal UI calling the same path (list checkpoints with no n).
- Done when: two follow-ups make two checkpoints; `/rewind 1` restores files and cuts the
  conversation as the app does.

## 6. One look at a window (Hermes `som`/`ax`/`vision` in one capture)

- `app_read` gains `mode: "look"`: the controls list plus a screenshot with numbered marks on the
  same element numbers, in one call, for image-capable drivers; text-only drivers get the
  controls plus the marks' OCR text. Clicking by number works for both.
- Done when: one call returns both with matching numbers; a text-only driver gets no image.

### As built

- `app_read(mode="look")` in `cuse/tools/app.py` (`_look`): the usual read (whole controls list, no
  `since`), then `screen._capture` of the window and `agent.marks.annotate` drawing each mark with the
  control's own id (`sid`), the number `app_click` takes. A mark is drawn only for a listed control
  with a box on screen: part-rows, off-screen, covered controls and ones with no bounding rectangle get
  none (the text names them). Boxes come from the UIA element or the OCR/MSAA row's `box`
  (`app_render.mark_box` clips to the picture and drops specks and containers over 90% of it).
- A driver that sees (`ctx.state["driver_sees"]`, not `[screen] send = "never"`, password check ran)
  gets the marked picture through `screen.offer_image` (`data["image_path"]`, so `driver_images`
  attaches it). Any other driver gets no image: the controls plus `MARK TEXT` (OCR text inside each
  mark, left out where it only repeats the label) and the words seen outside every mark. If the
  password check could not run, no image and no OCR text. An elevated window routed through the admin
  helper gets its controls and a line saying there is no picture.
- Tests: `tests/harness/test_app_look.py` (fake window and capture; a live Notepad test runs only with
  `CUSE_DESKTOP_TESTS=1`).

## Not in this batch

- The cua-driver head-to-head (blocked on its build: the owner's call).
- `run_code` in the release build (needs a bundled Python: a separate design).
- The phone app (APK) and Telegram: deferred by the owner.

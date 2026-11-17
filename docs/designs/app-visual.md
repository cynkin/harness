# App visual overhaul: "Whose turn" (17 Nov)

## The brief, as understood

- **Subject:** cuse drives the owner's own Windows PC. Its desktop app is where the owner
  watches, answers and steers.
- **Audience:** one person at their desk, often glancing over from other work.
- **Primary job:** at a glance, answer *who has the PC right now, and does it need me?* Then
  read what the agent did, step by step. The current app answers that in 12 px grey text, the
  same weight as everything else. That is the blandness.

## The one bold thing: the turn band

Every run opens with a full-width band whose colour and words say whose turn it is. It is the
only loud element in the app; everything else stays quiet.

| State | Band colour | Words (large) | Small line |
|---|---|---|---|
| working | circuit teal | cuse is working | Step 3 of 5: Download the installer |
| needs you (approval, question) | sodium amber | Your answer is needed | What it wants to do, in one line |
| paused for you (hand-back key) | slate | Paused for you | Ctrl+Alt+Pause hands it back |
| done (verified) | quiet: no fill, teal rule | Done | The answer's first line |
| done, unverified / doubted | quiet, amber rule / red rule | Done, not confirmed / Doubted | Which lines failed |
| failed, stopped | quiet, red rule | Stopped | Why |

Only working and needs-you get a filled band: those are the moments that matter. A finished run
calms down to a rule, so a list of old runs never shouts.

## Tokens

### Colour

| Name | Light | Dark | Role |
|---|---|---|---|
| slate | `#E7EBEE` | `#10171E` | page background |
| sheet | `#F7F9FA` | `#17212A` | panels, cards, composer |
| ink | `#16212C` | `#E2E8ED` | text |
| ink-2 | `#4B5966` | `#9DABB8` | secondary text (AA on sheet) |
| circuit | `#0E7A72` | `#3FB8AC` | the agent working; links; focus |
| sodium | `#E39B2E` (fill), `#8A5300` (text on sheet) | `#F0B04F` | needs you; approvals |
| signal | `#C23A2E` | `#F07A6E` | stopped, refused, doubted |

The band's fill: circuit with white text; sodium with ink text (`#16212C`, AA on `#E39B2E`).

### Type (system fonts only: the app must work offline)

- **Bahnschrift** (Windows 10+, variable, DIN lineage): the band, run titles, step numbers,
  every number in the telemetry bar (`font-variant-numeric: tabular-nums`). Band words at
  28/32 px, `font-stretch: 87.5%` (semi-condensed), weight 600. Signage, not chrome.
- **Segoe UI Variable Text**: everything else. Body 14/21 px; secondary 13/19.
- **Cascadia Mono**: only for real commands, paths and URLs the agent used. Never for labels.
- Scale: 12, 13, 14, 17, 22, 30. Sentence case everywhere; no all-caps labels.
- Fallback for Bahnschrift: `"Segoe UI Variable Display", "Segoe UI", sans-serif`.

## Layout

```
+--------------------------------------------------------------------------+
| cuse                 Download the Python installer         [Pause] [...] |
+------------+-------------------------------------------------------------+
| New task   | ######################################################### |
|            | ## Your answer is needed                                  ## |
| Today      | ## Download python-3.14.1-amd64.exe (27 MB) to Downloads  ## |
|▌Download.. | ######################################################### |
| Find the.. |                                                             |
| Add every..|   1 ● Planned 3 steps                                       |
|            |   2 ● Fetched python.org              0.4 s                 |
| Yesterday  |   3 ◉ Download the installer  <- the approval card here     |
| ...        |     +-------------------------------------------------+    |
|            |     | Allow this download?                             |    |
|            |     | python-3.14.1-amd64.exe, 27 MB, from python.org  |    |
|            |     | [ Allow once ]  Allow for this run   Don't allow |    |
|            |     +-------------------------------------------------+    |
|            |   4 ○ Check the file                                       |
|            | [ Add a note for the agent ...                 ] [Send]    |
+------------+-------------------------------------------------------------+
| 3.4k tokens  $0.0012  5 min 23 s                 Connected · 3 running  |
+--------------------------------------------------------------------------+
```

- **Timeline as a rail.** Tool calls hang off one vertical line with a node per step. The
  numbers are real (steps happen in order), set in Bahnschrift. The current step's node is
  filled in the band's colour; done steps are small solid dots; future plan steps are rings.
- **The approval card sits on the rail** at the step that asked, edged in sodium (3 px left
  bar), with the action sentence at 17 px. "Allow once" is the only filled button; "Don't
  allow" is a plain button of equal size: never smaller, never hidden. Keyboard guards from
  the 17 Nov UI pass stay exactly as they are.
- **Runs list:** each row carries a 3 px notch on its left edge in its state's colour (teal
  working, amber needs you, red stopped, none when done). A run needing you also shows
  "Needs you" in sodium text: the list says where to look.
- **Telemetry footer:** numbers in Bahnschrift, tabular, ink-2. Quiet.
- Left aligned throughout; the run column stays at most 860 px wide (line length under 80
  characters).

## Principles

1. **Loud only when it is the person's turn.** Colour is spent on "working" and "needs you".
   Everything else is ink on sheet.
2. **Numbers are instruments.** Every count, cost, time and step number is set in Bahnschrift
   with tabular figures, so it reads like a gauge and does not jitter while it ticks.
3. **No decoration that does not mean something.** No gradients, no shadows on cards (only on
   floating layers: menus, sheets, the narrow-window panel), no eyebrow labels, no middle-dot
   meta strings, no arrows on buttons.
4. **Safety first in every state.** An approval, a warning, "doubted" and "unverified" are
   never made smaller, quieter or easier to click by accident than today.

## Motion

One moment: when a run turns to "Your answer is needed", the band fills from the left in
240 ms. Nothing else animates on its own. `prefers-reduced-motion`: no fill, it just appears.

## Review against the generic defaults

- First draft used an ink-blue accent on cool grey: that is the existing app and every SaaS
  dashboard. Replaced by teal for "working" and amber for "needs you": colours with a job.
- First draft set the band in Segoe at bold: indistinguishable from any Windows app. Bahnschrift
  is on every Windows PC, rarely used, and reads as signage.
- Considered card-per-step: that is the SaaS card kit. The rail keeps steps as one sequence.

## Done when

- The band shows each state in the table above, in light and dark, with the colours given.
- The timeline is a rail with numbered nodes; the approval card sits on it.
- The runs list notches show state; a run needing you says so.
- Telemetry numbers are Bahnschrift tabular.
- Contrast AA everywhere (checked), focus visible, reduced motion respected, 375 px works.
- No approval, warning or status is quieter than before; the 17 Nov keyboard guards still pass.
- `pytest tests/harness -q -k "app or ui or render"` passes.

## As built (17 Nov)

Checked in the mock server (`cuse/app/ui/dev/mock_server.py`, which now also seeds a doubted run
and a done run whose answer was not checked) in light and dark at 1280 px, 800 px and 375 px.
Files: `app.css` (new tokens at the top, both dark blocks; a "Whose turn" section at the end),
`views/run.js` (band, rail numbers and nodes, plan rings), `views/sessions.js` (notch class,
"Needs you").

What differs from the plan, and why:

- **Band position.** The band sits above the scroller, not inside it, so it stays in sight
  however far the run is scrolled. Its text lines up with the run column.
- **Dark "working" fill** is `#136F67` with white text, not `#3FB8AC`: white on `#3FB8AC` is 2.4:1,
  and a full-width bright teal in a dark room shouted louder than "needs you". Buttons keep
  `#3FB8AC` with dark text (7.8:1).
- **Light text colours darkened for AA on every surface** (slate, sheet, hover, selected row):
  sodium text `#824E00` (plan `#8A5300`, 4.48:1 on a selected row), signal `#AD3026` (plan
  `#C23A2E`, under 4.5:1 on slate), link and ok `#0A6660`, ink-3 `#52606C`. Worst cases now:
  ink-2 5.1, ink-3 4.6, sodium text 4.9, signal 4.6, link 4.8 (light); every dark pair is 4.7 or
  more. Band text: 5.2 (light working), 6.0 (dark working), 7.0 and 9.5 (needs you).
- **Stopped states keep their own word.** "Failed", "Gave up", "Out of budget" and "Stopped"
  rather than "Stopped" for all: the word is the reason, and a failure should not read as a
  choice. All take the red rule.
- **Paused** has no fill (as the plan says) and a slate rule. Its small line names the
  `[desktop] handover_key` when the config carries one, otherwise "Resume hands it back."
- **Done, not confirmed** covers any done run whose `verified` is not `yes` (the check said no,
  or no check ran): verification.md asks for no bare green tick.
- **Rail.** Tool steps carry real numbers; the approval card carries the next number (the step it
  asks for). Plan steps not started yet hang off the end as rings *without* numbers: one plan step
  may take many tool steps, so a number there would be invented. The live reply is the "current"
  node, filled teal. Notes and the agent's words sit on the rail with no node. The chevron that
  opens a step moved to the row's right end, so the number, node and tool icon line up.
- **Plan line under the composer** is hidden while the run works, since the band now says the
  step; it still shows while the run waits.
- **Runs list.** The status dot in each row is hidden (the notch and the words carry the state;
  each row keeps its spoken status). A waiting row shows "Needs you" in place of its time.
  Doubted takes the red notch. The amber notch is 2.2:1 on sheet, under the 3:1 for graphics, so
  the "Needs you" words (AA) carry that state; the notch is a second cue.
- **Approval card.** All four answers are 34 px high (were 28); at 375 px they stack one per
  line at equal width. Keyboard guards and button locking are unchanged (the only edit in
  `approvalCard` is the rail mark, which sits outside the button row).
- **Motion.** Removed the entry animations of transcript rows and the pulsing running dot, and
  the hover lift on cards ("nothing else animates on its own"). Sheets, menus and panel slides
  that the person opens keep theirs. All of it is off under `prefers-reduced-motion` and the
  app's own Reduce motion.
- **Smaller cleanups for the principles:** no middle dots in the run header, no "Ready when you
  are" eyebrow, no arrow on the start cards, no meaningless dots on the home pills, sentence case
  for every label, "1 step" not "1 steps".
- **Not changed:** the optional colour themes (rose, pink, green, violet, amber, ocean) keep their
  own palettes; they inherit the light band colours. The Harness workspace was only touched by the
  shared tokens and sentence case.

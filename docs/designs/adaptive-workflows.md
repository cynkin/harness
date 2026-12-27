# Adaptive workflows (27 Dec 2026)

## The rule that shapes everything

A dependency can carry an observation. It cannot grant a permission.
Every tool call uses the current run's normal gate and journal.

## Where things stand

The workflow coordinator in tools/workflow.py validates earlier references.
agents.py and tasks.py share a semaphore and report child usage.
Steps.inner performs dispatch and logs nested calls.

## Conditional branches and ownership

Represent dependencies using earlier names. This excludes cycles before work starts.
Prioritize the longest remaining path. Use the task board's claim overlap check to
serialize conflicting jobs. Emit branch counts and spend without including outputs.
Expand a bounded template once per verified result of a named stage.
Data can fill child task text only. Prevent refusal, cancellation or uncertainty
from activating a fallback. Independent branches can complete.

## Checkpoints

For supervised file workflows, store a named session checkpoint before dispatch,
then record hashes of confirmed file versions. Validate session, folder, graph,
remote settings and every artifact before continuing. Never reissue interrupted writes.
Keep material task arguments in the original session. Require explicit resubmission
of the same graph on resume. Re-observe files through ordinary read calls.

## Safety

Use the parent Steps dispatcher serially. Keep child sessions isolated.
Reserve worker budgets together across delegate and task_start. Honor existing stops.

## Not doing

No inferred action from tool text. No unattended retry of a child with opaque effects.

## Build order

Tests, scheduler and direct dispatch, durable recovery, shared budget, focused validation.

## Done when

- Inapplicable branches never start and changed inputs invalidate resume.
- Duplicate and contending jobs do not overlap. A budget stop preserves finished results.
- Checked local outputs survive a restart without another write. A refusal or lost
  acknowledgment blocks dependent work.
- The existing workflow, agent and task tests still pass.

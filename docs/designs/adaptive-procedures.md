# Verified procedures (27 Dec 2026)

Learn only from checked completions whose observable actions and answer match a bounded,
explicit contract. Keep values ephemeral. Let the driver handle unsupported goals.

## The rule that shapes everything

A counter can enable an independently validated procedure. No saved string or model result
can directly define a tool, destination, credential, approval, or instruction.

## Where things stand

The original replay_runs.py replays exact window goals. steps.py provides typed slots.
Run.harness_call sends one synthetic reply through the same checks as a driver call.

## Learning, replay and management

The opt-in file contracts in procedures.py require two different checked sessions. They
can read a short value, count lines, sum two integers, extract a JSON scalar or verify
a single replacement. Each intent has an exact documented syntax. Only read inputs
vary. The write binds the exact request and input. Validate all arguments at dispatch,
compare observed files with their fingerprints and verify each result before continuing.
An invalid procedure stays disabled until removed or explicitly rolled back.

## Safety

On a mismatch stop replay. Return to the driver with the recorded outcomes. Never retry
a write from a procedure. Continue to use the journal, gate, hooks and checked finish.
The procedure index lives in runs/ and only contains typed metadata and counters.

## Not doing

No generalization of external effects, UI inputs or arbitrary prose. Existing exact
replay stays the default when this option is off.

## Build order

Test promotion, steering, refusal, scope and rollback. Then test the real loop and
material-change protection.

## Done when

Different inputs reuse a checked contract without a driver call. A missing read,
changed precondition, failed edit or absent proof prevents promotion or replay.

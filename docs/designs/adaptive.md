# Adaptive execution (27 Dec 2026)

Cuse should use fewer calls on repeated work and preserve progress when conditions change.
The same run must remain inspectable and stoppable.

## The rule that shapes everything

Learning can suggest work. Only normal dispatch can authorize it. A model's answer alone
is insufficient to establish a verified effect.

## Where things stand

Run in loop.py already coordinates hooks, the policy gate, steps, review, milestones and
an operation journal. replay_runs.py matches exact goals. steps.py learns within a run.
tools/workflow.py has bounded earlier-stage dependencies. agents.py shares slots.
Resource leases and postconditions protect actual tool entry. Profiles and route hooks
choose models. Browser, native, file, device and MCP tools carry separate identities.

## Implementation checklist and build order

- [x] Verify the Phase 3.5 dispatch, uncertainty, undo, schedule and concurrency baseline.
- [x] Extend workflow and delegation with conditional work, critical paths, explicit ownership,
  budget stops, branch progress and scoped checkpoint resume.
- [x] Extend checked replay with parameterized, versioned templates learned from repeated
  successes. Keep values out of templates. Revalidate before and after every step.
- [x] Route within configured providers and privacy boundaries, accounting for context,
  capability, observed reliability, cost and latency. Preserve hook precedence.
- [x] Rank equivalent available tools using scoped history. Track observation changes, handle
  bounded recovery, and classify task outcomes from evidence. Keep the loop integrations small.
- [x] Expose progress and learning controls. Extend local benchmarks, measure every repetition,
  and run compatibility, live fixture, packaging and system checks.

## As built

Run owns dispatch and records observations after calls. strategy.py scores offered methods,
observation.py tracks changes and recommends recovery, and outcomes.py checks current receipts.
The gate remains the authority. See [workflows](adaptive-workflows.md),
[routing](adaptive-routing.md), [procedures](adaptive-procedures.md) and the
[implementation matrix and evidence](../phase-4.md) for supported cases and limits.

## Safety

Only home configuration may enable automatic learning and routing. Store bounded local
statistics without prompts, executable strings from observations or authorization decisions.
Never infer permission from success. Refusal, missing acknowledgment and cancellation stop
fallback. Resume requires the same scope and evidence. Cross-device actions retain their
existing gates and transports.

## Not doing

No new provider, unattended external transaction, policy change or fabricated human baseline.

## Done when

- Denied, uncertain, stale or changed inputs cannot trigger an alternative side effect.
- A compatible repeated task uses fewer driver calls. A failed checkpoint preserves other branches.
- A single success cannot confer trust. Data can be inspected, expired and removed.
- Controlled providers, dynamic interfaces, duplicate requests and interruptions have regressions.
- The report distinguishes measured results, partial support and remaining risks.

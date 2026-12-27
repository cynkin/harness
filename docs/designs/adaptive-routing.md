# Adaptive model selection (27 Dec 2026)

The driver can use a smaller configured model for a routine step and a stronger
one for recovery. Selection costs no model call.

## The rule that shapes everything

A choice can narrow the set of destinations only. Keep the existing driver when
a match cannot be proved. Route hooks retain priority.

## Where things stand

Run.ask already counts every reply, caps output, handles cancellation, retries
transient provider errors and compacts on overflow. llm.Model exposes effective
profiles. llm.Chain supplies ordered failover. Review and finish are separate.

## Selection and feedback

With home [adaptive] routing enabled, compare eligible roles on the driver's
provider. Gate candidates on input type, tool count, window and remaining budget.
Use task shape, milestone count, stalls and existing failure flags to choose a
role. Discount slow or unreliable alternatives from recent local measurements.
Use the existing retry budget on an unavailable role.

## Safety

Keep injected drivers and delegated roles pinned. Do not read credentials, create
provider entries or change the gate, prompt history, screenshot policy or reviewer.
Use numeric feedback and route metadata only. A model reply proves no task result.

## Not doing

No probe requests or new endpoints. No separate prompt cache or background service.

## Build order

Exercise controlled llm chains in test_adaptive_routing.py. Wire routing.py at
the existing driver selection and retry points.

## Done when

- Routine work, complex planning, recovery and images select eligible roles.
- An incompatible provider, small context window, restrictive profile or expensive
  model is skipped. Hooks and injected drivers retain control.
- A transient failure can use an existing retry. Refusals do not trigger failover.
- Selected calls have ordinary usage, event history and cancellation.
- Observed latency and failure history change subsequent decisions.

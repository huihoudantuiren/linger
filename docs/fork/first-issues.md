# Initial community issue drafts

These are proposals for this fork, not already-open GitHub Issues and not
promises of performance gains. Confirm scope with a maintainer before starting.

## 1. Test long sequences of priority updates and cancellations

Suggested labels: `testing`, `scheduling`, `good first issue`.

Existing `queue.test.ts` covers stable ties, individual promotion/demotion and a
cancellation race. Add a deterministic generated sequence that mixes those
operations repeatedly. Assert reserved classes are never demoted, equal-score
waiters keep stable ordering, canceled waiters never acquire, and leases are
released once. Use the existing CPU queue test seam; do not add a model or change
production behavior. Done when a reproducible failing seed/sequence is printed
and the case passes the existing focused tests. This is broader invariant
coverage, not a replacement for current tests or a performance claim.

## 2. Make benchmark setup assumptions discoverable from one example

Suggested labels: `documentation`, `benchmark`, `good first issue`.

The real drivers still assume a Phase 2 directory/port layout. Add a small,
annotated configuration example naming the required roles, files, model ID and
ownership checks, with nonfunctional placeholder credentials. Cross-reference
actual parser arguments and distinguish the v2/v3 drivers. Validate commands
using `--help` and offline `plan`; do not run a GPU experiment. Done when every
example field maps to an existing reader and the public docs link check passes.
This task does not change provisioning or promise portable live execution.

## 3. Portable single-trial qualification configuration

Suggested labels: `enhancement`, `benchmark`, `help wanted`.

Replace historical fixed-layout assumptions with validated explicit inputs in a
small driver change. Preserve PID/UID/path ownership checks, proxy epoch/budget,
fresh Task identity and refusal to repair effects. Add CPU tests for invalid
paths, foreign processes and mismatched endpoint/state bindings. A live proof
requires separately authorized resources. This task is larger than a first issue.

## 4. Ordinary-task delay under urgent bursts

Suggested labels: `research`, `scheduling`, `fairness`.

Ordinary A completion increased 48.2–105.6% in the observed comparisons. First
add a CPU scenario with repeated urgent arrivals and sustained reserved-class
traffic; report finite-window waiting, deadline misses and unfinished work.
Propose a policy only after defining its tradeoffs and invariants. Do not weaken
chat/approval priority or claim universal starvation prevention. Real performance
validation is a later, separately budgeted step.

## 5. Controlled mixed-length comparison and workflow overhead

Suggested labels: `research`, `benchmark`, `performance`.

Mixed-length throughput regressed, and creation/callback work varies. Implement
an offline plan/readout for the four declared comparator arms and complete
attempt accounting. Separate phase observations only when native identities and
timestamps support them. Keep content and delivery checks identical, report
missing usage and do not equate fewer calls with less GPU computation. Acceptance
requires CPU fixtures first; a repeated real comparison is optional and needs
resources, not an assumed speedup.

## 6. Resolve migration 898 policy conflict with upstream

Suggested labels: `bug`, `integration`, `help wanted`.

Review the pinned base's invalid foreign key and the already tested one-line
repair against upstream migration-history policy. Propose an upstream-approved
fresh-install/upgrade procedure with real PostgreSQL evidence and preserved
history. Do not disable the migration gate or alter applied data to obtain a pass.
This needs database/migration experience and is not a first issue.

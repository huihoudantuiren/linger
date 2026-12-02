# Find a first contribution

These are scoped task briefs, not already-open GitHub Issues or promises of
performance gains. Try [Start here](start-here.md) first. Small documentation or
test fixes can go straight to a PR against this fork's `research/scheduling`.
Discuss larger implementation changes before starting. Maintainers can turn an
agreed brief into an Issue; `good first issue` should mean a bounded scope with
clear acceptance criteria and someone available to review it.

## Start with a small change

### A. Test the exact workload-file size boundary

Suggested labels: `testing`, `good first issue`.

**Why:** `service-workload.py` reads at most 65,537 bytes and rejects files over
64 KiB. The existing scenario tests cover invalid fields and duplicate JSON
keys but do not exercise this exact file-size boundary.

**Where:** `scripts/dynamic-scheduling/test_service_scenario.py` and the existing
`service.workloads.read` test seam. No production change is needed.

**Done when:** A valid configuration padded with JSON whitespace to exactly
65,536 bytes is accepted, and a 65,537-byte file is rejected with the declared
size error. Generate files in a temporary directory. Keep the fixture small in
source; do not commit a padded file. Run:

```bash
python3 -m unittest discover -s scripts/dynamic-scheduling -p 'test_service_scenario.py'
```

### B. Verify the model-free walkthrough on another operating system

Suggested labels: `documentation`, `good first issue`.

**Why:** The maintained execution evidence is from Linux. Contributors should
be able to distinguish portable Python planning from Linux-only inference guards.

**Where:** [Start here](start-here.md), with the exact commands and Python version
in the PR description. Use a machine you already have; no GPU or cloud rental.

**Done when:** Record a macOS or Windows run of the summary and JSON planning
commands, the original public-arithmetic checker and the focused scenario tests.
Report failures too. Fix instructions where necessary and keep platform claims
limited to those commands; do not infer full-application support from a preview.

### C. Extend result inspection to the earlier persistent-service study

Suggested labels: `testing`, `benchmark`, `help wanted`.

**Why:** The [result inspector](../dynamic-scheduling/inspect-results.md) covers
the prefill and cache-budget studies. The earlier persistent-service study has
four scenarios and 24 measured cells, including important first-response costs,
but no matching summary command yet.

**Where:** `scripts/dynamic-scheduling/inspect-service-results.py`, its tests and
`docs/dynamic-scheduling/persistent-service/`. Agree on the scenario grouping
before implementation; reuse the existing manifest validation.

**Done when:** All four scenarios and 24 cells are accounted for, missing/failed
cells are rejected and the first-response regressions remain visible. Missing
CPU counters must stay unavailable, not zero. Preserve the two existing study
checks and all public evidence bytes. Add temporary-fixture tests and document
the summary's limits. This is broader than the two starter tasks above and is
not automatically a `good first issue`.

## 1. Test long sequences of priority updates and cancellations

Suggested labels: `testing`, `scheduling`, `help wanted`.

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

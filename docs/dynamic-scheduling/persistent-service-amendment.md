# Persistent-service qualification and resource admission amendment

Declared on 2026-12-01 before a second qualification or measured inference.
The [original protocol](persistent-service-protocol.md) and qualification remain
retained. Runtime ranking, prompts, model, generation limits, tools, capacities
and measured comparisons are unchanged.

## Retained interruption

The first qualification planned eight cells: five passed, the delayed runtime
cell failed after four model calls when root free space fell to 0.632 GiB,
and two changed-prefix cells were not run. It made 64 model calls. These are
qualification observations only and never enter measured estimates.

Read-only investigation found a separate service's recurring core-dump cycle.
With all experiment model processes stopped, root free space fell from 4.266 GiB
to zero and then recovered to 4.253 GiB as another dump finalized. The benchmark
did not delete files or modify that service. Private operational diagnostics
are retained locally; other users' paths and service metadata are not published.

## Continued experiment

After the user requested continuation, a new qualification directory is allowed
with the same eight-cell workload. It does not replace the first attempt. Across
two planned qualifications and the original 24 measured cells, the declared
maximum is 480 owned model calls; 64 have already occurred in qualification one.
No automatic retries or replacement samples are introduced.

The harness can stop **between cells** with `--max-cells` and continue only
unattempted cells using `--resume`. Source/model/executable hashes and the full
plan must match. Completed cells are immutable; a resource-failed cell remains
failed and is skipped. An incomplete record or non-resource failure blocks
resumption. Both incomplete qualifications and any failed measured cell remain
in the denominator. Never pause inside a measured cell to conceal resource
waiting or reset priority-hint ages.

Admission can wait between cells for root space to recover or to avoid an
observed recurring host disturbance. These gaps are outside the declared
per-trial timing boundary, which is unchanged; record them in local launch logs.
This does not make the host disturbance disappear from the limitations or make
the result a production throughput estimate. The per-request resource stops,
180-second cell limit and 1,800-second invocation limit remain unchanged.

Temporary sockets, Node caches and outputs use an owned directory under the
workspace on `/home`. Restricted shells may need permission to bind a private
Unix socket; this does not authorize a shared network service or GPU request.
The production Computer isolation and production scheduler are not altered.

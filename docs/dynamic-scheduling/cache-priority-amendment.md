# Queue protocol qualification correction

Recorded on 2026-11-30 after the first qualification attempt and before its
replacement qualification or measured matrix.

The initial baseline trial completed its three preparation requests and tool,
then failed at queue dispatch: the production queue emitted a human-readable
log line into the driver's stdout, which the harness expected to contain only
JSON protocol messages. No queued requests ran. The remaining seven planned
qualification cells were not run. Raw evidence is retained.

The driver now selects the existing JSON log format. The reader preserves
production log records and consumes explicit ready/dispatch/done messages,
using an unbuffered pipe with bounded framing and deadlines. Logging remains
enabled. The resource budgets, model, workload, ranking, cache sizes and planned
measured comparisons are unchanged. A fresh qualification uses a new directory;
the failed attempt is not replaced or counted as a performance sample.

The second qualification passed all four pressure arms, then stopped in the
fits-cache baseline before its continuation request: available root-filesystem
space fell to 0.896 GiB, below the existing 1 GiB guard. That attempt retains
four passes, one failure and three unrun cells. Both owned processes exited.
No experiment files were written to the root filesystem and no other user's
files were removed. Root space subsequently recovered without intervention.
A third qualification may start only after three resource observations remain
above the unchanged limits; it again uses a fresh evidence directory. The
first two attempts remain excluded from measured estimates.

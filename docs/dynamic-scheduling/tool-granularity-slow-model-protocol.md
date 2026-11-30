# Supplement: slower fake-model service

Declared on 2026-11-30 after qualification of the
[primary protocol](tool-granularity-protocol.md), before running this supplement.

The qualification's model-only control also improved with overlapping
workflows. Its first backend requests arrived roughly 75-90 ms after timed
dispatch despite prepared Pi processes. This is native/client/dispatch time,
not a measured tool wait. The exact internal attribution is unresolved; a
prepared process does not imply a warmed provider client or steady-state
multi-turn execution.

The audited P3 trace contains 40,395 ms of Task proxy intervals across 20
requests, approximately 2.02 seconds per request. This single trace is not a
latency distribution or a calibration of the synthetic backend. It nevertheless
motivates a separate **2,000 ms** fake-service sensitivity, to test whether the
0/80 ms primary settings exaggerate the share available for overlap.

Use the unchanged tool fixture and trial implementation, all three workloads
and all three arms. Run three rotating rounds, so each arm is first once:
**27 trials / 54 workflows**, expected 156 fake backend requests and 108 real
tool calls. Preserve failures and stop on the first one. Use a fresh output
directory and the same resource stops. Do not combine these samples with the
six-round primary estimates or treat the delay as a real-model measurement.

No new scheduler behavior, model prompting or inference service is introduced.
Expected wall time is several minutes, mostly waiting on owned CPU timers.
The question is whether overlap remains material as model service dominates;
the experiment has no required speedup threshold.

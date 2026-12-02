# Single-waiter reorder experiment protocol

Recorded before implementation measurements on 2026-12-02.

Base: b7881408655847bf662e4808cba7e634ab53384a. Try a linear placement of a known added or reprioritized waiter, retaining the original full sort when the remaining queue is not ordered or any numeric priority is NaN. Releases and refreshes retain the merged live-order check. Priority classes, callbacks, capacity and leases remain unchanged.

Reuse scripts/dynamic-scheduling/benchmark-queue-order.mjs without changes: sizes 1/8/32/128, burst/refresh/priority-churn, two warm-up rounds and seven measured alternating pairs per condition. Run two complete matrices in separate Node processes with the same implementation. Preserve both matrices, all warm-up cells, aborted output and rejected candidates. Do not pool different implementations or retry failed observations under the same identifier.

Adoption requires zero correctness failures, a pooled paired wall-time and process-CPU decrease of at least 10% in the 32- and 128-waiter churn conditions, no pooled wall-time regression above 10% in any condition, and no pooled process-CPU regression above 15% in any condition. Both matrices must show the same improvement direction for the two primary churn conditions. Pooled means use all 14 log candidate/baseline ratios; medians and each run's estimates are also reported. The purpose of the second process is confirmation, not choosing the faster run. If these conditions fail, reject the candidate; a new implementation must get a new identifier and retain prior evidence.

Resource limits remain in the harness (root >=1 GiB, work disk >=5 GiB, RAM >=8 GiB, load <=half logical CPUs), plus external 150s timeout per matrix and nice 10. Use the existing private scratch directory on the work disk for temporary files and Node compile cache. Serial execution only; no GPU/model, external inference endpoint or shared service restart. Stop after a resource/correctness failure; investigate before any new run. A process-CPU counter includes Node helper threads and is not energy. These component costs cannot establish application or inference speedups.

## Candidate v2, recorded before its measurements

Candidate v1 failed adoption: pooled 128-waiter churn wall time changed +0.03% and process CPU +30.08%, while 32-waiter churn improved. The one-waiter churn CPU control also exceeded the 15% ceiling. Retain both completed matrices and the rejected source.

Candidate v2 replaces the two splice operations (which return temporary arrays) with an in-place move of the intervening entries. Validation and the insertion index are unchanged. Keep the same baseline, unchanged harness, two independent matrices, resources, controls and all acceptance thresholds. This is a hypothesis about allocation/movement overhead, not an established cause of v1's CPU regression.

## Bounded small-queue candidate v3 and longer timing, before new measurements

Candidate v2 also failed the original criterion: pooled churn at 128 waiters changed +7.54% wall and +31.75% process CPU; 128-waiter refresh CPU increased +21.11%. Both short matrices remain evidence for a rejected unrestricted implementation.

The new hypothesis is deliberately narrower: use single-waiter placement only up to 32 waiting entries, and retain native sort above that bound. Keep v2's in-place move. The cutoff is selected from exploratory v1/v2 observations; v3 must be measured on new runs, including previously unmeasured 16- and 64-waiter conditions. Do not count exploratory observations as confirmation. This candidate cannot meet the original goal of improving both 32 and 128 churn and must not be described as doing so.

Short cells are approximately 1–5 ms in several controls. Add an explicit steady preset to the same harness: sizes 1/8/16/32/64/128; burst operations max(128, 4096/size); refresh 65536 operations; churn 16384 operations for sizes below 16 and 8192 otherwise. Retain two excluded warm-up rounds and seven measured alternating pairs. Keep budgets and resource boundaries unchanged. Retain the original short preset for replay; record timing preset and operation counts in each manifest. Never pool short and steady samples.

Before v3 measurements, run one short and one steady baseline-versus-baseline control, both arms using the same compiled baseline module. These measure within-process repeatability, not the effect of JIT interference between different code variants or the cause of prior regressions. Preserve every control cell. A steady control with an absolute paired wall-time change above 10% or process-CPU change above 15% in any condition invalidates adoption from this measurement method.

Then run exactly two steady v3 comparison matrices in independent processes. New adoption criterion: pooled wall and process CPU decrease at least 10% in BOTH 16- and 32-waiter churn; both comparison processes show improvement in those primary metrics; NO pooled wall regression above 10% or process-CPU regression above 15% in ANY of the 18 conditions; zero correctness failures and the steady control must satisfy its limits. Report every control and both comparison processes separately and pooled. Any failure is retained and cannot be replaced by rerunning the same identity. Larger queues are regression controls, not improvement targets. If this fails, do not adopt v3 under this protocol.

## Resource interruption and execution-order deviation

The short baseline control stopped at measured round 1, burst size 8, candidate arm, with Insufficient free resources. Its incomplete file is retained and is not a complete control estimate. The next steady control was launched before the prior exit status was inspected, contrary to the intended stop-and-investigate sequence. This execution-order mistake is recorded explicitly. By the time it was inspected, the steady control had completed all 324 sample cells; its own per-cell resource checks passed. No process needed termination, no threshold was lowered, and no failed sample was replaced. The root filesystem subsequently showed about 3.43 GiB free. Shared-root free-space fluctuations remain unattributed. Subsequent commands inspect completion before proceeding.

## Final measurement calibration, before comparison runs

The completed steady baseline control failed its own criterion: one-waiter refresh showed +16.39% wall and +33.09% process CPU between identical code. Thus no v3 adoption is valid under the steady measurement protocol. It does not establish which historical comparisons were affected or identify a cause.

One final calibrated timing preset is defined before further measurements. Keep the steady workloads except refresh repetitions: 524288 for sizes 1 and 8, and 131072 for sizes 16/32/64/128. After each forced GC, wait 50 ms outside the measurement before setup/timing, equally for both arms. Record this delay and exact counts in the manifest. The purpose is to give short refresh cells more work and allow pre-measurement helper activity to settle; neither effect is assumed to explain the prior failure. Keep the 120-second inter-cell budget and external 150-second limit, two warm-up rounds, seven alternating measured pairs, and all resource thresholds.

Run one calibrated baseline control. If any condition exceeds the existing absolute 10% wall or 15% CPU control limits, stop this optimization attempt without adopting v3; no further timing/policy adjustment or replacement control is planned. If it passes, run exactly two calibrated v3 matrices and apply the same v3 adoption criterion (16/32 churn >=10% wall and CPU benefit in pooled data, improvement direction in both processes, no >10% wall or >15% CPU regression in any condition). All earlier attempts remain published separately. Do not pool timing presets or change the 32-entry algorithm cutoff from the confirmation data.

## Final decision

The calibrated same-source control still failed the unchanged 15% CPU-repeatability limit: 32-waiter churn was +15.1088575% and 64-waiter churn was -15.4711917%. Wall-time deviations stayed within 10%. No rounding exception is applied. As declared, do not run v3 confirmation matrices and do not adopt v3. Restore the exact queue source from b7881408. Keep v3 as an unmeasured proposal patch with correctness coverage, not as a performance success. No new production queue optimization is accepted in this study.

The resource-failure record contains the guard message but not its failing snapshot. Root-space exhaustion is a plausible explanation given observed fluctuations, not a proven attribution for that exact cell. The delivered harness includes the resource values in future admission failures. This diagnostic-only addition follows the measurements; reconstruction patches identify the exact measured harnesses.

This is a transcription of the working protocol, not an externally timestamped preregistration.

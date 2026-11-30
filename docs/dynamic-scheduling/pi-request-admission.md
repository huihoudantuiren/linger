# Request admission through the real Pi runtime

Date: 2026-11-30. **This is a CPU integration proof, not a new performance
benchmark.** It follows the [tool-wait overlap experiment](tool-wait-overlap.md)
and uses the installed, pinned Pi 1.5.2, Linger's existing Go Native Runtime,
the managed Pi extension, real child processes and ephemeral loopback HTTP
servers. The model responses remain scripted. No shared model, GPU, live
service configuration, production scheduler or upstream dependency was changed.

## What this resolves

The earlier timer-based result suggested overlapping independent tool waits
while keeping model service serial. The native integration now demonstrates
that one Pi workflow can finish while another is waiting for a tool. It also
exposes two boundaries that a deployable implementation must respect:

1. Pi awaits `before_provider_headers` and `before_provider_request`, but
   **catches their exceptions and continues the request**. Both behaviors
   were reproduced through actual Pi processes and an observed HTTP request.
   An extension that throws when a permit cannot be acquired does not enforce
   admission. This is a property of the inspected pinned version, not a claim
   about every Pi release.
2. **Native process exit is not backend execution completion.** After an
   active request was cancelled, the Native Runtime confirmed Pi's exit while
   the fake backend was still executing. The next workflow remained queued
   until that backend explicitly acknowledged stopping.

The proposed granularity is still two independent workflows and one model
request at a time. These results establish a feasible native execution path
for that experiment, but neither a speedup nor safe deployment against an
arbitrary existing inference endpoint.

## Executed cases

The final focused run used Go's race detector. All six leaf cases passed;
they are five top-level tests because the hook test has two subtests.

| Case                                   | Observed result                                                                                                                                                                                     |
| -------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Headers hook                           | The pending hook held the request; its exception did not prevent dispatch.                                                                                                                          |
| Payload hook                           | The pending hook held the request; its exception did not prevent dispatch.                                                                                                                          |
| Two native workflows                   | A entered a real `bash` tool making local HTTP I/O. B completed before A's I/O was released. A then committed the expected file and completed. Three model requests, peak backend concurrency one.  |
| Queued and active cancellation         | Queued B was cancelled without reaching the backend. A's Pi process exited while its backend remained active. C started only after A's backend stopped. Two backend requests, peak concurrency one. |
| Broken upstream stream                 | The connection disappeared while fake backend work continued. The permit stayed occupied and B was cancelled without dispatch. No transparent retry.                                                |
| Clean EOF without stop acknowledgement | Pi reported successful completion, but the missing backend acknowledgement kept the permit occupied. B was cancelled without dispatch.                                                              |

The final suite dispatched **nine requests to owned fake backends** and
started **eleven native Pi Operations**; none contacted a real model. Three
queued requests were cancelled before dispatch. Expected fault injection is
part of the protocol tests, not a filtered performance sample. Earlier local
development attempts and their logs are retained separately from the final
source-bound proof.

The tool effect was written once with exclusive creation and checked byte for
byte. Its SHA-256 is
`928e30772870b4bcdf0d6b554a311b2a02b90bec4695a5b10dd7415e0c9231fb`.
The [reviewed evidence](pi-request-admission/evidence.json) records ordered
events, test results, source hashes and dependency versions. Raw local test
logs remain under the ignored `.linger-runtime/pi-admission-review/` directory.

## What the adapter does and does not prove

The [test fixture](../../apps/computer/local-daemon/internal/provider/native/pi_admission_fixture_test.go)
is a small transport adapter inside the Native Runtime test package. It is
not a second Runtime, a deployed proxy or a replacement for `ModelQueue`.
The [integration cases](../../apps/computer/local-daemon/internal/provider/native/pi_admission_integration_test.go)
call the existing `Open("pi", ...)` / `Start(...)` interfaces with isolated
homes, workspaces and session roots. Provider selection is explicit; only the
owned loopback fake provider is configured. Ambient credentials, user
configuration and extensions are not inherited. The real managed extension
remains active, including for the built-in tool execution.

The adapter owns the upstream connection independently of the downstream
client. Cancelling a queued request removes it before dispatch. Disconnecting
an active client does not cancel or stop draining the upstream response.
Release requires a clean successful response **and** an explicit
`X-Fixture-Work-Stopped: true` HTTP trailer from the owned fake backend.
This trailer is a test contract, not a standard OpenAI API field. A missing
trailer, transport error or upstream timeout retains the permit. Timeout
therefore does not authorize new work; the fixture owner closes its resources
during test cleanup.

Normal HTTP EOF, SSE `[DONE]`, a finished assistant message and a successful
native Outcome are intentionally not treated as independent evidence that a
remote engine stopped. An actual backend adapter needs an equivalent verified
completion contract. **Pointing this fixture at an ordinary model server would
not work**, and the fixture exposes no configurable external backend URL.

The tests use at most two concurrent Pi processes and one backend request.
They do not exercise Agent Service admission, the Runner Gateway, TeamHub
result delivery, service restart, queue recovery, cache residency or scheduler
fairness. Tool I/O is deliberately held by a test barrier to establish event
ordering. Its waiting time is artificial and must not be used as a performance
measurement. The managed extension is loaded, but these cases do not qualify
every permission-review policy or arbitrary tools.

## Reproduce without a model or GPU

Install this checkout's pinned dependencies using the repository instructions.
The optional Go build tag includes the real-Pi tests on POSIX systems; ordinary
Go unit tests do not require Pi to be installed. A missing Pi installation
fails the tagged suite rather than silently skipping it.

From the repository root, using the declared Node and Go toolchains:

```bash
pnpm install --frozen-lockfile --prefer-offline
mkdir -p .linger-runtime/pi-admission-review
pi_admission_tmp=$(mktemp -d "$PWD/.linger-runtime/pi-admission-review/tmp.XXXXXX")
cd apps/computer/local-daemon
TMPDIR="$pi_admission_tmp" GOTMPDIR="$pi_admission_tmp" \
  GOMAXPROCS=2 GOFLAGS=-p=2 bash ../run-test.sh \
  go test -race -tags pi_integration ./internal/provider/native \
  -run '^TestPiRequestAdmission' -count=1 -timeout=120s -v
```

Check free space on the chosen temporary filesystem first. The build and test
temporary directories are explicitly kept on the checkout's filesystem here;
choose a task-owned directory on another sufficiently large filesystem when
needed. Do not change other users' caches or service state to free space.

The normal Computer launcher requires `unshare` and `tini` on local Linux.
On the development host that launcher remains unavailable. The reported
focused proof deliberately ran this exact test selection directly on the host,
with task-owned children and loopback servers, without claiming PID-namespace
isolation. It did not disable the launcher for the broader gate. Follow the
repository's normal launcher wherever its prerequisites are available.

These optional tests are not currently wired into the default GitHub CI job.
No GitHub run or complete `make check` pass is claimed by the focused proof.

## Verification record

- The final tagged suite passed all six leaf cases with `-race`, using Node
  26.5.0, Go 1.26.0 and Pi 1.5.2. It ran serially with Go build parallelism and
  `GOMAXPROCS` both capped at two. Its temporary directory was on `/home`.
  `go vet` with the same build tag also passed.
- The first broader `make check BASE=15ceccf80e0940abc94ef45768de49d4821fb79b`
  completed the Desktop checks: 803 tests passed, six existing skips, 33 Python
  packaging tests passed and the cross-platform daemon build completed.
  Node Services typecheck and lint passed; its full test run had 3,041 passes,
  52 existing skips and six failures creating directories on the exhausted
  `/tmp` filesystem. A concurrent focused Go compilation also failed with
  `ENOSPC`. Both failure logs are retained.
- After directing temporary files to a private `/home` directory and running
  checks serially, the affected Node Services process test file passed all
  13 tests. This focused recovery does not turn the earlier failed full-gate
  invocation into a passing run.
- A separate `make check-computer` passed typecheck and lint, then stopped at
  the unchanged launcher prerequisite for `unshare` and `tini`. Broader
  Computer process tests were not run by disabling that requirement.
- The separate `make check-repository-gate` passed, including 494 script
  tests with four existing skips, environment inventory, changed-file checks
  and documentation links. This narrower gate does not replace the failed
  full check or the blocked Computer process tests.

The root filesystem had about 3.5 GiB available after the failed processes
exited; `/home` had about 900 GiB. No other user's files or shared service were
changed to recover space. Raw logs remain local. The original private model
request-log hash is unchanged; all new model responses came from the owned
test servers.

## Performance decision

There is still **no new measured real-model improvement**. The earlier
synthetic tool-heavy time reduction of 59.76% is not a native-runtime result.
The P3 trace's 25.209 seconds of queued work overlapping tools without an
observed model request is an opportunity to investigate, not a predicted
25.209-second saving. Dependencies, resident process overhead and actual tool
arrival patterns can remove much of that opportunity.

The evidence supports testing workflow overlap before another priority-weight
search. A real comparison still needs an owned backend completion contract,
bounded resident workflow admission and the actual orchestration/delivery
path. Keep serial model capacity identical, compare whole-workflow serial
against two-workflow FIFO, and report ordinary flow time and failures as well
as urgent latency and batch time. Include real I/O workloads plus model-heavy
and dependent controls. Do not increase shared-model concurrency, reset a
request budget, or add artificial sleeps to manufacture a gain.

# Amendment: explicit one-token static warm-up

Declared on 2026-11-30 after the first qualification stopped, and before any
measured matrix. The [original protocol](kv-offload-protocol.md) remains intact.

The inspected llama.cpp documentation says `n_predict=0` evaluates the prompt
without output. The actual owned b12774 / commit `171527522` server instead
returned one token (`25`, content `:`) for the 256-token static prefix. Its
response recorded `generation_settings.n_predict=0`, `tokens_predicted=1` and
`timings.predicted_n=1`. The experiment correctly rejected that response.
No shared endpoint received a generation request.

The first qualification retains **five attempted trials: four passed and one
failed**, with the sixth planned trial unrun. It made 13 inference requests.
Its source, responses and log are retained; none of those rows will enter the
measured comparison. This is a backend/API behavior difference from the
documented zero-output assumption, not a successful pure-prefill validation.

The revised warm arms explicitly request **one token** from the static prefix,
discard that output, and charge its complete request time to warm-up and total
sequence cost. The user's later input is still absent from warm-up. Verify the
next request's actual prefix reuse and identical main-request outputs; do not
reuse the warm-up output as a tool result or as user-visible work.

All other arms, inputs, resource stops, sequence boundaries and request counts
remain as declared. Run a new six-trial qualification in a fresh directory,
then the original eighteen-trial measured matrix if qualification succeeds.
The two warm arms add two generated tokens per qualification round and six
across the measured matrix. No zero-token request is retried or relabeled.

This amendment does not modify the backend or Linger's existing PolyStrata
prefill-only implementation, whose different `strata_pin` contract is outside
this llama.cpp experiment.

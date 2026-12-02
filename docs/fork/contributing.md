# Contributing to the scheduling fork

Welcome to an experimental extension of upstream Linger. Start with the
[model-free walkthrough](start-here.md), [overview](overview.md), [roadmap](../../ROADMAP.md) and
[small contribution tasks](first-issues.md). The original
[contribution guide](../../CONTRIBUTING.md) and nearest `AGENTS.md` still apply.

## Development workflow

Small documentation fixes and focused tests can go straight to a pull request.
You do not need a model server or prior experience with Linger to make those
contributions. For policy changes, agree on the problem and comparison in
[Discussions](https://github.com/huihoudantuiren/linger/discussions) before
investing in an implementation or a model run. A negative result with complete
evidence is useful; a speedup is not a condition for a research contribution.

1. Branch from `research/scheduling` in this fork. Keep a change small and tied
   to one observable behavior. Avoid unrelated cleanup or a new executor.
2. Install the pinned toolchain and this checkout's own dependencies. Never
   symlink another checkout's `node_modules`. Use the
   [CPU quick start](overview.md#install-and-try-it-without-a-gpu).
3. Add or update tests for policy correctness, authorization or recovery behavior
   that changes. Reuse existing Vitest, Go and Python suites. Do not replace native
   acceptance with mocks or assert that a skipped test passed.
4. Run focused tests and the affected app checks. Before review run
   `make check BASE=origin/research/scheduling CHECK_JOBS=1` and
   `make check-repository-gate BASE=origin/research/scheduling`. A local worktree
   without that remote can use the exact target commit. Record all failures,
   including known base failures in [release checks](release-checks.md).
5. Use Conventional Commit messages. The existing hook applies ESLint/Prettier
   to staged files. Review `git diff --check`, the final staged diff and generated
   contracts. Keep original evidence immutable; put new runs under ignored paths.
6. Open a PR against **`huihoudantuiren/linger:research/scheduling`**. GitHub can
   default to the upstream base when comparing forks; inspect both repository
   and branch before submitting. Explain the problem,
   resulting behavior, tests, tradeoffs and limits. Do not force-push shared
   branches. A fork PR is not an upstream endorsement or an upstream contribution.

Code, prompts, repository docs and tests are English; upstream translation
catalog exceptions remain unchanged. Format/lint requirements and module
ownership rules are in `AGENTS.md`. Do not introduce natural-language keyword
matching for authorization or scheduling decisions.

Before review, provide the smallest reproduction, commands and outcomes, and
any known limitation. Keep feedback about code and evidence, welcome questions,
and avoid personal remarks. Maintainers may request a smaller scope or more
evidence; there is no promised review deadline or production support SLA.

## Bugs and scheduling proposals

Use the Bug report or Feature request template. Include commit, policy JSON,
runtime/model, exact reproduction, expected/actual outcomes and redacted evidence.
Route security findings according to [SECURITY.md](../../SECURITY.md); do not post
credentials, private messages or native transcript dumps in public Issues.

Before algorithm work, identify the failed objective: urgent latency, ordinary
latency, fairness, throughput, overhead or recovery correctness. Define an equal
workload baseline and outcome checks. The existing research does not support a
universal speedup. An optimization idea is a hypothesis until measured. Review
[the required performance evidence](../dynamic-scheduling/reproduce.md#evidence-required-in-a-performance-pr).
GPU measurements are opt-in and require an owner-approved budget and resource
monitoring. CI never starts a model server or performs GPU stress tests.

## Keep the upstream relationship healthy

Preserve upstream attribution, LICENSE, NOTICE and public history. Fetching
upstream is safe; integrating it belongs in a reviewed synchronization branch:

```bash
git remote add upstream https://github.com/simplexai-labs/linger.git
git fetch upstream main
git switch -c sync/upstream research/scheduling
git merge --no-commit upstream/main
```

If `upstream` already exists, inspect its URL instead of replacing it. Resolve
conflicts with the affected module owners, run checks, then commit and propose a
PR. `git merge --abort` leaves an unfinished merge without changing the research
branch. Do not rebase or force-push shared research history just to match main.

For a mature upstream contribution, branch from current upstream main and
cherry-pick or extract the smallest relevant change. Keep experiment publication
and server-specific tooling out of that PR. Include behavior/regression tests,
reproduction evidence and performance tradeoffs; follow upstream's current PR
and contributor-license rules. Ask upstream whether it wants a feature before
preparing a broad integration.

All contributions retain the applicable upstream and third-party license terms.
The producer's contributor conditions are preserved; this fork does not replace
those conditions with an MIT or standard Apache contribution agreement.

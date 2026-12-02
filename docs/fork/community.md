# Community operations

## Short introduction

Linger — Experimental Scheduling Fork explores how tools, model caches and task
priority interact in personal-agent workloads. Built on SimplexAI's Linger, it
offers configurable scenarios, model-free planning and traceable CPU experiments.
Results include conditional gains, resource costs and latency regressions;
stable full-application acceleration is not established. You can contribute
tests, clearer instructions, reproducibility reports or research ideas without
a GPU. Start with the [walkthrough](start-here.md) and a [small task](first-issues.md#start-with-a-small-change).

This text is provided for the maintainer to share. No recruitment message,
email, collaborator invitation or issue announcement is sent automatically.

## Suggested labels

Use `bug`, `enhancement`, `documentation`, `testing`, `scheduling`, `benchmark`,
`fairness`, `performance`, `research`, `integration`, `help wanted` and
`good first issue`. Use `good first issue` only after a maintainer has confirmed
scope, acceptance criteria and an available reviewer. Do not label speculative
algorithm redesign as a beginner task. Initial drafts are in [first-issues.md](first-issues.md).

GitHub uses [contribution labels](https://docs.github.com/en/communities/setting-up-your-project-for-healthy-contributions/encouraging-helpful-contributions-to-your-project-with-labels)
to help people find approachable work. A label is useful only with a concrete
problem, starting files, a verification command and a clear stopping point.
The task briefs are not advertised as already-open Issues.

## Discussions

Use [fork Discussions](https://github.com/huihoudantuiren/linger/discussions) for
questions and research ideas. Suggested categories are Q&A, Research ideas,
Benchmark methodology and Show and tell; category customization is a maintainer
choice, not a claim that all these categories already exist.
Use Issues for reproducible defects and accepted bounded work. Keep speculative
performance ideas in Discussions until an evaluation plan exists. Do not upload
private traces or unlicensed model files. Follow the
[GitHub Discussions guide](https://docs.github.com/en/discussions/quickstart)
when changing settings. No welcome post, recruitment announcement or invitation
is published by this setup.

## Welcoming a contribution

Read a newcomer's reproduction before asking for a larger environment. Keep the
initial change small, say which acceptance criterion is missing, and explain
why an additional check is needed. Treat documentation and unsuccessful but
well-measured experiments as contributions. Do not require a GPU result for a
documentation or model-free test fix. Discuss the evidence and code, not the
person. Review capacity and response times are not guaranteed.

## Invite a collaborator

After agreeing on a role and receiving the person's GitHub username:

1. Open the fork's **Settings → Collaborators** (the exact wording can vary).
2. Choose **Add people**, enter the verified username, inspect the selected
   account and send the invitation only after the owner explicitly authorizes it.
3. Personal-account repositories use collaborator access; organization-owned
   repositories offer finer repository roles. Start with the least access needed.
   Do not promise a Maintain role exists for a personal repository.
4. Have contributors initially use their own forks and pull requests. An
   invitation is unnecessary for this workflow. Reserve broad access for trusted
   maintainers with an established review history.

No strangers receive Write, Maintain or Admin access automatically. Review access
periodically and revoke unused permissions. Prefer branch protection/rulesets
with PR review and the actual CPU checks once their GitHub runs are verified.
Do not make the known failing migration-policy check disappear to claim green CI.

## Upstream contributions and synchronization

Follow [the contribution guide](contributing.md#keep-the-upstream-relationship-healthy).
Keep the fork's research branch distinct from upstream main. Mature upstream
PRs should isolate a correctness fix or a measured, bounded enhancement, credit
upstream, and include regressions and failure evidence. An upstream maintainer's
review is required; this fork does not imply their approval or support.

GitHub's [fork documentation](https://docs.github.com/en/pull-requests/reference/forks)
explains the source relationship and visibility. Public upstream forks are public;
a public fork is not a private staging area. Review the exact publication tree
before the first push. Preserve the upstream License and third-party notices.

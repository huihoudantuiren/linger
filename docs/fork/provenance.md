# Origin, attribution and publication scope

Upstream: <https://github.com/simplexai-labs/linger>.
Copyright holder: **SIMPLEX AI TECHNOLOGIES PTE. LTD.** Original development and
maintenance belong to SimplexAI and the contributors recorded in Git history.
Fork maintainer: **Chao Liu** (`huihoudantuiren`).

The original clone's reflog records cloning that URL. The research began at
`1a3fb7cd087f7d95fcaf6034f43f8b748375fd98`, with 1,220 reachable upstream commits.
Before publication preparation, the research branch had no independent commits;
869 paths were staged (790 additions and 79 modifications). Of these, 719 were
research documentation or evidence paths, and 150 were source, tests, contracts,
configuration or experiment scripts.

At review, upstream main was
`e84bd38c`, 29 commits ahead of the research base. The research branch retains its
base; those newer changes were not silently merged into the verified scheduling
implementation. Upstream `main` must remain intact on the fork. Original author
identities and commit history are preserved. New research/preparation commits
use Chao Liu's GitHub no-reply identity; upstream commits are not reattributed.

## Contribution boundaries

The scheduler extension adds task priority/deadline/override metadata and API
checks, numeric policy configuration, weighted scoring and aging, conservative
resource admission, native safe-boundary yield selection, an existing-Task CLI
and form, and tests and experiment tooling. It reuses TeamHub persistence,
ModelQueue, the Context Run loop, native cleanup and Runtime Session recovery.
The core algorithm was not changed for publication.

Two supporting fixes are included separately in scope: native Linux temporary
socket placement for the Computer and a one-line repair to historical migration
898's invalid tenant foreign key. The latter conflicts with the upstream
immutable-migration gate; this is disclosed, not bypassed. Scheduling schema
migration 899 is new.

The latest unsuccessful prompt performance variant was reverted before this
preparation. It is not part of the implementation being published. Reports do
not claim stable overall speedup, full product acceptance or production readiness.

## Publication data boundary

The publication worktree keeps the full upstream history and applies the
research source diff. The original working tree, all 869 staged changes and
original native evidence remain intact in the maintainer's local archive.
Public numeric tables are selected and checked; operational logs, screenshots,
credentials, server environment files, native Session archives and machine paths
are excluded. This is a separate publication subset, not deletion or rewriting
of the original evidence. See [the benchmark provenance](../dynamic-scheduling/published-data/provenance.json).

Existing upstream large demonstration assets and test-only TLS keys are retained
with their original notices and history. They are not this fork's credentials or
model weights. No new model weights, downloaded datasets, dependency tree or
runtime state is distributed.

## License and third-party material

[LICENSE](../../LICENSE) is the upstream **modified Apache License 2.0**, not an
unmodified SPDX Apache-2.0 license or MIT license. It has additional hosted-service,
frontend logo/copyright and contributor conditions. A source fork preserves those
terms; it does not authorize operating a managed service for third parties.
The license and [NOTICE](../../NOTICE) are unchanged from the pinned upstream base.

Third-party material keeps its own terms. NOTICE includes Hindsight (MIT), Codex
material (Apache), BlockNote and River (MPL-2.0), fonts (OFL/Apache), libvips and
FFmpeg components (LGPL and distribution-dependent terms), and LiveKit packages.
LiveKit's model package has proprietary model terms distinct from Apache. Models
and installed dependencies are not bundled into this source publication. Future
binary/container redistribution needs its own dependency and notice review.
Do not remove logos, copyrights, notices or attribution, or relicense upstream
and third-party work as the fork maintainer's original code.

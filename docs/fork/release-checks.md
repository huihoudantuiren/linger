# Publication checks and known limits

This research branch is not a production release. CPU CI exercises scheduling
correctness and public arithmetic; it does not prove native model behavior,
full application installation or successful end-to-end delivery.

## Known inherited/research blockers

- Historical migration `00898_voice_settings.sql` references a missing tenant
  column/key in the pinned base. The original development repair removes that
  foreign key and has native database verification, but editing a historical
  migration is rejected by the upstream migration-history gate. That gate is
  retained and must not be marked passed. Resolve with upstream before normal
  migration-policy acceptance.
- Voice Runtime's terminal-audio expectation failed again during publication
  checks: `keeps audio still in the track out of what an interrupted reply played`.
  The suite reported 331 passed, 1 failed and 6 skipped. Its source is unchanged
  from the research base; the failure remains unresolved.
- Local Installation's `logs an exit it does not restart (startup)` test failed
  with `Native web identity could not be verified`. The suite reported 916
  passed, 1 failed and 15 skipped. Its source is unchanged from the research
  base. A focused diagnostic of the two matching tests subsequently passed;
  the cause has not been established and the original suite remains failed.
- React Doctor exited successfully with two nonblocking warnings in
  `task-scheduling-form.tsx`: eager date initialization and an index component
  in history-row keys. The rows render read-only text without per-row input
  state; no user-visible mix-up was demonstrated. These warnings were reviewed,
  not suppressed or converted into measured performance claims.
- Computer typechecking and linting passed, but the process suite stopped at
  its isolation preflight: `tini`/`docker-init` was unavailable. A separate
  user-namespace capability probe also failed with `Operation not permitted`.
  Isolation was not disabled to force a pass. The remaining Computer runtime
  checks were not reached by the full gate; they are not counted as passed.
- Ordinary chat and the natural-language three-document journey remain
  incomplete. The successful bounded file workload is a different acceptance scope.

Publication preparation records actual commands and outcomes in
[validation.json](validation.json). Until a result is recorded, it is pending.
No GPU experiment is required or performed for publication, and no failed
benchmark is repaired or retried under its original identity.

The dedicated Scheduling CPU workflow includes the existing upstream migration
history checker against the pinned research base. It is expected to fail until
the migration conflict is resolved. Focused scheduling tests passing does not
make that workflow or the full repository green. The upstream CI workflow and
its PR gates are retained.

## What and why

<!-- One or two sentences: what changes, and why. -->

<!-- Link the ticket. For a GitHub issue, use a closing keyword so merging closes it:
     "Closes #123". For another tracker, paste the full URL. A bare number is not enough. -->
Closes #

## Inputs I tried

<!-- List the files you ran through the change (fixtures, real DES files, edge cases).
     For extraction or classification changes, include at least one file that used to fail. -->

-

## Definition of Done

- [ ] A test covers this change. For a bug fix, the test fails before the fix and passes after it.
- [ ] Any file that triggered a bug is added as a test input with its expected output: an e2e case under `backend/tests/e2e/cases/`, or a fixture under `backend/tests/fixtures/` for a unit test.
- [ ] CI (`ci-gate`) is green.
- [ ] No test was deleted, skipped or marked `xfail` to get CI green. If one was, say which and why, and link a ticket:
- [ ] UI change: before/after screenshots attached below.
- [ ] Extraction / classification change: metric before → after on the eval set (or "n/a"):

## Compatibility and impact

Tick every box that applies and add a line on each. Leave the rest unticked.

- [ ] **Breaking change**: changes behaviour that users, scripts or saved data depend on.
- [ ] **API change**: request/response shape of a `/api/*` route, `/api/v1` (Access API) or an MCP tool.
- [ ] **Database migration**: new Alembic revision. Is it reversible, and is it safe on a database that already holds data? (Desktop runs `alembic upgrade head` on startup, after a backup.)
- [ ] **Configuration**: new or changed environment variable or setting. Updated `backend/.env.example` and `docs/deployment/configuration.md`.
- [ ] **Desktop**: affects the Windows app (`desktop/`, worker or job behaviour, `DHARA_DESKTOP`, bundled models or dependencies). Tested on desktop, or say why not.
- [ ] **Docs**: README or `docs/` updated, or no update needed.

## Risk / rollout notes (optional)

<!-- What could go wrong after merge, how you would notice, and how to roll back.
     Mention any follow-up step: re-run a migration, re-push a catalogue, rebuild the installer. -->

## Screenshots / notes


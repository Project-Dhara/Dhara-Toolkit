## What and why

<!-- One or two sentences: what changes, and which ticket it closes. -->

Ticket:

## Inputs I tried

<!-- List the files you ran through the change (fixtures, real DES files, edge cases).
     For extraction or classification changes, include at least one file that used to fail. -->

-

## Definition of Done

- [ ] A test covers this change. For a bug fix, the test fails before the fix and passes after it.
- [ ] Any file that triggered a bug is added under `backend/tests/fixtures/` with its expected output.
- [ ] CI (`ci-gate`) is green.
- [ ] No test was deleted, skipped or marked `xfail` to get CI green. If one was, say which and why, and link a ticket:
- [ ] UI change: before/after screenshots attached below.
- [ ] Extraction / classification change: metric before → after on the eval set (or "n/a"):

## Screenshots / notes


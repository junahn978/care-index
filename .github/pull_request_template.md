## Summary

<!-- What this PR changes and why, in a few sentences. -->

## Risk tier

<!--
Keep one tier and say why. The tier says how closely a reviewer reads the diff.
- Low: docs, copy, new tests, small styling. Scan the proof below, and merge once the verify check is green.
- Medium: UI components, new pages, backend changes outside the High areas. Check the test results and every Low item below.
- High: sign-in, authorization, Invitations, Delegations, Admins, Suspended accounts, a migration, or the checks themselves:
  backend/app/auth.py, backend/app/authorization.py, backend/app/*/invitation*.py, backend/app/*/delegation*.py,
  alembic/versions/, .github/workflows/, scripts/, backend/tests/conftest.py, .claude/settings.json.
  Read those files' diffs closely.
-->
Low / Medium / High:

## Testing & confidence

<!--
Sort every claim by how it was checked, and point at its evidence: a test, a line of the verify.sh log, a screenshot.
Anything nobody checked goes under Low, so a reviewer can check it by hand.
-->
- **High** (ran and passed): `scripts/verify.sh` printed `RESULT: PASS` on tree `<tree>`, which is this PR's `HEAD^{tree}`.
- **Medium** (read the code, or tested indirectly):
- **Low / unverified** (needs a human):

## How to revert

<!--
GitHub's Revert button on the merged PR, or `git revert -m 1 <merge commit>`, is enough unless this PR adds a migration.
Migrations are forward-only (ADR 0008), so then revert everything except the migration's file and the model changes it
matches. Without the file, `alembic upgrade head` can't find the revision the database is on, and the deploy stops.
Without the models, `alembic check` fails in the tests. The older code still works on the new schema (expand, then
contract). To undo the schema change itself, add a new migration in a later PR, once the revert is deployed.
-->

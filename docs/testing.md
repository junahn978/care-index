# Testing

## One-time setup

Postgres 17, the same major version as Supabase, running locally:

```bash
brew install postgresql@17
brew services start postgresql@17
```

The test dependencies, from the repo root:

```bash
.venv/bin/pip install -r backend/requirements-dev.txt
```

The tests create their own database, `care_index_test`, the first time they run. They never touch the database in `backend/.env`: `backend/tests/conftest.py` refuses to run unless `TEST_DATABASE_URL` (default `postgresql://localhost/care_index_test`) is a local database with "test" in its name, because every run wipes it.

## Running

Everything, the way you would before opening a PR, from anywhere in the repo or a worktree:

```bash
scripts/verify.sh
```

It runs every check below, even after one fails, and writes the outcome to `.claude/verification/<tree>.log`. `<tree>` is the hash of the working tree's content, which equals `git rev-parse HEAD^{tree}` once exactly that content is committed, so a log can be matched to the commit a PR contains. It exits 1 if any check failed, and 2, without writing a log, if it couldn't start: when it can't make its temporary directory or hash the working tree.

| Step | What it runs |
|---|---|
| python deps | `scripts/check_python_pins.py`: fails if a line of `backend/requirements-dev.txt`, or of the `requirements.txt` it includes, isn't blank, a comment, `-r <file>` or an exact `name==version` pin, or if the `.venv` (shared by every worktree) doesn't hold the pinned versions |
| backend tests | `pytest`: sign-in, Doctor Card privacy, Invitations and their email, migrations, and whether the models match them (`alembic check`) |
| frontend install | `npm ci`, only when `package-lock.json` is newer than the last install, as in a new worktree or after a pull that changed it |
| frontend lint | `npm run lint` |
| frontend build | `npm run build`, with placeholder `NEXT_PUBLIC_*` values when there's no `frontend/.env.local` |
| frontend types | `tsc --noEmit` |
| tree unchanged | fails if any file changed while the checks ran, since then no single version was checked |

Only the backend tests, from the repo root (a few seconds):

```bash
.venv/bin/python -m pytest
```

## CI

`.github/workflows/ci.yml` runs the same `scripts/verify.sh` on every pull request and every push to `main`. It runs on Ubuntu, with a Postgres 17 container in place of Homebrew's, and needs no secrets: `conftest.py` fills in placeholder Supabase, Resend and frontend settings, and verify.sh fills in placeholder `NEXT_PUBLIC_*` values for the build. Because CI runs verify.sh on Ubuntu, a change to it has to work with GNU tools as well as macOS's.

When verify.sh fails in CI, the job's last step prints its log, which has each failing check's full output.

## How the backend tests work

- **Database.** Each run drops the schemas, adds a one-table stand-in for Supabase's `auth.users`, and runs every migration, so tests always use the schema the migrations build. Each test runs in one transaction that's rolled back at the end. The routes still commit as usual, since each commit only releases a savepoint. Runs from different worktrees take turns on the database, and a run gives up after waiting 5 minutes.
- **Time.** All of a test's requests run inside that one transaction, so the database's `now()` stays the same for the whole test, and row locks never make a request wait. To test anything that depends on time passing, set the times yourself in SQL, as the expiry test does.
- **Sign-in.** Tokens are signed with a test key, and the app checks them with its real code. The only difference is that it fetches the test key's public half instead of Supabase's. `alice.headers` is a valid token, and `headers_for(alice, expires_in=-60)` changes one thing about it.
- **Email.** Nothing reaches Resend. `sent_emails` records every Invitation email, and `email_fails` makes sending fail. `test_email.py` checks the email itself: it calls the real `send_invitation_email`, and each test replaces `resend.Emails.send` to catch what it's handed.
- **People.** `make_person(email, member=, signed_in_before=, admin=, suspended=)` adds a person. `member` puts their email on the Allowlist, and `signed_in_before` gives them an `app_users` row.

To write a test, call routes through `client` and check what they saved through `db`. Call `db.expire_all()` before reading a row a request changed. Name each test as a sentence about what the app does.

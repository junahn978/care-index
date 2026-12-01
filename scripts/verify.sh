#!/usr/bin/env bash
# Runs every check this repo has, then writes what happened to .claude/verification/<tree>.log.
#
# <tree> is the hash of the working tree's content: tracked files as they are now, plus new files, minus ignored
# ones. Committing exactly this content gives the commit that same tree (git rev-parse HEAD^{tree}), so the log can
# be matched to what a PR contains, before or after it's committed. The log is written by this script, never by hand.
#
# Usage, from anywhere in the repo or one of its worktrees:
#   scripts/verify.sh
# Exits 0 when every check passed, 1 when any failed, 2 when it couldn't start. Every check runs even after one fails.
#
# Needs the local test database (see docs/testing.md): brew services start postgresql@17
# Written for macOS's bash 3.2, so no associative arrays or mapfile. CI (.github/workflows/ci.yml) runs it on Ubuntu, so
# it also sticks to options that GNU tools and macOS's share.
set -o pipefail

ROOT="$(git rev-parse --show-toplevel)" || exit 2
cd "$ROOT" || exit 2
# the main checkout, which holds .venv when this runs in a worktree
MAIN_ROOT="$(cd "$(git rev-parse --path-format=absolute --git-common-dir)/.." && pwd)"

# this run's scratch space: the index copy the hash uses, and each step's output. Made before anything else and
# removed on any exit, Ctrl-C included, so an interrupted run leaves nothing behind
WORK="$(mktemp -d "${TMPDIR:-/tmp}/verify.XXXXXX")" && [ -d "$WORK" ] || {
  echo "verify.sh: couldn't create a temporary directory" >&2
  exit 2
}
trap 'rm -rf "$WORK"' EXIT

# the tree a commit of everything here would have. Uses a copy of the index inside $WORK, so the real one is never
# touched. Fails, rather than printing some other tree, when git can't add every file (one it can't read, say)
working_tree_hash() {
  local index="$WORK/index" status
  cp "$(git rev-parse --git-path index)" "$index" 2>/dev/null
  GIT_INDEX_FILE="$index" git add -A >/dev/null && GIT_INDEX_FILE="$index" git write-tree
  status=$?
  rm -f "$index"
  return $status
}

TREE="$(working_tree_hash)"
if [ $? -ne 0 ] || [ -z "$TREE" ]; then
  echo "verify.sh: couldn't hash the working tree, so there's nothing to tie a log to" >&2
  exit 2
fi
LOG_DIR="$ROOT/.claude/verification"
LOG="$LOG_DIR/$TREE.log"
mkdir -p "$LOG_DIR"

STARTED="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
FAILED=0
SUMMARY=""

# run_step NAME COMMAND: runs COMMAND from the repo root, keeps its output, and records PASS or FAIL.
# A passing step keeps the last 15 lines of its output in the log, a failing one keeps all of it
run_step() {
  local name="$1" command="$2" output="$WORK/step.txt" start=$SECONDS code status seconds
  printf '%-16s ' "$name"
  (cd "$ROOT" && eval "$command") >"$output" 2>&1
  code=$?
  seconds=$((SECONDS - start))
  if [ "$code" -eq 0 ]; then status=PASS; else status=FAIL; FAILED=1; fi
  echo "$status (exit $code, ${seconds}s)"
  SUMMARY="$SUMMARY| $name | $status | $code | ${seconds}s |
"
  {
    echo "## $name: $status (exit $code, ${seconds}s)"
    echo
    echo "\$ $command"
    echo '```'
    if [ "$code" -eq 0 ]; then tail -n 15 "$output"; else cat "$output"; fi
    echo '```'
    echo
  } >>"$WORK/steps.md"
}

# --- backend ---------------------------------------------------------------------------------------------------------

PYTHON=""
for candidate in "$ROOT/.venv/bin/python" "$MAIN_ROOT/.venv/bin/python"; do
  if [ -x "$candidate" ]; then PYTHON="$candidate"; break; fi
done

if [ -n "$PYTHON" ]; then
  # the .venv can be shared with other worktrees, so it may not hold what this branch pins
  run_step "python deps" "'$PYTHON' scripts/check_python_pins.py backend/requirements-dev.txt"
  run_step "backend tests" "'$PYTHON' -m pytest"
else
  run_step "backend tests" "echo 'No .venv found here or in $MAIN_ROOT. Create it and run: .venv/bin/pip install -r backend/requirements-dev.txt'; false"
fi

# --- frontend --------------------------------------------------------------------------------------------------------

# npm rewrites node_modules/.package-lock.json after every install, so a package-lock.json newer than it (a pull or a
# checkout changed it) means node_modules may not match. -nt is also true when node_modules was never installed, as in
# a new worktree. npm ci installs exactly what package-lock.json says, from npm's cache when it can
if [ frontend/package-lock.json -nt frontend/node_modules/.package-lock.json ]; then
  run_step "frontend install" "cd frontend && npm ci --prefer-offline --no-audit --no-fund"
fi

# a worktree has no frontend/.env.local either. The build only needs these to be set, not to work, so they point at
# nothing real. Variables already set, and a .env.local, win over these
if [ ! -f frontend/.env.local ]; then
  export NEXT_PUBLIC_SUPABASE_URL="${NEXT_PUBLIC_SUPABASE_URL:-http://supabase.invalid}"
  export NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY="${NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY:-verify-placeholder}"
  export NEXT_PUBLIC_API_URL="${NEXT_PUBLIC_API_URL:-http://api.invalid}"
fi

run_step "frontend lint" "cd frontend && npm run lint"
run_step "frontend build" "cd frontend && npm run build"
# after the build, which generates the route types tsc reads. Called directly rather than through npx, which would
# download an unrelated package named tsc if TypeScript were missing
run_step "frontend types" "cd frontend && node_modules/.bin/tsc --noEmit"

# --- the tree didn't change under the checks --------------------------------------------------------------------------

# if a file changed while the checks ran, they didn't check one fixed version, so the log can't vouch for either
END_TREE="$(working_tree_hash)"
if [ -z "$END_TREE" ]; then
  run_step "tree unchanged" "echo 'Couldn'\''t hash the working tree after the checks, so whether it changed is unknown'; false"
elif [ "$END_TREE" = "$TREE" ]; then
  run_step "tree unchanged" "echo 'The working tree hashed to $TREE before and after the checks'"
else
  # both hashes are trees git has stored, so diffing them names exactly the files that changed
  run_step "tree unchanged" "echo 'Files changed while the checks ran (tree $TREE before, $END_TREE after):'; git diff --name-status $TREE $END_TREE; false"
fi

# --- the log ---------------------------------------------------------------------------------------------------------

if [ "$FAILED" -eq 0 ]; then RESULT=PASS; else RESULT=FAIL; fi
CHANGES="$(git status --short)"

{
  echo "# Verification log"
  echo
  echo "- Tree: \`$TREE\` (equals \`git rev-parse HEAD^{tree}\` once exactly this is committed)"
  echo "- HEAD: \`$(git rev-parse HEAD)\` on \`$(git rev-parse --abbrev-ref HEAD)\`"
  echo "- Started: $STARTED, finished: $(date -u +%Y-%m-%dT%H:%M:%SZ)"
  echo "- Written by scripts/verify.sh"
  echo
  echo "Uncommitted changes checked:"
  echo '```'
  echo "${CHANGES:-(none)}"
  echo '```'
  echo
  echo "| Step | Result | Exit | Time |"
  echo "|---|---|---|---|"
  printf '%s' "$SUMMARY"
  echo
  cat "$WORK/steps.md"
  echo "RESULT: $RESULT"
} >"$WORK/log.md"
mv "$WORK/log.md" "$LOG"

echo
echo "RESULT: $RESULT"
echo "Log: ${LOG#"$ROOT"/}"
[ "$RESULT" = PASS ]

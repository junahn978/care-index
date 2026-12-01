#!/usr/bin/env bash
# Claude Code PostToolUse hook for Edit | Write | MultiEdit.
#
# Reads the hook JSON payload from stdin, inspects tool_input.file_path, and runs a fast single-file check:
#   - frontend/**/*.{ts,tsx}  -> eslint on just that file
#   - backend/**/*.py         -> ruff check (if installed in .venv), otherwise python -m py_compile
#   - everything else         -> exits 0 silently
#
# Protocol:
#   - Pass / skipped -> exit 0 with no output (adds zero noise to Claude's context)
#   - Failure        -> write linter/syntax error to stderr and exit 2 so Claude sees it immediately on the same turn
#
# Written for macOS's bash 3.2.
set -u

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ROOT="${CLAUDE_PROJECT_DIR:-$(cd "$SCRIPT_DIR/.." && pwd)}"
ROOT="${ROOT%/}"

# Parse tool_input.file_path from stdin JSON (prefer jq for speed; fall back to python3)
PAYLOAD="$(cat)"
[ -n "$PAYLOAD" ] || exit 0

if command -v jq >/dev/null 2>&1; then
  FILE_PATH="$(printf '%s' "$PAYLOAD" | jq -r '.tool_input.file_path // empty' 2>/dev/null)" || exit 0
elif command -v python3 >/dev/null 2>&1; then
  FILE_PATH="$(printf '%s' "$PAYLOAD" | python3 -c 'import json, sys; print((json.load(sys.stdin).get("tool_input") or {}).get("file_path") or "")' 2>/dev/null)" || exit 0
else
  exit 0
fi

[ -n "$FILE_PATH" ] || exit 0

# Normalize to an absolute path and compute path relative to ROOT
case "$FILE_PATH" in
  /*) ABS_PATH="$FILE_PATH" ;;
  *)  ABS_PATH="$ROOT/$FILE_PATH" ;;
esac

[ -f "$ABS_PATH" ] || exit 0

REL_PATH="${ABS_PATH#"$ROOT"/}"
# File is outside this repo/worktree
[ "$REL_PATH" != "$ABS_PATH" ] || exit 0

# Locate the main checkout when running inside a git worktree (which shares .venv from the main repo)
find_main_root() {
  local common_dir gitdir
  if [ -f "$ROOT/.git" ]; then
    gitdir="$(sed -n 's/^gitdir: *//p' "$ROOT/.git" | head -n 1)"
    case "$gitdir" in
      */.git/worktrees/*)
        printf '%s\n' "${gitdir%/.git/worktrees/*}"
        return 0
        ;;
    esac
  fi
  if command -v git >/dev/null 2>&1; then
    common_dir="$(git -C "$ROOT" rev-parse --path-format=absolute --git-common-dir 2>/dev/null)" || return 1
    (cd "$common_dir/.." 2>/dev/null && pwd)
    return $?
  fi
  return 1
}

find_venv_bin() {
  local bin_name="$1" main_root
  if [ -x "$ROOT/.venv/bin/$bin_name" ]; then
    printf '%s\n' "$ROOT/.venv/bin/$bin_name"
    return 0
  fi
  main_root="$(find_main_root 2>/dev/null || true)"
  if [ -n "$main_root" ] && [ -x "$main_root/.venv/bin/$bin_name" ]; then
    printf '%s\n' "$main_root/.venv/bin/$bin_name"
    return 0
  fi
  return 1
}

case "$REL_PATH" in
  frontend/node_modules/*|frontend/.next/*|frontend/out/*|frontend/build/*|frontend/next-env.d.ts)
    exit 0
    ;;
  frontend/*.ts|frontend/*.tsx)
    ESLINT="$ROOT/frontend/node_modules/.bin/eslint"
    [ -x "$ESLINT" ] || exit 0
    FRONTEND_REL="${REL_PATH#frontend/}"
    OUTPUT="$(cd "$ROOT/frontend" && "$ESLINT" --no-warn-ignored "$FRONTEND_REL" 2>&1)"
    CODE=$?
    if [ "$CODE" -ne 0 ]; then
      printf 'ESLint failed for %s:\n%s\n' "$REL_PATH" "$OUTPUT" >&2
      exit 2
    fi
    exit 0
    ;;
  backend/.venv/*|backend/__pycache__/*|*/__pycache__/*)
    exit 0
    ;;
  backend/*.py)
    RUFF="$(find_venv_bin ruff || true)"
    if [ -n "$RUFF" ]; then
      OUTPUT="$("$RUFF" check "$ABS_PATH" 2>&1)"
      CODE=$?
      if [ "$CODE" -ne 0 ]; then
        printf 'ruff failed for %s:\n%s\n' "$REL_PATH" "$OUTPUT" >&2
        exit 2
      fi
      exit 0
    fi

    PYTHON="$(find_venv_bin python || true)"
    [ -n "$PYTHON" ] || exit 0
    OUTPUT="$("$PYTHON" -m py_compile "$ABS_PATH" 2>&1)"
    CODE=$?
    if [ "$CODE" -ne 0 ]; then
      printf 'Python syntax check failed for %s:\n%s\n' "$REL_PATH" "$OUTPUT" >&2
      exit 2
    fi
    exit 0
    ;;
  *)
    exit 0
    ;;
esac

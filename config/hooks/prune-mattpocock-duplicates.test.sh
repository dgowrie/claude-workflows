#!/usr/bin/env bash
# Regression tests for prune-mattpocock-duplicates.sh. Builds a fake plugin
# cache under a throwaway HOME, runs the hook, and asserts which skill folders
# survive. Run: bash <this file>.
set -uo pipefail

HOOK="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/prune-mattpocock-duplicates.sh"
[ -x "$HOOK" ] || { echo "ERROR: hook not found or not executable: $HOOK" >&2; exit 1; }

# The hook deletes under $HOME, so it only ever runs against throwaway HOMEs;
# the real plugin cache is never touched.
fake_home=$(mktemp -d "${TMPDIR:-/tmp}/prune-hook-test.XXXXXX") || exit 1
empty_home=$(mktemp -d "${TMPDIR:-/tmp}/prune-hook-test.XXXXXX") || exit 1
trap 'rm -rf "$fake_home" "$empty_home"' EXIT
plugin_root="$fake_home/.claude/plugins/cache/claude-plugins-official/mattpocock-skills"
pass=0; fail=0

report() { # name ok(0|1) detail
  if [ "$2" -eq 0 ]; then
    printf 'PASS  %-52s (%s)\n' "$1" "$3"; pass=$((pass+1))
  else
    printf 'FAIL  %-52s (%s)\n' "$1" "$3"; fail=$((fail+1))
  fi
}

add_skill() { # version category name
  mkdir -p "$plugin_root/$1/skills/$2/$3"
  printf -- '---\nname: %s\n---\n' "$3" > "$plugin_root/$1/skills/$2/$3/SKILL.md"
}

run_hook() { # name home
  local status
  HOME="$2" "$HOOK"
  status=$?
  [ "$status" -eq 0 ]
  report "$1" $? "exit $status"
}

expect() { # name want(gone|kept) path
  local got=kept
  [ -e "$3" ] || got=gone
  [ "$got" = "$2" ]
  report "$1" $? "want $2, got $got"
}

# Two version dirs, because a plugin update leaves the old checkout beside the
# new one and both must be pruned.
for version in 1.2.3 1.3.1; do
  add_skill "$version" engineering tdd
  add_skill "$version" engineering pr
  add_skill "$version" engineering code-review
  add_skill "$version" engineering research
  add_skill "$version" engineering pr-review
done

run_hook "Hook exits 0" "$fake_home"

for version in 1.2.3 1.3.1; do
  skills="$plugin_root/$version/skills/engineering"
  expect "$version: duplicate (tdd) pruned"             gone "$skills/tdd"
  expect "$version: switched-off skill (pr) pruned"     gone "$skills/pr"
  expect "$version: switched-off (code-review) pruned"  gone "$skills/code-review"
  expect "$version: unlisted skill (research) kept"     kept "$skills/research"
  # Matching is on the whole folder name, so a prefix of a listed name is safe.
  expect "$version: prefix match (pr-review) kept"      kept "$skills/pr-review"
done

# No plugin installed: nothing to prune, and the session must still start.
run_hook "No plugin cache exits 0" "$empty_home"

echo "-----"
echo "pass=$pass fail=$fail"
[ "$fail" -eq 0 ]

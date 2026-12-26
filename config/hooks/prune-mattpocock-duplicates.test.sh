#!/usr/bin/env bash
# Regression tests for prune-mattpocock-duplicates.sh. Builds a fake plugin
# cache under a throwaway HOME, runs the hook, and asserts which skill folders
# survive. Run: bash <this file>.
set -uo pipefail

HOOK="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/prune-mattpocock-duplicates.sh"
[ -x "$HOOK" ] || { echo "ERROR: hook not found or not executable: $HOOK" >&2; exit 1; }

# The hook deletes under $HOME, so it only ever runs against throwaway HOMEs;
# the real plugin cache is never touched. The brackets in the name put a glob
# character in HOME, which the hook must treat as a literal path.
fake_home=$(mktemp -d "${TMPDIR:-/tmp}/prune-hook-test[1].XXXXXX") || exit 1
# Armed before the second mktemp so a failure there still cleans up the first;
# ${empty_home:-} keeps set -u from aborting the trap while it is unset.
trap 'rm -rf "$fake_home" "${empty_home:-}"' EXIT
empty_home=$(mktemp -d "${TMPDIR:-/tmp}/prune-hook-test.XXXXXX") || exit 1
marketplace="$fake_home/.claude/plugins/cache/claude-plugins-official"
plugin_root="$marketplace/mattpocock-skills"
# The hook runs from here, so a path fragment that escapes the cache as a
# relative path lands somewhere the test can check.
work_dir="$fake_home/cwd"
mkdir -p "$work_dir/pr"
pass=0; fail=0

report() { # name ok(0|1) detail
  if [ "$2" -eq 0 ]; then
    printf 'PASS  %-52s (%s)\n' "$1" "$3"; pass=$((pass+1))
  else
    printf 'FAIL  %-52s (%s)\n' "$1" "$3"; fail=$((fail+1))
  fi
}

add_skill() { # skills-dir category/name[/...]
  mkdir -p "$1/$2"
  printf -- '---\nname: %s\n---\n' "${2##*/}" > "$1/$2/SKILL.md"
}

run_hook() { # name home
  local status
  (cd "$work_dir" && HOME="$2" "$HOOK")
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

# Every name the hook prunes, each under its upstream category. Written from
# the upstream repo rather than copied from the hook's list, so a typo in the
# list fails here instead of silently pruning nothing.
pruned_skills="
  engineering/codebase-design
  engineering/domain-modeling
  engineering/prototype
  engineering/tdd
  productivity/grilling
  productivity/writing-for-agents
  engineering/pr
  engineering/code-review
"
# Folders that must survive. Matching is on the whole folder name at the
# skill's own depth, so neither a longer name that starts with a listed one
# (pr-review), nor one that ends with it (setup-pr), nor a listed name nested
# inside a kept skill (research/pr) is pruned.
kept_skills="
  engineering/research
  engineering/pr-review
  engineering/setup-pr
  engineering/research/pr
"

# Two version dirs, because a plugin update leaves the old checkout beside the
# new one and both must be pruned.
for version in 1.2.3 1.3.1; do
  for skill in $pruned_skills $kept_skills; do
    add_skill "$plugin_root/$version/skills" "$skill"
  done
done
# Another plugin in the same marketplace with a same-named skill: pruning must
# stay inside mattpocock-skills.
sibling_skills="$marketplace/other-plugin/1.0.0/skills"
add_skill "$sibling_skills" engineering/tdd
# A version folder symlinked out of the cache: the hook must not follow it.
outside_skills="$fake_home/outside/skills"
add_skill "$outside_skills" engineering/tdd
ln -s "$fake_home/outside" "$plugin_root/9.9.9"
# A listed name four levels down but not under a version folder: only the
# anchored pattern tells it apart from <version>/skills/<category>/<name>.
add_skill "$plugin_root/skills" engineering/research/pr
# A category folder whose name holds a newline. Read line by line, find's
# output splits into "<root>/9.0.0/skills/x" and a relative "./pr/SKILL.md",
# so the hook would delete the version's whole skills folder and the pr
# folder in its working directory.
newline_skills="$plugin_root/9.0.0/skills"
add_skill "$newline_skills" "x
./pr"
add_skill "$newline_skills" engineering/research

run_hook "Hook exits 0" "$fake_home"

for version in 1.2.3 1.3.1; do
  skills="$plugin_root/$version/skills"
  for skill in $pruned_skills; do
    expect "$version: $skill pruned" gone "$skills/$skill"
  done
  for skill in $kept_skills; do
    expect "$version: $skill kept" kept "$skills/$skill"
  done
done
expect "other-plugin: engineering/tdd kept" kept "$sibling_skills/engineering/tdd"
expect "symlinked version dir: target kept" kept "$outside_skills/engineering/tdd"
expect "unversioned skills/engineering/research/pr kept" kept "$plugin_root/skills/engineering/research/pr"
expect "newline category: its own pr pruned" gone "$newline_skills/x
./pr"
expect "newline category: sibling research kept" kept "$newline_skills/engineering/research"
expect "newline category: cwd pr kept" kept "$work_dir/pr"

# No plugin installed: nothing to prune, and the session must still start.
run_hook "No plugin cache exits 0" "$empty_home"

echo "-----"
echo "pass=$pass fail=$fail"
[ "$fail" -eq 0 ]

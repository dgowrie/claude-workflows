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
# The hook starts from here, so a path fragment resolved against its starting
# directory lands somewhere the test can check.
work_dir="$fake_home/cwd"
mkdir -p "$work_dir"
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
# (tdd-extended), nor one that ends with it (pre-tdd), nor a listed name nested
# inside a kept skill (research/tdd) is pruned. These structural guards use
# tdd, a duplicate of a personal skill, rather than pr or code-review, which
# may be un-pruned later and would leave the guards testing nothing.
kept_skills="
  engineering/research
  engineering/tdd-extended
  engineering/pre-tdd
  engineering/research/tdd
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
add_skill "$plugin_root/skills" engineering/research/tdd
# A category folder named "x<newline>..". Read line by line, find's output
# splits into fragments, one of them "../tdd/SKILL.md"; depending on how a hook
# builds the rm path, that resolves outside the cache (to the marketplace
# folder, or next to the starting directory) or takes a whole skills folder.
newline_skills="$plugin_root/9.0.0/skills"
add_skill "$newline_skills" "x
../tdd"
add_skill "$newline_skills" engineering/research
mkdir -p "$marketplace/tdd" "$work_dir/../tdd"
# A version folder named "\.\.". Read without -r, its path becomes
# "./../skills/...", which resolves to the marketplace folder.
backslash_skills="$plugin_root/\\.\\./skills"
add_skill "$backslash_skills" engineering/tdd
add_skill "$marketplace/skills" engineering/tdd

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
expect "unversioned skills/engineering/research/tdd kept" kept "$plugin_root/skills/engineering/research/tdd"
expect "newline category: its own tdd pruned" gone "$newline_skills/x
../tdd"
expect "newline category: sibling research kept" kept "$newline_skills/engineering/research"
expect "newline category: marketplace tdd kept" kept "$marketplace/tdd"
expect "newline category: tdd beside start dir kept" kept "$work_dir/../tdd"
expect "backslash version: its own tdd pruned" gone "$backslash_skills/engineering/tdd"
expect "backslash version: marketplace tdd kept" kept "$marketplace/skills/engineering/tdd"

# A HOME reached through a symlink and then "..". Opening x/link/../h
# resolves it physically, to real/h; a logical cd folds it to x/h instead.
# The hook prunes the physical tree. Only that tree has grilling, so a hook
# that lists one tree and deletes in the other misses it.
dotdot="$fake_home/dotdot"
mkdir -p "$dotdot/real/sub" "$dotdot/x"
ln -s "$dotdot/real/sub" "$dotdot/x/link"
cache_suffix=".claude/plugins/cache/claude-plugins-official/mattpocock-skills/1.0.0/skills"
physical_skills="$dotdot/real/h/$cache_suffix"
logical_skills="$dotdot/x/h/$cache_suffix"
add_skill "$physical_skills" engineering/tdd
add_skill "$physical_skills" productivity/grilling
add_skill "$logical_skills" engineering/tdd

run_hook "HOME through link/.. exits 0" "$dotdot/x/link/../h"

expect "HOME through link/..: physical tdd pruned" gone "$physical_skills/engineering/tdd"
expect "HOME through link/..: physical grilling pruned" gone "$physical_skills/productivity/grilling"
expect "HOME through link/..: logical tdd kept" kept "$logical_skills/engineering/tdd"

# No plugin installed: nothing to prune, and the session must still start.
run_hook "No plugin cache exits 0" "$empty_home"

echo "-----"
echo "pass=$pass fail=$fail"
[ "$fail" -eq 0 ]

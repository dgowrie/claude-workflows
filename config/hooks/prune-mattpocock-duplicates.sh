#!/usr/bin/env bash
#
# Prune Matt Pocock plugin skills that duplicate my own customized personal
# skills, so Claude only ever sees my versions, plus any bundle skill I have
# switched off outright.
#
# wiring: personal
#   A machine-local SessionStart hook; it lives only in the private
#   ~/.claude/settings.json, never the tracked template. validate-hook-wiring.sh
#   skips hooks carrying this marker.
#
# Why this exists:
#   The mattpocock-skills Claude Code plugin ships its skills as one bundle
#   (installed for the `teach` skill, kept current via the plugin's auto-update).
#   Several bundle skills share a name with my personal ~/.claude/skills copies.
#   Slash invocation already favors mine (the plugin's are namespaced
#   /mattpocock-skills:<name>), but for the ones that auto-fire, the plugin's
#   description also loads and competes with mine on model-invocation.
#
#   skillOverrides cannot silence a plugin skill (verified: a namespaced key is
#   ignored, a bare key disables MY copy instead). Deleting the plugin's skill
#   folder from the cache does work and survives a session, but a plugin update
#   re-checkouts a fresh copy into a new version directory, bringing the
#   duplicates back. This SessionStart hook re-prunes them every session, so the
#   removal is durable and self-healing after updates.
#
# Scope: the duplicates that auto-fire (and thus actually compete), plus bundle
# skills switched off outright. The other name collisions in the bundle are
# disable-model-invocation, so they never auto-fire and cost nothing; they are
# left in place. A bundle skill with no personal copy has no gentler off switch
# either: skillOverrides ignores plugin skills (see above), so pruning is the
# only per-skill switch short of disabling the whole plugin.
#
# Source of truth: claude-workflows/config/hooks/. Reached via a symlink in
# ~/.claude/hooks/. If Matt renames or moves one of these skills upstream, its
# plugin copy will reappear (name no longer matches); update the list below.

set -uo pipefail

plugin_root="${HOME}/.claude/plugins/cache/claude-plugins-official/mattpocock-skills"
[ -d "$plugin_root" ] || exit 0

# Plugin skills to prune. All auto-fire (no disable-model-invocation).
pruned=(
  # Duplicates of my personal skills.
  codebase-design
  domain-modeling
  grilling
  prototype
  tdd
  writing-for-agents

  # No personal counterpart; switched off pending re-assessment. Removing a
  # line only stops the pruning: the deleted folder returns when the plugin
  # next re-materializes (an update, or a reinstall via /plugin).
  # TODO: re-assess whether to keep these switched off (#159)
  pr           # "Use when writing a PR body." Overrides each repo's own PR conventions.
  code-review  # Competes with the built-in /code-review and my /pr-review.
)

# The cache layout is <version>/skills/<category>/<name>/SKILL.md.
#
# - The hook cd's into plugin_root once and works on relative paths from
#   there. -path reads its argument as a glob, so a HOME containing [ or \ in
#   the pattern would match nothing. And find and rm then see the same tree:
#   with a HOME like x/link/../h, a logical cd folds it to x/h while rm on
#   the full path resolves it physically, so one tree was listed and the
#   other deleted in. cd -P uses the physical tree, the one the path opens.
# - In -path a * also matches "/", so the pattern is anchored at ./ and the
#   depth pinned to 5: each * is then exactly one path component, and a listed
#   name nested inside a kept skill (research/pr/SKILL.md) is left alone.
# - -print0 with read -d '', so a folder name holding a newline cannot split
#   into fragments that rm -rf would resolve elsewhere.
# - find rather than a shell glob, because find does not follow a symlinked
#   version folder out of the cache. A symlinked plugin_root itself is
#   followed by the cd, which prunes the same folders inside its target.
# - read -r, so a backslash in a name (a version folder named \.\.) is not
#   unescaped into a different path.
#
# If upstream changes the layout depth, nothing is pruned and the skills
# reappear, as with a rename.
cd -P "$plugin_root" || exit 0
for name in "${pruned[@]}"; do
  while IFS= read -r -d '' skill_md; do
    rm -rf "${skill_md%/SKILL.md}"
  done < <(find . -mindepth 5 -maxdepth 5 -type f \
             -path "./*/skills/*/${name}/SKILL.md" -print0 2>/dev/null)
done

exit 0

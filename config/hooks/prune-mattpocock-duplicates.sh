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
#   The mattpocock-skills Claude Code plugin ships ~25 skills as one bundle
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
# Scope: only the duplicates that auto-fire (and thus actually compete). The
# other name collisions in the bundle are disable-model-invocation, so they
# never auto-fire and cost nothing; they are left in place. The same reasoning
# rules out a gentler off switch for a bundle skill with no personal copy: the
# only per-skill toggle, skillOverrides, ignores plugin skills, so pruning is
# the way to switch one off without disabling the whole plugin.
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

for name in "${pruned[@]}"; do
  while IFS= read -r skill_md; do
    rm -rf "$(dirname "$skill_md")"
  done < <(find "$plugin_root" -type f -path "*/skills/*/${name}/SKILL.md" 2>/dev/null)
done

exit 0

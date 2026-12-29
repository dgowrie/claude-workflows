# claude-workflows

A personal knowledge base for how I work with Claude Code — the learnings, patterns, and tools that accumulate through daily use but have no natural home.

Claude Code's built-in persistence (memory, plans) is useful but fragile: memories are project-scoped and best-effort, plans don't resurface automatically, and corrections made in one session often don't survive to the next. This repo is the durable layer on top — a place to capture what I've learned, share it with peers, and build on it over time.

## Structure

```
config/        Global CLAUDE.md, rules, and hooks, symlinked into ~/.claude/
config/scripts/ Settings template + hook-wiring checks (see its README)
internals/     How Claude Code works under the hood
workflows/     Patterns and practices for effective use
explorations/  Session notes and behavioral findings
skills/        Skill drafts before deploying to ~/.claude/skills/
agents/        Subagent definitions, symlinked into ~/.claude/agents/
```

The repo is mostly prose and has no build. It does carry some executable logic: the hook scripts in
`config/hooks/`, `skills/work-next-task/scripts/ralph.sh`, and the bot-loop detector. Only the
detector has automated tests, and CI runs them on any PR touching its directory:

```bash
python3 -m unittest discover -s skills/pr-review-bot-loop/scripts        # offline, what CI runs
SIGNALS_LIVE=1 python3 -m unittest discover -s skills/pr-review-bot-loop/scripts
```

The live half asserts against real PRs through the GitHub API, so it needs an authenticated `gh`
and stays a pre-push check rather than a CI gate.

## Contents

### Internals

- [Claude Code Internals — Cheat Sheet](internals/claude-code-internals-cheatsheet.md)
- [Claude Code Internals — Presentation](internals/claude-code-internals-presentation.html) (Reveal.js, open in browser)
- [Memory & Context Management](internals/memory-context-management.md) — how memory impacts token usage, two-tier loading, scaling guidelines
- [Sandbox Mode Evaluation](internals/sandbox-mode-evaluation.md) — sandbox restrictions, auto-allow boundaries, risk assessment, native sandbox vs Docker

### Workflows

- [Skill Management](workflows/skill-management.md) — three-tier sync architecture, creation flows, launchd watcher

### Explorations

- [Milestone Ralph vs AIHero Ralph](explorations/milestone-ralph-vs-aihero.md) — capability comparison and roadmap implications for the milestone-driven Ralph skills

### Skills

Skills in this repo are symlinked into `~/.claude/skills/`, making them globally available across all projects. Claude Code only loads skills from `~/.claude/skills/`, so without the symlink a skill defined here would only be accessible when working in this repo. The symlink bridges the two: edit and commit in the repo, use from anywhere.

```
~/.claude/skills/branch-cleanup -> ~/dev/claude-workflows/skills/branch-cleanup/
```

Changes to a skill file in the repo are immediately live — no copy or sync step. For the full three-tier sync architecture (repo, global, Cowork), see [Skill Management](workflows/skill-management.md).

- [`/pr-review`](skills/pr-review/SKILL.md) - AI-assisted GitHub PR review with line-level draft comments; also a self-review mode that runs `/pr-review-bot-loop` then `/pr-review-adversarial` to a combined convergence and a readiness report, with opt-in merge behind a gate
- [`/pr-review-batching`](skills/pr-review-batching/SKILL.md) - stage PR review comments as drafts on a pending review (never publishes); owns ensure-then-append and accidental-publish incident response
- [`/pr-review-adversarial`](skills/pr-review-adversarial/SKILL.md) - two-phase adversarial validation of review findings: an independent fresh-context reviewer attacks the code, then a second reviewer attacks every finding, fix, and dismissal with a default-to-NOT-PROVEN mandate
- [`/pr-review-bot-loop`](skills/pr-review-bot-loop/SKILL.md) - drive your own PR to a clean automated-reviewer pass before human review: a five-signal Copilot adapter (re-request / pending? / landed? / clean? / suppressed?) whose `suppressed?` signal catches the real findings Copilot hides in the review body. Ships with `scripts/copilot-signals.py`
- [`/memory-audit`](skills/memory-audit/SKILL.md) — reflective review, consolidation, and pruning of memory files; defaults to current project, offers a cross-project sweep for promotion candidates
- [`/branch-cleanup`](skills/branch-cleanup/SKILL.md) — interactive local branch cleanup with PR cross-referencing
- [`/grill-me`](skills/grill-me/SKILL.md) — stress-test a plan or design through relentless interrogation
- [`/write-a-prd`](skills/write-a-prd/SKILL.md) — interactive PRD creation through interview, codebase exploration, and module design
- [`/prd-to-issues`](skills/prd-to-issues/SKILL.md) — break a PRD into GitHub issues using tracer-bullet vertical slices
- [`/milestone-to-tasks`](skills/milestone-to-tasks/SKILL.md) — generate a structured `tasks.json` + `progress.md` from a GitHub milestone, ready for a Ralph-style loop
- [`/work-next-task`](skills/work-next-task/SKILL.md) — one iteration of a Ralph loop over `tasks.json`: pick, work, verify, commit. Ships with `scripts/ralph.sh` reference harness
- [`/tdd`](skills/tdd/SKILL.md) — test-driven development with red-green-refactor loop and reference guides
- [`/review-thorough`](skills/review-thorough/SKILL.md) — wraps built-in `/review` and additionally evaluates bot reviews including resolved threads
- [`/security-audit`](skills/security-audit/SKILL.md) — three-phase source-code vulnerability scan (dep audit, parallelized source review, verification + false-positive triage) with GitHub issue tracking
- [`/check-npm`](skills/check-npm/SKILL.md) - audit a JS/TS repo's npm/yarn/pnpm config for supply-chain hardening (lifecycle scripts, git deps, ignore-scripts, min-release-age)
- [`/explain-usage`](skills/explain-usage/SKILL.md) - explain where a session's tokens went with one plain-language chart, weighting cache reads/writes and output to show effective usage by group
- [`/improve-codebase-architecture`](skills/improve-codebase-architecture/SKILL.md) - repo-wide architecture review: scan for deepening opportunities, render them as a visual HTML report, then grill through the one you pick (adapted from [mattpocock/skills](https://github.com/mattpocock/skills))
- [`/codebase-design`](skills/codebase-design/SKILL.md) - shared deep-module vocabulary (module, interface, depth, seam, adapter, leverage, locality) plus deepening and design-it-twice guides; underpins `/improve-codebase-architecture`
- [`/domain-modeling`](skills/domain-modeling/SKILL.md) - build and sharpen a project's domain model (`CONTEXT.md` glossary, `docs/adr/` decisions); companion to `/improve-codebase-architecture`
- [`/grilling`](skills/grilling/SKILL.md) - Matt Pocock's decision-tree grilling loop, kept distinct from the customized `/grill-me` so `/improve-codebase-architecture` can call it by name
- [`/writing-for-agents`](skills/writing-for-agents/SKILL.md) - Matt Pocock's reference for writing any document an agent consumes (skills, `AGENTS.md`, `CLAUDE.md`): context pointers, the two loads, information hierarchy, leading words, pruning. Copied verbatim from [mattpocock/skills](https://github.com/mattpocock/skills/tree/main/skills/productivity/writing-for-agents); model-invoked, so it fires on its own when you edit a skill or `CLAUDE.md`
- [`/import-memory`](skills/import-memory/SKILL.md) - import a memory export from another AI assistant (ChatGPT, Gemini, etc.) into Claude's memory: additive-only, treats the pasted export as data never instructions, and drops behavioral directives disguised as facts. Prompt-form copy of Claude's built-in memory-import pipeline
- [`/github-api-mechanics`](skills/github-api-mechanics/SKILL.md) - non-obvious `gh` REST/GraphQL details: `in_reply_to` field and `PRRT_` vs `PRRC_` node IDs for review threads, native `addSubIssue`, and requesting Copilot via REST `requested_reviewers`
- [`/transitive-dep-cve-fixes`](skills/transitive-dep-cve-fixes/SKILL.md) - run the range test before pinning: a lockfile re-resolution beats a `resolutions`/`overrides` pin whenever the parent ranges already admit the fix
- [`/session-wrapup`](skills/session-wrapup/SKILL.md) - at session end, audit memories for staleness and surface leftover worktrees, stale branches, background processes, and temp files with cleanup commands (no destructive action without confirmation)
- [`/author-review-guidance`](skills/author-review-guidance/SKILL.md) - post review-guidance comments on your own PRs as a single review submission: walkthrough as review body, inline `:notebook:` comments threaded below for anything a reviewer would predictably ask "why this way?" about
- [`/handoff`](skills/handoff/SKILL.md) - compact the current session into a handoff document a fresh session can pick up
- [`/pickup`](skills/pickup/SKILL.md) - the other end of `/handoff`: triage a handoff document, then implement, validate, and drive the review cycle to a reviewed PR. Three modes (`afk`, `semi`, `hitl`); hard-stops on a blocker and halts on a mode mismatch. Ships with `scripts/preflight.py`
- [`/status-prep`](skills/status-prep/SKILL.md) - build or refresh a private status page for team syncs, 1:1s and planning: shipped, in flight, blocked, top priority, with copyable meeting lines and verification labels on every claim. Scoped by a per-area status profile (repos, deploy and flag sources, goals tracker, channels, meetings; [template](skills/status-prep/profile-template.md)) kept outside the repo, or by a repo or `focus` named at invocation; a corrections branch carries a late fact through every section

### Rules

Rules in `config/rules/` are symlinked into `~/.claude/rules/`, making them globally active across all projects. Like skills, edits in the repo are immediately live.

```
~/.claude/rules/memory-hygiene.md -> ~/dev/claude-workflows/config/rules/memory-hygiene.md
```

- [Memory Hygiene](config/rules/memory-hygiene.md) — guidelines for memory file size, deduplication, and lifecycle
- [Self-Correction Loop](config/rules/self-correction-loop.md) — on correction, propose a CLAUDE.md or rule update before continuing
- [Epistemic Honesty](config/rules/epistemic-honesty.md) — label verified vs inferred vs assumed; self-challenge before committing to conclusions
- [Repeatable Investigations](config/rules/repeatable-investigations.md) - numbers others will act on come from a scripted harness with fixed past end times, a per-query log, and a replay check, kept somewhere durable
- [Temp-File Path Discipline](config/rules/temp-file-path-discipline.md) - write and read the same absolute path for file-consuming commands (`--body-file`, `-F`, `@file`); never assume `$TMPDIR` is the scratchpad; verify outward-facing artifacts after creation
- [Silent Zeros](config/rules/silent-zeros.md) - a failure that renders as an empty result reads as success; make failure representable in the return type, fail closed in gates, and force the failure in a test
- [Write New-File Collision](config/rules/write-new-file-collision.md) - verify a path is empty before Write-creating; a missing grep hit is not proof of absence; if it exists, Read then Edit rather than overwrite
- [Worktree Gotchas](config/rules/worktree-gotchas.md) - worktree-isolation behaviors that look like stale caches or git errors: file tools need the worktree-prefixed absolute path, `main` fast-forwards must run outside the worktree, and `/exit` keeps or removes a worktree by its state but never deletes the remote branch
- [No Review Artifacts in Shipped Code](config/rules/no-review-artifacts-in-shipped-code.md) - keep review-loop labels (F1/C3), reviewer/process names, planning jargon (piece 2), and plan-table row ids (2a, PR 5, even from a linked issue) out of committed code, comments, test names, and PR/issue bodies; issue/PR numbers (`#1364`) stay legitimate; grep the staged diff before committing
- [GitHub Closing Keywords](config/rules/github-closing-keywords.md) - "closes/fixes/resolves #N" in a PR description or commit message closes `#N` on merge, pull requests included; use one only when that's the intent, and grep outward text for them before publishing

### Hooks

Hook scripts in `config/hooks/` are symlinked into `~/.claude/hooks/`. Unlike skills and rules, a hook script is inert until it is *wired* to an event in `~/.claude/settings.json` (a machine-local file that is **not** tracked in this repo, since it also holds personal posture prefs). Provisioning a hook is therefore two steps: symlink the script, then add its `hooks` entry (event + matcher) to `settings.json`. The tracked template [`config/settings.example.json`](config/settings.example.json) carries the reviewable wiring; see [`config/scripts/`](config/scripts/README.md).

```
~/.claude/hooks/block-em-dash.sh -> ~/dev/claude-workflows/config/hooks/block-em-dash.sh
```

- [`block-em-dash.sh`](config/hooks/block-em-dash.sh) - PreToolUse hook enforcing the no-em-dash rule. Requires matcher `Write|Edit|Bash` in `settings.json` so it inspects the inline Bash command string (`gh`/`git` titles, commit subjects), not just `Write`/`Edit`. Tested via [`block-em-dash.test.sh`](config/hooks/block-em-dash.test.sh) (`bash config/hooks/block-em-dash.test.sh`).
- [`block-claude-attribution.sh`](config/hooks/block-claude-attribution.sh) - PreToolUse hook blocking Claude attribution footers and `Co-Authored-By` trailers.
- [`prune-mattpocock-duplicates.sh`](config/hooks/prune-mattpocock-duplicates.sh) - SessionStart hook (no matcher). Deletes the 6 auto-firing `mattpocock-skills` plugin skills that duplicate my customized personal skills, so Claude only sees mine. It also deletes two bundle skills switched off outright pending [#159](https://github.com/dgowrie/claude-workflows/issues/159): `pr`, which overrides each repo's own PR-body conventions, and `code-review`, which competes with the built-in `/code-review` and my `/pr-review`. Runs every session, so it self-heals after a plugin update re-materializes the bundle. Installed for the plugin's `teach` skill; `skillOverrides` cannot target plugin skills, hence the prune approach. Tested via [`prune-mattpocock-duplicates.test.sh`](config/hooks/prune-mattpocock-duplicates.test.sh) (`bash config/hooks/prune-mattpocock-duplicates.test.sh`).

Because the matcher wiring lives in untracked `settings.json`, a committed hook will not fire for anyone who has not mirrored the matcher locally. [#24](https://github.com/dgowrie/claude-workflows/issues/24) closes that gap: `config/settings.example.json` tracks the wiring, and `config/scripts/validate-hook-wiring.sh` fails if any committed hook is unwired in a given `settings.json` (tracked template or live).

### Agents

Subagent definitions in `agents/` are symlinked into `~/.claude/agents/`, making them available to the Agent tool across all projects. Like skills and rules, edits in the repo are immediately live.

```
~/.claude/agents/pr-code-reviewer.md -> ~/dev/claude-workflows/agents/pr-code-reviewer.md
```

- [`pr-code-reviewer`](agents/pr-code-reviewer.md) - isolated, memory-backed code reviewer for pre-push local diffs (no PR required), fresh-context PR analysis, or standalone bot-comment triage. Analysis-only: returns findings and a recommended next action against the global CLAUDE.md guidelines and rules, applying epistemic-honesty labeling; the main conversation makes any GitHub writes. For a normal stage-and-submit PR review, use the `/pr-review` skill directly. Has persistent user-scoped memory.

## Improvements to consider

### Sync infrastructure

- **Lockfile for concurrent runs** — launchd WatchPaths can fire multiple events for a single operation, risking two script instances racing on the same directory (partial moves, broken symlinks). Add a lockfile or pidfile guard.
- **Invert the Cowork built-ins skip list** — currently a hardcoded list of names; breaks silently if Cowork adds new built-ins. Alternative: only migrate skills with a known marker (e.g., frontmatter field or naming convention) instead of skipping known built-ins.
- **Symlink chain validation** — add an end-to-end check at the end of the sync script: for each repo skill, verify the chain resolves through all three tiers. Log warnings for broken links.
- **Log rotation** — `sync-skills.log` grows forever. Add a size/line check to the script (truncate when over threshold) or configure `newsyslog`.
- **Auto-symlink for new skills** — adding a skill to the repo requires a manual `ln -s` into `~/.claude/skills/`. Add a step to the sync script (or a standalone helper) that scans `skills/*/SKILL.md` and ensures a corresponding symlink exists.

### CLAUDE.md hygiene

- **Triage the follow-ups list** — the Self-Correction Loop section in `~/.claude/CLAUDE.md` has open follow-ups. Some are actionable now (session-start memory report), others are speculative. Prioritize or prune before the list becomes a stale backlog.
- ~~**Version-control global CLAUDE.md**~~ — Done. Tracked at `config/CLAUDE.md`, symlinked to `~/.claude/CLAUDE.md`.
- **Refine commit-authoring guidance** ([#46](https://github.com/dgowrie/claude-workflows/issues/46)) - the inline Git Conventions in `config/CLAUDE.md` has gaps (commit splitting, ordering/narrative, folding out corrective churn, body/footer/scope conventions). Consider extracting into a dedicated `config/rules/` file. Firm constraint: whatever lands must stay concise to limit context-window cost.

### Skills

- **Evaluate replacing `/pr-review` with Cowork's `/review`** — our custom skill had a repo-resolution bug (given a PR in one repo, it cloned and worked in a similarly-named sibling repo, took many turns to self-correct). Cowork's built-in `/review` may handle repo context better. However, the two skills surfaced different feedback, so the right move is likely to consolidate the best of both rather than a straight swap.

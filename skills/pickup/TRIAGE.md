# Triage reference

The reference half of [`/pickup`](SKILL.md): how to classify what a handoff document leaves open, and the shape of every artifact a run produces. `SKILL.md` holds the steps.

Triage is the only gate protecting an unattended run. Everything downstream inherits its verdict, so it is graded on being exhaustive rather than on being fast: every acceptance criterion carries a verification method, and every open question carries a class.

## Classifying an open question

Classify the handoff's task itself first: a task that is a security fix, or an irreversible or outward-facing change, is a hard blocker whether or not any open question names it. Then each open question lands in exactly one class. Work down the list and stop at the first match.

### Hard blockers

Stop the run. These hold in every mode, and `--force` does not reach them.

| Blocker | What it looks like |
| --- | --- |
| Unreadable input | The handoff document, or an issue, PR, or file it depends on, cannot be read. |
| Contradiction | The handoff document and its linked issue disagree about an acceptance criterion. |
| Irreversible or outward-facing | Schema or data migration, public API or contract change, repo visibility, credentials, auth, anything published to an external service beyond the run's own pull request. |
| Security fix | The task is a fix for a vulnerability. A pull request on a public repository discloses it before a human has decided to, and disclosure cannot be undone. |
| Expensive to reverse | The decision sets a pattern other code will copy, defines a component's public props, or establishes a layout other views inherit. See the reversibility split below. |
| Unverifiable criterion | An acceptance criterion with no stated way to prove it and none inferable. A run cannot claim an unmeasurable criterion is met. |
| Missing access | Credentials absent, a required service down, a repo unreachable. |
| Dirty tree | Uncommitted or untracked changes of unknown origin. `preflight.py` reports this one. |

`preflight.py` settles only part of this mechanically: the handoff document's own readability, `gh` access, the tree and branch state, whether the repository has a remote and `gh` targets it, and whether this run already has a pull request. Its blocker codes are listed in the script. The rest is yours to judge, including whether the issues, PRs, and files the handoff document references can be read (Phase 0 step 4) and whether a required service is reachable. That is the reason triage is a reading task rather than a script.

### Judgment calls

Decide, record, and continue. Build the reversible way: when options differ in cost to change later, take the cheaper one to undo.

Typical: internal naming, file placement, whether to extract a helper, test structure and granularity, and anything where the options converge on identical user-visible behavior.

Each judgment call earns a row in the Decisions Log, and, when it has a line in the diff, a `:notebook:` inline comment on the pull request at that line, posted in Phase 5 as one review on the final head. The inline comment is what turns an abstract fork into something reviewable against real code.

### The reversibility split

User-visible divergence alone does not decide the class. Cost to reverse does.

| Cost to reverse | Example | Class |
| --- | --- | --- |
| Cheap | Toast against inline warning, empty-state wording, a control disabled against hidden | Judgment call |
| Expensive | Component prop shape, a layout other views inherit, a pattern the rest of the code will copy | Hard blocker |

## Recommending a mode

Count the user-visible judgment calls after classification, and note whether they cluster on one surface.

| Signal | Recommended mode |
| --- | --- |
| Fewer than 3 user-visible judgment calls, none clustered | `afk` |
| 3 or more, or 2 on the same surface | `hitl` |

Three individually cheap forks in one component means the run would be designing that component rather than implementing a specification. The threshold is a starting default, deliberately visible here so it can be corrected once real runs show where it sits wrong.

Triage recommends `afk` or `hitl` and never `semi`. Density measures how ambiguous the handoff document is, while `semi` expresses how much oversight the human wants at phase boundaries; that is a preference brought to the run rather than a property readable from the document.

A `semi` run is still graded by the same table, using the strictness order in [`SKILL.md`](SKILL.md) (`afk` < `semi` < `hitl`): a `semi` run whose triage scores `hitl` halts as a mode mismatch, and one that scores `afk` clears the gate. Clearing the gate is not proceeding: `semi` then follows its own row in the mode table and stops for review at triage and at each phase boundary, however the triage scored.

When the recommended mode is stricter than the requested mode, the run halts with a mode mismatch and names the forks that caused it. `--force` proceeds anyway. The asymmetry is the point: a blocker means the run cannot know something, while a mismatch means the human probably wants to be present. Only the second is the human's to overrule.

## Acceptance criteria

Every criterion gets a row before any implementation starts, with its verification method fixed while the work still looks easy. Setting the standard up front is what keeps it from sliding once the work turns out to be hard.

| # | Acceptance criterion | Verification method | Evidence |
| --- | --- | --- | --- |
| 1 | Card reflows below 480px | Unit test on the breakpoint hook | `FeatureCard.test.tsx:44` |
| 2 | Warning sits above the fold | Visual | `UNVERIFIED - visual confirmation required` |

Verification methods, in descending preference:

1. **Automated** - a test, a type, a lint rule. Preferred wherever a criterion admits it.
2. **Observed** - the app driven for real, with a screenshot attached. Reach for this only when the app is already running and reachable; on any failure, fall back to the next tier rather than retrying.
3. **Visual** - `UNVERIFIED - visual confirmation required`. An honest gap, listed in the pull request so the human knows exactly what to look at.

A criterion proven only by tier 3 stays unverified in the summary. Reporting it as met would make the run's account of itself worthless, which costs far more than the gap does.

## Artifacts

### Triage file

Written beside the handoff document as `<handoff-basename>.triage.md` as soon as preflight returns, then updated in place as triage proceeds and once more at whatever point the run stops. When that directory is not writable, or the handoff document sits inside the repository (an untracked file there would dirty the tree and block a resume's preflight), it goes to `$TMPDIR/pickup/<handoff-basename>.triage.md`, a path a later session can derive from the handoff's name, and the run prints it.

Writing it first is the whole point: this is the one artifact whose value survives a run that never reaches a pull request, and the runs that never reach one are exactly the runs that stop early. A triage file written only at the end of a successful triage would be missing from every blocked run, which is when its `## Blockers` section is the only record of what happened.

```markdown
# Triage: <handoff document name>

- Mode requested / recommended: afk / afk
- Preflight: clear (exit 0)
- Branch: feat/123-feature-card-layout
- Resumed: no (a later run appends a dated section below instead of rewriting this file)

## Acceptance criteria
<the table above, Evidence column empty>

## Open questions
| Question | Class | Resolution |
| --- | --- | --- |
| Warning placement | Judgment call (cheap) | Inline; toast is the reversible alternative |

## Blockers
None.
```

### Pull request description

The canonical status surface, updated at every phase boundary and, for the cap counters, whenever one changes. It carries the acceptance criteria table with evidence filled in, the Decisions Log, the unverified list, and anything left outstanding. It also cites the handoff document's filename on its first non-blank line (the only place preflight looks), which is how a later run finds this one and resumes instead of starting over, and carries a `Phase:` line with the cap counters, which is where a resume re-enters. The edit that hands over to Phase 5 also records `reviewed head: <sha>`, the head the last review cycle covered, which the done condition makes the current head. Every `Phase:` write other than `Phase: done` carries the latest `cycle N complete` marker forward. A finished review cycle is marked on that line (`Mode: afk. Phase: 4 (Review cycle), cycle 2 complete. Phase 3 attempts: 1 of 3. Phase 4 cycles: 2 of 3.`), and the marker counts only when its number is the counter's, so a resume can tell a finished cycle from one a dead session never completed. The final update sets `Phase: done`, which a later run reads as finished and leaves alone. `Where` names a file and a symbol or unique snippet, or `-` for a decision no line of the diff shows; line numbers drift under later fixes, so Phase 5 resolves each anchor on the final head.

```markdown
Picked up from `handoff-20261010T1415Z-featurecard-layout.md`. Part of #123.

Mode: afk. Phase: 2 (Implement). Phase 3 attempts: 0 of 3. Phase 4 cycles: 0 of 3.

## Acceptance criteria
<table, Evidence column filled>

## Decisions log
| Decision | Chosen | Rejected | Why | Where |
| --- | --- | --- | --- | --- |
| Warning placement | Inline | Toast | Inline keeps it beside the field it describes; both are one-line changes | `FeatureCard.tsx`, `renderWarning` |

## Unverified
- AC 2: warning above the fold. Visual confirmation required.

## Outstanding
None.
```

The template starts with `Part of #123`; Phase 5 swaps it for `Closes #123` only when every criterion of that issue has tier-1 or tier-2 evidence and none is listed under Unverified, and swaps it back when one does not qualify. Check each body, the title and every commit message for closing keywords before publishing.

An empty section reads `None.` rather than being dropped, so a reader can tell an empty list from a forgotten one.

### Out-of-scope findings

A review finding that is real but reaches past the handoff document's acceptance criteria goes in `Outstanding` and, when it warrants one, becomes a follow-up issue. Widening a pull request beyond its stated criteria is how an unattended run turns a reviewable change into one nobody can review.

The exception is a security finding in code that predates the diff. Outstanding is part of the pull request description and a follow-up issue is public, so either one discloses it. Those findings are never written to GitHub: the run stops, notifies, and keeps the finding only in the local triage file, where a human clears it with a `cleared:` line naming its path and claim (an adversarial finding) or by posting the reply or comment that declines it on the pull request (a bot finding).

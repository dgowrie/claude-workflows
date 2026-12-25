---
name: pickup
description: Run a handoff document through to a reviewed pull request, attended or unattended.
argument-hint: "<handoff-doc-path> [afk|semi|hitl] [--force]"
disable-model-invocation: true
---

# Pickup

The other end of [`/handoff`](../handoff/SKILL.md). `/handoff` compacts a session into a document; `/pickup` takes that document and drives it to a pull request that a human can review.

Read [`TRIAGE.md`](TRIAGE.md) at Phase 0. It carries the classification taxonomies, the mode thresholds, and every artifact format this file refers to.

Fork workflows are out of scope: the run works on a branch of the repository its pull request targets. With an `upstream` remote, `gh` resolves it ahead of `origin`, so a fork's own pull requests read as cross-repository and the resume and branch checks do not see them. Preflight compares the repository `gh` targets with the one `origin` names and blocks as `gh-base-repo-mismatch` when they differ, which is what keeps an unattended run from opening its pull request on the parent.

Run `gh` and `preflight.py` outside the command sandbox. The sandbox cannot reach the credential keyring, so `gh auth status` exits 1 there and a working install reports as unauthenticated.

## Modes

The mode is the second argument, defaulting to `afk`.

| Mode | At triage | Open questions | At phase boundaries |
| --- | --- | --- | --- |
| `afk` | Proceeds | Decided, logged, flagged inline on the PR | Proceeds |
| `semi` | Stops for review | Decided provisionally, batched | Stops with the batch |
| `hitl` | Stops; `/grill-me` until every question is resolved, `/prototype` when a fork needs to be seen before it is chosen | Resolved by the human | Proceeds |

`hitl` is interactive only until triage clears. After that it runs like `afk`.

The `semi` and `hitl` stops are pauses inside the session: the run continues on the human's reply. A fresh invocation on a pull request with a complete description is a resume: it skips steps 5 through 8, and so their stops, and `semi` stops again only at the later phase boundaries.

For the mode gate, strictness runs `afk` < `semi` < `hitl`. The order is by how much the human sees before implementation starts, which is what the gate protects: `hitl` resolves every open question with the human first, `semi` shows them the triage and its batches, `afk` shows them nothing until there is a PR.

## Phase 0: Triage

1. Run the preflight script outside the sandbox, from the target project's directory. Keep the JSON; later phases reuse it.

   ```bash
   ~/.claude/skills/pickup/scripts/preflight.py --handoff-doc <path> --cwd <repo>
   ```

   A handoff document inside the repository that is untracked leaves the tree dirty and blocks the run (`dirty-tree`); keep it outside the repository, or commit it first.

   That installed path is the one to use. A run happens in the project the handoff document describes, which is almost never this repo, so a repo-relative path resolves to nothing.
2. Write the triage file immediately, carrying the preflight result and any blockers it reported. Every later step updates it in place, and every stop below updates it before stopping, so the run always leaves this artifact behind. When the file already exists (a resume, or a re-run after a stop), append a dated section instead of rewriting it, so the earlier record survives. When preflight reported an `existing_pr` and the file is absent (a different machine, a cleaned `$TMPDIR`), create it and say the earlier record is missing.
3. On a non-zero exit, stop. On exit 1 (blocked) or 3 (the script crashed) print each blocker with its detail; on exit 2 (usage error) or any other code print the raw output. This holds in every mode, and `--force` does not reach it.
4. Read the handoff document and every issue, PR, and file it references. Preflight checked only the handoff document itself, so a reference that cannot be read is an Unreadable input hard blocker: stop, printed the same way as a preflight blocker.
   When preflight reported an `existing_pr`, this is a resume. Trust the description only when it carries the acceptance criteria table, a Decisions log section, and a `Mode:` and `Phase:` line with the cap counters; a session can die after the draft opens and before its body is filled. When any is missing, treat the resume as incomplete: run steps 5 through 8 as for a fresh run, then write the canonical body before Phase 1, and note the repair in the triage file. Keep any `Phase:` value or counter the damaged body still carries; for the rest, write `Phase: 1 (Branch)` with `0 of 3` for each cap, and record under Outstanding that the counters were reset. When all are present, skip steps 5 through 8, take the criteria, Decisions Log, and mode from the description, and go to Phase 1. A mode passed on this invocation applies only when it is stricter than the recorded one, comparing by behavior after triage: `afk` and `hitl` behave alike once triage has cleared, so a passed `hitl` changes nothing and a passed `semi` over a recorded `afk` or `hitl` adds the phase-boundary stops. Print which mode is in force and why when the passed one is not used. Re-classifying would re-litigate decisions the earlier run already took and could halt a run that was already cleared. The attempt and cycle counts for Phases 3 and 4 also come from the description, so a resume does not reset a cap.
5. Build the acceptance criteria table, fixing each criterion's verification method now, while the work still looks easy.
6. Classify the handoff's task itself, then every open question, against the taxonomies in `TRIAGE.md`. A task that is a security fix, or an irreversible or outward-facing change, is a hard blocker even when no open question names it. A hard blocker stops the run here, printed the same way as a preflight blocker. The way past one is to amend the handoff document and run again.
7. Count the user-visible judgment calls and recommend a mode.
8. Apply the mode gate. When the recommended mode is stricter than the requested one (`afk` < `semi` < `hitl`), print the mismatch, name the forks that caused it, and stop unless `--force` is present. Then follow the mode's row in the table above.

Phase 0 is done when every acceptance criterion carries a verification method, every open question carries a class, the triage file records the outcome the run actually reached, and the mode is settled.

## Phase 1: Branch

When preflight reported an `existing_pr`, this run is a resume. Check it out with `gh pr checkout <existing_pr.number>`, which also handles a branch that is not local yet. Never pass `--force`: it resets the local branch to the remote and discards unpushed commits. First run `git worktree list --porcelain`: when the pull request's branch is checked out in another worktree (a dead session's, most likely), stop, name that worktree, and notify, since the checkout cannot proceed here. Otherwise a non-zero exit whose message is a failed fast-forward means the local branch has diverged from the pull request's head, so stop and report it rather than reconcile the two; for any other non-zero exit (authentication, network), stop, report its raw stderr, and notify, since the run is still on whatever branch it started on. Otherwise read the description for the state the earlier run reached, and re-enter at the phase on its `Phase:` line.

Otherwise, on the default branch, branch as `type/<issue#>-<slug>`, taking the issue from the handoff document and falling back to `type/<slug>` from its title. `type` is the Conventional Commits type matching the work. Branch from `origin/<default_branch>` after fetching; unpublished commits on the default branch are a preflight blocker (`default-branch-ahead`), since that base would leave them out. Preflight cannot count them when `origin/<default_branch>` was not yet fetched (`commits_ahead_of_default` is `null` with `ahead_count_failed` false), so after the fetch run `git rev-list --count origin/<default_branch>..<default_branch>` (the local ref; a repository whose local default branch does not exist has nothing unpublished): stop and notify if `origin/<default_branch>` is still absent or the count is above 0; take `default_branch` from the Phase 0 preflight JSON rather than assuming `main`, since preflight resolves it and repos differ. If a local or `origin` branch with that name already exists, run `gh pr list --head <name> --state all --json number,state,author,body,headRefOid`. Take the name with a `-2` suffix only when the latest same-repository pull request is `CLOSED`, is the viewer's, cites this handoff document on its first line, and the branch's tip is that pull request's `headRefOid`: an abandoned run is a legitimate restart, and its commits stay on the closed pull request. Otherwise stop and notify, naming the branch, its commits, and the pull request and its state when there is one (with none, an earlier run died before its pull request opened); suffixing any other name orphans pushed commits, and never force-push. A repository with no remote never gets here: preflight blocks it (`no-remote`), because the run cannot push. On a feature branch already, keep it when the handoff document names it or preflight's `commits_ahead_of_default` is `0`; otherwise the branch may be unrelated in-flight work, so stop, name the branch, and notify. The exception is a branch whose earlier pull request already merged (preflight's `branch_pr_merged`): its commits are in the default branch, so treat the run as on the default branch and branch fresh. A branch with commits that pull request never merged (`branch-ahead-of-merged-pr`), or whose pull request was closed without merging (`branch-pr-closed`), is a preflight blocker. Preflight has already blocked the run (`branch-has-other-pr`) if that branch carries a pull request other than this run's.

Phase 1 is done when the branch is a feature branch and its name has been printed. On a resume it is also `existing_pr.headRefName`, since a checkout that failed quietly leaves the run on whatever branch it started on.

## Phase 2: Implement

1. Work criterion by criterion, red first: write the failing test, confirm it fails, then implement to green.
2. Keep commits discrete, mapping to logical units rather than to time spent.
3. Push the branch and open a **draft** pull request as soon as the first commit exists, with the full canonical body from the start (criteria table, empty Decisions log, `Mode:` and `Phase:` line), so the pull request is never discoverable half-filled. Its body's first line begins with ``Picked up from `<handoff-basename>`.``, and every later update keeps that sentence intact: preflight matches it only at the start of the body's first non-blank line, with whitespace or the end of the line after the period, so keep it first and a reworded or moved citation makes the run unfindable. The description is this run's canonical status surface, and it is also how a later run finds this one; opening it early is what makes a resume possible after the session dies.
4. Update the description at every phase boundary from here on, including its `Phase:` line. The Phase 3 attempt and Phase 4 cycle counts, which a resume reads, are updated at the moment they change: on every counted push (a Phase 3 attempt, or a CI-fix push during Phase 4) and at the start of each cycle, not at the next boundary.
5. For each judgment call, build the reversible option and add its Decisions Log row, with its `Where` (a file path and a symbol or unique snippet, or `-` when no line of the diff shows it). The `:notebook:` inline comments are posted once, in Phase 5, as a single `COMMENT` review on the final head, one per Decisions Log row whose `Where` still resolves to a line in the diff on that head (re-resolve each anchor then; a row that no longer resolves is skipped and named in the summary); a comment staged on a pending review is never submitted by an unattended run, and one posted earlier is outdated by the Phase 4 fixes. The Decisions Log lives in the description, with each row's `Where`, so a resume can rebuild them.

Phase 2 is done when every acceptance criterion carries evidence or is explicitly marked unverified.

## Phase 3: Validate

Run the full test suite, the typechecker, and the linter, with lint clean meaning zero warnings in touched files. Lint autofix lands as its own commit. Push, then wait for CI: CI is authoritative, and local green is necessary rather than sufficient.

Checks can take a few minutes to register after a push, so "no checks reported" straight away is not evidence of no CI. After 10 minutes with none registered, run `gh run list --commit <head-sha>`. When it lists a run, that is CI: wait on it, for at most 30 minutes in total. When it lists none, nothing ran for this head (a workflow with a `paths:` filter does not run for a change outside its paths, and a repository may have no CI at all): record "no checks ran for this head" in the description and under Unverified, and local green is the bar for that head. When the command itself fails, whether CI ran is unknown: stop through the cap path below.

Cap fix-and-push attempts at 3, the initial push not counting. When a third fix-and-push still leaves a failure, or when a failure also reproduces on `origin/<default_branch>` and so predates this run, stop: the pull request stays a draft, the failure (or the wait) goes under Outstanding with what was tried, and the run notifies. A run that cannot get to green says so rather than handing a red pull request to review.

Phase 3 is done when the suite, typecheck, and lint are green locally and CI is green on the pushed head, or no checks ran for it and the description records that. Call this CI settled. A wait past its 30 minutes stops through the same path as the attempt cap. Any later push, including every Phase 4 fix, puts that condition back in force: it must hold again on the final head before Phase 5.

## Phase 4: Review cycle

One cycle is `/pr-review-bot-loop` to a clean pass, then `/pr-review-adversarial`. A fix from either pass, or from a CI failure, invalidates the clean bot pass, so a cycle that lands fixes is followed by another cycle. A CI-fix push counts against the Phase 3 attempt cap as well.

A clean bot pass is the bot loop ending on its own judged-valid condition (no unresolved finding it judges valid), not its `clean?` signal alone, which can read clean while real findings sit in suppressed comments. A bot loop that ends at its `max_rounds` limit has not converged: stop through the cycle-cap path below. The bot pass is skipped only when no automated reviewer is established as configured, which takes all three of: a re-request was attempted with both the primary command and the REST fallback, and either both failed or the detector still prints `pending none` right after one that reported success; and the detector lists no Copilot review anywhere in the pull request's history. A request that shows as pending but never lands is a stalled bot, not a missing one: it takes the cycle-cap path below, never a skip. When the three hold, record the evidence (the commands' exit and stderr, the `pending` line) in the description and run the cycle as the adversarial pass alone.

Route each finding, scope first: a finding past the acceptance criteria, and a security finding in code that predates the diff, take their own rows below whatever verdict they carry. This applies inside the bot loop too, which fixes, pushes, and replies within each round: in a pickup run, check a finding against the last two rows of the table below before any fix, push, reply, or comment, and a security finding in code that predates the diff stops the round with nothing written. Only then map verdicts to Confirmed or Wrong. The called skills use their own verdict words, so map them here. The bot loop routes each bot finding through `/pr-review-adversarial`'s Phase 2, so read those verdicts as they come: `REFUTED` is Wrong (unless the claim was independently verified), `SURVIVES` and `UNDERSTATED` are Confirmed (apply a `revised_fix` when one is given), and `REINSTATED` is Confirmed. Its final report speaks of accepted and declined findings: accepted is Confirmed, declined is Wrong. For `/pr-review-adversarial`, read the Action column of its Phase 3 table: a finding it keeps is Confirmed, and when the refuter returned a `revised_fix` apply that fix instead of the original; a finding it drops is Wrong; a finding it leaves as a question to the author goes under Outstanding as a question. A raw `SURVIVES` on a dismissed entry means the dismissal held, not that a finding stands.

| Finding | Action |
| --- | --- |
| Confirmed | Fix, commit, and put the disposition (`:zap: <hash>`) in the thread reply when the finding has a thread, otherwise in the commit message |
| Wrong | Reply `:thought_balloon: <rationale>` and leave the thread open when it has a thread, otherwise record it as a Decisions Log row, and for a bot finding with no thread (a suppressed or headline one) also post the bot loop's PR comment declining it, since the bot loop carries a decline over to later reviews only from there |
| Real but past the acceptance criteria | Record under Outstanding; raise a follow-up issue when it warrants one. A bot finding is also dispositioned like a Wrong one (`:thought_balloon: out of scope, tracked under Outstanding` on its thread, or the decline PR comment when it has none), since the bot loop re-triages a finding until it finds a disposition on the pull request |
| Security finding in code that predates the diff | Stop and notify. Write nothing to GitHub: no Outstanding entry, no issue, no reply. Record it only in the local triage file |

A security finding in code this run's own diff introduced is Confirmed: fix it in place, with a commit message and description that do not describe it as a vulnerability. Only bot findings have threads. Adversarial findings come from local subagents, and the skill writes nothing to GitHub, so there is nothing to reply to. When `/pr-review-adversarial` takes bot threads up as candidates, a thread that already carries a disposition reply gets a new reply only when the verdict reverses it; a candidate dropped because its fix already landed writes nothing.

Cap the run at 3 cycles. Mark each finished cycle on the `Phase:` line (`cycle 2 complete`). A resume that finds a counted cycle not marked complete finishes it without counting again; one that finds the third complete takes the cap path. The human grants more cycles by lowering the counter in the description. On exhaustion, stop without entering Phase 5: the pull request stays a draft, no reviewer is requested, the description's Outstanding section records what remains open and why, and the run notifies. A run that reports honestly on an unconverged pull request is worth more than one that keeps grinding or declares victory.

Phase 4 is done when a full cycle completes with a clean bot pass, or a bot pass skipped with its evidence recorded in the description during that cycle, and zero new Confirmed findings (findings routed to Outstanding do not count), and CI is settled on the final head (Phase 3's done condition).

## Phase 5: Hand back

Confirm CI is settled on the final head. Pending: wait as in Phase 3. Red: return to Phase 3, which counts against its cap, then run Phase 4 again before this phase. Then submit the `:notebook:` review described in Phase 2 step 5, then mark the pull request ready for review. On a resume, first list the pull request's reviews: when the viewer already has a `COMMENT` review at the final head whose comments start with `:notebook:`, it was posted, so do not post it again. GitHub requests the code owners from the base branch's CODEOWNERS file when a draft becomes ready, so that part needs no action. Resolve a reviewer to report, and the fallback below, by re-running preflight over the changed files (`git diff --name-only origin/<default_branch>...HEAD`), keeping the arguments from Phase 0 and adding `--paths-from -`:

```bash
git diff --name-only -z origin/<default_branch>...HEAD > <changed-files-file>
~/.claude/skills/pickup/scripts/preflight.py --handoff-doc <path> --cwd <repo> --paths-from - < <changed-files-file>
```

Write the list to a file under the triage file's directory first, so the `git diff` exit status is its own: a non-zero exit means the changed files are unknown, never that there are none. `-z` and `--paths-from -` keep a path with a space, a non-ASCII character, or a leading `-` intact and avoid the argument-length limit that `--paths` has. An empty file from a successful `git diff` means there are no changed files, so skip the call.

Phase 5 consumes only the `codeowners` field, and a missing one (a crash or usage error prints none) or a null one (no repository to read from) means the owners are unknown: say so rather than reporting that nobody owns the code. Preflight reads it from the working tree, so a pull request that edits CODEOWNERS can report owners that differ from the ones GitHub requested. A non-zero exit here is worth printing but does not abort the hand-back: by this point the run's own PR exists and a build artifact left in the tree is enough to report a blocker. When `codeowners.readable` is false, CODEOWNERS exists but could not be read: say so in the summary, naming the file, rather than reporting that nobody owns the code. Fall back to a reviewer named in the handoff document, labelled as a fallback, and when neither yields one, say so rather than guessing at a person. When requesting a reviewer yourself, drop the run's own login and any email owner, and pass a team as `org/team`. Update the description a final time and print a summary: criteria met, criteria unverified, decisions taken, anything outstanding.

Phase 5 is done when the `:notebook:` review is posted (or no Decisions Log row has a line in the diff), the pull request is ready for review, a reviewer is requested or their absence is stated, and the summary is printed.

## Mandate

Invoking this skill authorizes it, for this run only and only on the run's pull request, to do the following without asking again: commit and push to the run's branch; open the draft pull request and edit its description; submit the `:notebook:` review and post review replies on it; request reviewers, including re-requesting an automated reviewer; mark it ready for review; post the PR comment that declines a threadless bot finding; and open follow-up issues for out-of-scope findings other than security findings, which are never written to GitHub. The run's pull request is the one it opened in Phase 2, or the `existing_pr` it resumed in Phase 1. This is a deliberate carve-out: the standing convention is to stage review comments for the human to submit, and an unattended run has nobody to ask. It is also the explicit authorization that `/pr-review-bot-loop` ("act only with explicit authorization") and `/pr-review-batching` (confirm before posting a reply) require, so within this run those confirmations are already given and a stall waiting for one is a defect.

These stay the human's, in every mode: merging, force-pushing, changing repository visibility, and touching any pull request other than the run's own.

Notify at every stop and at completion, so that a notification always means something happened or someone is waiting: any Phase 0 stop (a preflight blocker or crash, a triage hard blocker, a mode mismatch halt, or the `semi` and `hitl` triage stops), a Phase 1 stop (a diverged or unreachable branch, a worktree in use, an existing branch name, an unrelated branch, unpublished commits found after the fetch), a Phase 3 stop, a Phase 4 security stop (the notice names only the triage file's path, never the finding), `semi`'s phase-boundary stops, cycle-cap exhaustion, and successful completion. Notify with the `PushNotification` tool where the session has it; otherwise make the notice the last line of output.

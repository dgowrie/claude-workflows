---
name: pr-review-bot-loop
description: >
  Drives your own PR to a clean automated-reviewer pass before you request human review: poll for
  the bot's verdict, triage what it posted and what it suppressed, fix, push, re-request, repeat.
  Implements a five-signal adapter contract (re-request / pending? / landed? / clean? / suppressed?)
  against Copilot, whose real findings hide in a collapsed block in the review body where every
  other signal reports clean. Self-review only; it never touches someone else's PR and never merges.
  Trigger phrases: "drive this PR to a clean bot pass", "loop until Copilot is happy", "bot review
  loop", "did Copilot actually review the latest commit", "check for suppressed comments", "is this
  PR ready for human review", or explicit `/pr-review-bot-loop`.
---

# PR Review Bot Loop

A self-paced loop that drives **your own** PR to a state where the automated reviewer has nothing
left to say, so a human reviewer spends their attention on design rather than on what a bot would
have caught.

It composes with its siblings rather than absorbing them. `/pr-review` finds and formats,
`/pr-review-adversarial` decides what survives, `/pr-review-batching` stages. This skill owns the
one thing none of them do: the round trip with a reviewer that answers on its own schedule, in a
surface that hides half of what it found.

---

## When to run it

Run it on a PR you authored, after your own review pass, before requesting human review.

**What a clean round is worth depends on the surface, and the split is sharp.** Measured across two
PRs, the second of them five rounds over a mixed diff of roughly 450 lines of Python plus a skill
document:

| Surface | Bot loop | Adversarial pass |
| --- | --- | --- |
| Code | 7 | 7 |
| Procedure (`SKILL.md`, `README`) | 1 | 6 |

On code the two are comparable, and the bot is far cheaper. On the procedural half they are not
close. So the decision rule is by surface, not by whether the diff "looks like prose":

- **Mostly code:** run the loop first. It is the cheap pass and it competes on equal terms.
- **Mostly procedure** (a skill, a rule, an agent definition, a `CLAUDE.md`): the loop is optional
  and low-yield. Run `/pr-review-adversarial`, and treat a clean bot round as a free extra rather
  than as the thing that clears the diff.

One caveat that keeps this from overclaiming: in the measured run the adversarial reviewers were
explicitly told to treat the skill document as procedure a later session executes literally, and the
bot was given no such framing. Some of that 6-to-1 is prompt, not capability. Read it as "the bot
was not asked the right question about procedure", not as "the bot cannot review procedure".

**Self-review only.** Someone else's PR is out of scope in both directions: you cannot push the
fixes, and driving a reviewer at their branch is noise they did not ask for. For a peer PR, use
`/pr-review` and stage findings through `/pr-review-batching`.

---

## Run alongside CI watch

After pushing to any PR (including drafts), run this loop concurrently with a CI watch, not
sequentially:

- **CI watch:** poll with `gh pr checks`. On failure: read logs (`gh run view --log-failed`),
  diagnose, fix, commit, push, resume watching. On success: briefly confirm green.
- **CI is authoritative.** Local validation is necessary but not sufficient.
- Evaluate every bot comment automatically: read it, verify the claim, categorize
  (accept/reject/nuance), present a concise recommendation. Act only with explicit
  authorization. Batch trivial fixes into one commit; flag non-trivial scope separately.

---

## Inputs

| Input | Values | Default |
| --- | --- | --- |
| `pr` | PR URL or number | required |
| `poll` | Seconds between wakeups | `90` |
| `max_rounds` | Hard backstop on loop rounds; a poll that only waits counts as a round | `15` |
| `nit_rounds` | Consecutive current reviews with only trivial findings before surfacing it to the user | `2` |

All four are parameters. Reading them from the invocation is the point; a hardcoded poll interval
is what makes a loop expensive on a fast bot and blind on a slow one.

The `max_rounds` default is about four to five reviews, near the five-review PR measured in When
to run it, at three to four rounds each at the default `poll`: the round that re-requests, one or
two waits, and the round that reads the verdict. The measured counts elsewhere in this skill ("five
rounds", "a 5-round PR") count reviews, not polls.

Confirm authorship before the first round: compare `author.login` from `gh pr view` against
`gh api user --jq .login`. Use `dangerouslyDisableSandbox: true` for `gh` (corporate proxy TLS).

---

## The adapter contract

Five signals. A bot adapter implements all five or it is not an adapter, because the four-signal
version terminates early and ships defects (see The suppressed signal).

| Signal | Question |
| --- | --- |
| `re-request` | Ask the bot to review the current head |
| `pending?` | Is a request outstanding right now |
| `landed?` | Does a current review exist: its commit is the head, no request is pending, it postdates the latest Copilot request (a truncated window holding none counts as no; with none in a complete window the pending check alone decides), and the PR description and title last changed before that request, or before the review itself when there is no request event |
| `clean?` | Did that review post actionable comments |
| `suppressed?` | Did that review withhold findings it judged low-confidence |

**Copilot is the only implemented adapter.** CodeRabbit, Codex, Sourcery, and Gemini Code Assist
differ in every one of the five, including whether they re-review on push at all. Treat them as
unimplemented and say so rather than assuming Copilot's mechanics generalize; the traps below were
all measured, and guessing the equivalents for another bot reproduces none of that work.

---

## The Copilot adapter

`landed?` and `suppressed?` ship as a script, since between them they carry every measured trap:

```bash
~/.claude/skills/pr-review-bot-loop/scripts/copilot-signals.py <owner> <repo> <pr-number>
```

That is the installed path, and it is the one to use: the loop runs from the target project's
working directory, which is usually not this repo. The repo-relative paths further down are
deliberate, and they apply only when you are editing the detector itself.

Exit `0` clean, `1` triage-required, `2` not-applicable, `3` error. It prints the pending request,
the latest Copilot request time, the latest description or title edit, and every Copilot review
with its commit, inline count, and suppressed findings, then a verdict line; on exit `0` or `1`
that line names the review it decided on by submit time, since every review on the head commit
prints as `AT HEAD`. Exit `3` is a signal that the query failed, so it carries **no verdict**; fix
it and re-run rather than reading it as any of the other three.

The remaining signals are single commands:

| Signal | Command |
| --- | --- |
| `re-request` | `gh pr edit <n> --add-reviewer @copilot` |
| `re-request` (fallback) | `gh api -X POST repos/{owner}/{repo}/pulls/{n}/requested_reviewers -f 'reviewers[]=copilot-pull-request-reviewer[bot]'` |
| `pending?` | GraphQL `reviewRequests`, which the script already reports |
| `clean?` corroboration | review `bodyText` contains "generated no new comments"; zero review threads created after its `submittedAt` |

Five traps, each measured, each of which silently breaks a loop built without it:

- **GraphQL is the only surface that shows a pending Copilot request.** Both `gh pr view --json
  reviewRequests` and REST `/pulls/{n}/requested_reviewers` return empty while one is outstanding.
  An adapter reading either sees a false "nothing pending", re-requests over its own live request,
  and can loop forever.
- **Copilot's login differs by surface**: `copilot-pull-request-reviewer` in GraphQL,
  `copilot-pull-request-reviewer[bot]` in REST, and plain `Copilot` in the re-request response.
  Match a substring or an explicit set of all three. Building the poll filter from the re-request
  response's value was measured to hang a watcher straight through a landed review, a failure that
  looks exactly like latency.
- **The REST fallback needs the `[bot]` suffix.** Without it the call returns `422 Reviews may only
  be requested from collaborators`, which reads as a permissions problem and is really a name format
  problem.
- **Reviews authored by the PR author are artifacts, not verdicts.** Every `:zap:` thread reply
  posted over REST creates an empty-bodied `COMMENTED` review under your own login. Filter to the
  bot before reading any verdict.
- **A re-request without a push leaves the previous review at head.** Fixing a finding by editing
  the PR description and re-requesting changes no commit, so until the new review lands a
  head-scoped check returns the old review's verdict as current. The script counts a review only
  when nothing is pending and it was submitted after the latest Copilot `ReviewRequestedEvent` in
  the PR timeline. With none in a complete request window, the pending check alone decides; a
  truncated window with none reads not-applicable. Either surface alone can be wrong, so both must
  agree. An edit sets the same trap with no re-request at all: a description fixed after the
  request, or while the review runs, leaves a review that may never have read the fix. So the
  script also requires the description and title to have last changed before the latest Copilot
  request (before the review itself when there is no request event). A title rename does not move
  `lastEditedAt`, so renames are read from their own timeline events.

Review latency was roughly 90 seconds to 2 minutes across the measured reviews, which is why `poll`
defaults to 90 rather than the 3-to-7-minute figure in older notes. Later reviews took longer:
request to review took 2:21 to 3:41 across all 21 requests on a PR measured in 2026-10, so at the
default `poll` a review usually takes one or two wait polls before the verdict.

---

## The suppressed signal

This is the signal the skill exists for.

Copilot withholds findings it judges low-confidence into a collapsed `<details>` block in the review
**body**. They never become inline comments, so `comments.totalCount`, the "generated no new
comments" body text, and a thread count after `submittedAt` all report clean while real defects sit
unread. On one 5-round PR, **6 of 11 fix commits came from reviews that all three clean signals
called clean**, including a genuine rendering bug and a regression introduced one round earlier.
Reproduced later on a second PR, in a different area, one round after a genuinely clean round.

It is three-state. Collapsing it to a boolean is a bug in opposite directions.

| State | Condition | Loop action |
| --- | --- | --- |
| clean | current review at head, nothing posted and nothing suppressed | terminate |
| triage-required | current review at head, and any of: inline comments non-zero, suppressed count non-zero or unparsable, or an overview body that is not a known-clean verdict and known-clean sentence with nothing else in it | triage whatever it reported, posted or withheld, then fix, push, re-request |
| not-applicable | no current review at head: none at head, a Copilot request pending, the one there not newer than the latest Copilot request, a truncated request window holding no Copilot request, or a description or title edit at or after the latest Copilot request (or the review itself when there is no request event) | re-request, or wait if one is pending |

- **Scope the check to the review at `headRefOid`.** A detector that scans every review on the PR
  stays dirty forever, because an already-fixed round's suppressed block remains in the history
  permanently. That failure presents as progress, which makes it worse than terminating early.
- **A not-applicable result is not a clean result.** Head-scoping alone makes them the same value:
  a PR with no review at head suppresses nothing and reads as clean. Copilot does not re-review on
  push, so this is the silent-abandonment trap, and `suppressed?` cannot be evaluated independently
  of `landed?`.
- **An unparsable count is triage-required.** Silent-zero is the exact failure the signal exists to
  prevent, so a parser that cannot read the count reports that, never zero.

Three constraints hold the parser together, all live in `copilot-signals.py`, and all were measured
by running it rather than by reading it. **Match the label plus a parenthesised count**: Copilot has
used at least two labels (`Comments suppressed due to low confidence (N)` and `Suppressed comments
(N)`), so a detector keyed to either literal phrase under-reports on the other; expect a third, and
flag an unparsable label as undeclared rather than skipping it. **Match the label anywhere in the
`<details>` block, not only in the `<summary>`**: Copilot moved the labelled count out of the summary
into a heading inside a generic `<summary>Review details</summary>` block, and a detector that gated
on the summary read the newer layout as clean and terminated the loop on a withheld finding. **Keep
the label tight, not a bare `suppress`**: Copilot's per-file overview and the benign `Show a summary
per file` block restate each changed file's description, so a PR that is *about* suppressing
something puts the word in an otherwise clean block; the tight `suppressed comments` / `comments
suppressed` phrase adjacent to a count, scoped to a `<details>` block, is what excludes it.

### Findings outside both: the overview body

Copilot's newer review body (marked `<!-- ccr-overview-v2 -->`) can carry a finding that is neither
an inline comment nor in a suppressed block, and every one of these shapes read as clean before the
detector learned them. It prints them as `body_only=N` and `headline="<verdict>: <sentence>"`.

- **The verdict is an allow-list.** `### 🔵 Needs a closer look` plus one sentence, with
  `**Findings:** None`, no list, and zero inline comments, was a real concern on a first review.
  So was `### 🟡 Changes recommended`. Only `🟢 Approval recommended` has been seen on a genuinely
  clean review, so it is the only allow-listed verdict; any other text is triage-required until a
  second clean sample is captured.
- **The sentence is an allow-list too, not a parser.** A green verdict can still carry a finding:
  "No blocking issues were identified; only a minor test naming nit remains." sat under
  `Approval recommended` with `Findings: None`. So the sentence is load-bearing and cannot be
  ignored. An earlier version tried to *classify* it, scanning for concern words with negation,
  coordination, subordination and resolution handling; Copilot produced a new sentence shape that
  fooled it on nine consecutive rounds, several of them regressions a prior round's fix had
  introduced. Regex cannot do the reference resolution this needs ("which finding does *was fixed*
  attach to?"), and every miss was fail-open, which is the one direction this loop must not fail.
  So the sentence is now matched against a short allow-list of human-verified clean sentences
  (normalised for case, surrounding whitespace, and trailing punctuation); an empty sentence
  (verdict plus metadata only) carries no claim and is clean on its own. Anything else is
  triage-required. This **fails closed**: a novel clean sentence costs one human read and a
  disposition comment, never a missed finding. Grow the allow-list as clean samples are captured;
  its growth is monotone and safe, unlike the regex rules, which regressed each other.
- **Only v2 is verified.** A `ccr-overview-vN` marker other than v2 is still parsed, but its
  headline can never clear the review: a later layout can move findings somewhere the parser does
  not read. Expect the loop to stay at exit `1` with a "layout vN" reason until the parser is
  checked against that version.
- **Vote tags count.** A `**Review findings:**` bullet list and `(N vote(s))` mentions in the
  per-file table are findings with no thread. The list and the table can restate the same finding,
  so each is counted on its own and the larger wins, then compared against `Open (N)` and the
  inline comments; the surplus is `body_only`. `Resolved since last review` blocks are excluded,
  since those were triaged in an earlier round. The number is approximate (one finding can become
  several inline comments, and one repeated within the table can overcount); the verdict depends
  only on whether it is non-zero.
- **A `Previously missed (N)` block is a finding.** It holds findings in code the review says did
  not change, with no inline thread and no vote tag, so under a green headline it is the only place
  the finding appears. N is added to `body_only`.
- **An unreadable count is not zero.** A missing or unparsable `**Findings:**` value (`Unknown`, an
  empty one), or an `Open` or `Previously missed` block with no readable number, parses to the same
  value as "nothing declared". Each is triage-required with its own reason, since clearing a review
  on the headline alone while its own tally is unreadable is the silent zero this signal exists to
  prevent.

A headline finding has no thread to reply on, and a description that honestly lists deferred
trade-offs can hold the headline at "Needs a closer look" indefinitely. Disposition it the way a
suppressed finding is dispositioned, which is the same split the loop uses for any threadless
finding: the commit message that fixes it, or a PR comment when you decline it. Either records it
where the detector's inputs live, so exit `1` on that headline alone can end the loop under step 1;
only the decline carries over to a later review that raises the same headline (step 1). When a
headline concern has no counterpart in the code, check the PR description first; a stale
description produces headline findings by itself. Fixing one there changes no commit; the detector
reads the edit as unreviewed, so the next round's step 2 re-requests.

**Validate a detector against a known-positive PR, and across a state transition.** Both parser
traps and both scoping traps were found by running the thing against PRs whose answers were already
known, never by review, and each surfaced only after the previous one was fixed. A single-round test
cannot find them: the head-scoping trap appears only once a fix has landed. A detector validated
only against a clean PR is untested.

That discipline is encoded in `scripts/test_copilot_signals.py`, which pairs synthetic cases for the
states no real PR reaches with known-answer cases against merged PRs whose state can no longer
drift. Run it after any change to the detector:

```bash
python3 -m unittest discover -s skills/pr-review-bot-loop/scripts        # offline
SIGNALS_LIVE=1 python3 -m unittest discover -s skills/pr-review-bot-loop/scripts
```

---

## The loop

Each round:

1. **Read the signals.** First check the checkout for uncommitted changes or unpushed commits
   (`git status -sb`). Either means an earlier round stopped before step 6, and the detector cannot
   see local work: validate and push first. Then run `copilot-signals.py` and branch on its exit
   status: `0` go to Termination, `1` triage, `2` re-request or wait, `3` no verdict.

   Exit `3` covers two different things and they need different responses. A transient failure (TLS
   handshake timeout, rate limit, a 5xx) is retried on the next poll and costs nothing; observed
   once against a corporate proxy during a live run. A structural one (a bad argument, a moved
   schema, a repo you cannot read) repeats every poll, so treat a `3` that survives two consecutive
   polls as a defect to fix rather than as weather. Either way it is not a verdict, so never
   substitute one of the other three for it.

   On `1`, triage the findings of the review the verdict line names, and only those **not already
   dispositioned**; another review on the same commit is superseded. If every one of them is
   dispositioned, go to Termination, except when the detector printed a `NOTE:` for a refusal or
   unrecognised body: apply the refusal rule in step 2 first. A fix record (a commit message, or the description or title
   edit itself) disposes of a finding only for reviews submitted before it: when a later review
   raises the finding again, triage it as new. Only a decline carries over. Exit `1` is
   computed from what the review says, not from what you did about it, so declining a finding
   leaves it at `1` forever; without this clause the loop re-triages the same findings until
   `max_rounds`.
2. **Apply the refusal rule first, then the generic rule.**

   **Refusal rule.** The detector prints a `NOTE:` line, and its verdict says Copilot did not
   review the head, when the review body at head is a refusal notice (such as a quota limit) or
   is not a recognised review. The review is there but reviewed nothing, and a retry does not
   clear its cause. Never re-request on it, on any exit, and never go to Termination on it. On an
   exit `1`, finish steps 4 to 7 first (triage, fix, validate, push, reply), skipping any request
   step 5 would make; then run the detector once more and decide on that fresh output, since the
   head may have moved or a replacement review may have landed; if the `pending` line shows a request, go to step 3 and wait for that
   replacement without sending another. With none pending, stop and report that no bot reviewed the
   head, so a person can clear the cause, request a new review, and rerun. An unrecognised body means the head is unverified, not proven unreviewed;
   report it that way. A later real review, from a rerun, is what ends it.

   **Generic rule.** On any other exit `2`, re-request unless the `pending` line shows a request
   (anything but `pending none`). A request already in flight means wait, not re-request; that
   gate is what keeps you off the double-request trap. Exit `2` already encodes "no current review
   at head", so there is no separate new-commit or request-time condition to check, and the entry
   case of a PR the bot has never seen qualifies.
3. **Wait** before polling again. Under `/loop` dynamic mode, use `ScheduleWakeup` at `poll`.
   Otherwise run the poll as a background shell command; foreground `sleep` is blocked in this
   harness. Conclude nothing from the wait itself. A poll that only waits still counts as a round
   toward `max_rounds`, so a request that never resolves stops the loop instead of parking it.
4. **Triage every finding, posted and suppressed together.** Route them through
   `/pr-review-adversarial` Phase 2 rather than acting on them directly. Low-confidence items are
   exactly where a refuter earns its cost: of 7 suppressed issues on the measured PR, 2 rested on
   factually wrong premises and would have caused pointless churn.
5. **Fix what survives**, regression test first, per the global TDD convention. Make the round's
   PR description or title edits before the push, each as a `gh pr edit` without `--add-reviewer`,
   and do not re-request for them: the detector reads an edit at or after the latest Copilot
   request (or the review itself, with no request event) as exit `2`, so step 2 re-requests behind
   its pending gate, after any push. Only a commit-free fix the detector cannot see, in a round that
   will not push, and not under the refusal rule, needs a request here: once, after all of the round's edits, as its own command,
   after a fresh detector run prints `pending none`.
6. **Validate, then push.** If the package manager launcher fails on an engine mismatch, run the
   underlying tools directly (`npx tsc --build`, `npx vitest run`, `npx eslint . --max-warnings=0`);
   a launcher that will not start is a reason to reach past it, never a reason to skip validation.
7. **Reply to the threads** you acted on, then loop.

A push, or an edit to the description or title, makes the next signal read `not-applicable` and
sends you to step 2. The detector drives the loop; you do not track round state separately. The one
thing it cannot tell you is whether you already dispositioned a finding, so record that where the
detector's own inputs live: a published `:zap:` or `:thought_balloon:` reply on the thread, and for
a suppressed finding, which has no thread, the commit message that fixed it or a PR comment
declining it. Disposition then lives on the PR rather than in session memory, and a fresh session
picks the loop up mid-flight.

A fix to the description or title needs no record of its own: the edit is the record. The detector
reads any edit at or after the latest Copilot request (or the review itself when there is no request
event) as exit `2`, so a fresh session re-requests instead of re-triaging the old review, even if
the run stopped between the edit and the request. A PR comment about the fix, if you want one, is
for human readers only, and like any fix record it covers only the reviews before it (step 1).

### Thread hygiene

Reply in the format the `pr-review-batching` skill's reply conventions define. Replies need the **numeric** comment
id, not the GraphQL node id, which 404s: `POST /pulls/{n}/comments/{numericId}/replies`.

**Leave every bot thread open.** An open thread keeps the finding and your response visible for the
human reviewer who comes next. This is the one action the loop must never take, and it is called out
because the instinct while driving toward "clean" is to tidy threads shut; a session following an
earlier version of `/pr-review` did exactly that. Resolve only threads you authored yourself.

Copilot may resolve its own threads once it judges them fixed (observed: `isResolved: true,
resolvedBy: Copilot`, listed under `Resolved since last review (N)` in the next overview). So a
resolved bot thread is no longer evidence that this loop closed it; read your `:zap:` reply, not the
resolved flag, for disposition.

Thread replies publish the moment you post them and cannot be staged as drafts
(`/pr-review-batching` Operation 3). Nothing in this loop is a draft.

A suppressed finding has no thread at all, so there is nothing to reply to. Record its disposition in
the commit message that fixes it, or in a PR comment when you decline it. A fix to the description
or title is recorded by the edit itself (see above).

---

## Termination

Terminate on **no unresolved findings you judge valid**, with `max_rounds` as a hard backstop.

A genuinely empty suppressed queue is not a reachable goal. Measured across four consecutive rounds
that every clean signal called clean, the suppressed count ran 1, 4, 2, 1: it refilled rather than
drained, and the largest round was the third. A loop whose stopping condition is "the bot goes
quiet" may not have a fixed point, so the judgment call is the condition and the round cap is what
makes it terminate regardless.

When `nit_rounds` consecutive current reviews produce only trivial findings, surface that to the
user and keep going; rounds that only wait or re-request neither extend nor reset the streak.
Hitting `max_rounds` stops the loop and is a result to report, not a failure to retry. If it stops
with a Copilot request still pending (any `pending` line but `pending none`), report that request
and whether the script called the flag possibly stale; at the cap it may simply still be in flight.
Do not re-request over it.

Report the outcome as a readiness statement: rounds run, reviews received, findings accepted and
declined per review, and the terminating state.

**Split the finding count by surface**, code against procedure, rather than asserting what the pass
was worth. The claim "no automated objection" is not readable on its own; "7 findings on the code,
1 on the skill document" tells a reviewer which half of the diff is still theirs to check, and it
holds the claim in When to run it to account instead of taking it on faith. If the procedure half
drew nothing, say so plainly rather than letting the total imply coverage it does not have.

---

## At scale: stacked PRs

Documentation, not automation. This skill drives one PR.

Give each PR in a stack its own git worktree on its own branch and run one loop per worktree. Push
fixups only to that PR's assigned branch: a fix in a lower PR does not propagate up the stack on its
own, so re-syncing the branches above it is a deliberate follow-up. Land the stack bottom-up.

---

## Out of scope

**Merge.** This loop ends at a readiness report and stops. Merge gating (authorization, base-ref
checks, closing-keyword detection, telling "no checks configured" apart from "checks pending") is
owned by `/pr-review`'s self-review mode, which calls this loop rather than the reverse.

**Finding validation.** Step 4 hands off to `/pr-review-adversarial` and consumes its verdicts.

**Convergence across both passes.** This loop converges the bot. A caller that alternates bot rounds
with adversarial rounds owns the combined stopping condition, and must consume the three-state
result rather than a boolean: a `not-applicable` round means the bot pass did not run, which is
neither "nothing new" nor "something new", and reading it as the former converges on an unreviewed
head.

---

## Cost and known weaknesses

- **Cost is wall clock, not tokens.** A round is one script run, one wakeup, and whatever the fixes
  need. The expensive part is step 4's adversarial dispatch, at `1 + ceil(candidates / 10)`
  subagents per triaged review.
- **The parser is pattern-matched against an undocumented format.** Copilot's body markup is not an
  API. It has already changed label once. When the parsed finding count disagrees with the declared
  count the script warns and you read the body directly; treat that warning as the format having
  moved.
- **A clean pass is not evidence the diff is good.** It means one automated reviewer raised no
  objection at this head, and what that is worth splits hard by surface: see When to run it.
- **One adapter.** Every mechanic here is Copilot's. A repo whose automated reviewer is something
  else gets no coverage from this skill until its adapter is written.

---

## Notes

- Global conventions (TDD, Definition of Done, commit and dash rules) live in the global
  `CLAUDE.md` and `~/.claude/rules/`; PR reply and thread-resolution conventions live in the
  `pr-review-batching` skill. This skill obeys them and points at them rather than copying them.
  The one repetition it does carry is deliberate: leaving bot threads open is restated here
  because driving toward "clean" is exactly the context that tempts you past it.
- Related: `/pr-review` (find and format), `/pr-review-adversarial` (validate findings),
  `/pr-review-batching` (stage, never publish).

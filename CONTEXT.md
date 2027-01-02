# claude-workflows

The shared vocabulary of this repository's skills and workflows, grouped by the area that coins each term. An _Avoid_ word is avoided only as a name for its entry's concept; identifiers (flags, fields, headings, counters) are exempt.

## Language

### Handoff and pickup

How one Claude Code session hands unfinished work to another, and how a run drives it to a pull request a human can review.

Each term in this group means what it means in `/handoff` and `/pickup`; another skill's term of the same name, such as its phases, its mode or its round limit, is written with the skill's name, as in `/pr-review-adversarial`'s Phase 2. The verdict words of the skills `/pickup` calls are mapped to Confirmed and Wrong, not replaced; a finding they leave as a question or undecided goes under Outstanding.

#### Handoff and run

**Handoff document**:
A file that compacts one session into what another agent needs to continue its work.
_Avoid_: handoff doc, handoff file, brief

**Run**:
One execution of `/pickup` against one handoff document, ending in a reviewed pull request or a stop the run cannot continue past; the `semi` and `hitl` stops for review are pauses inside it, continued by the human's reply.
_Avoid_: job, pickup session; not "session", which is the Claude Code session a run executes in; not "run" alone for a CI workflow's run, which is a "CI run"

**Resume**:
A run that finds its own open pull request citing the same handoff document, not yet marked done, and continues from the phase that pull request's description records.
_Avoid_: restart, retry

**Phase controller**:
The part of the `/pickup` procedure that sequences a run's phases: which phase comes next, when each is done, where a resume re-enters, and when a cap stops the run.
_Avoid_: orchestrator, runner

**Preflight**:
The script that reports what a run can establish mechanically, such as whether the handoff document is readable, the tree and branch state, and whether the run already has a pull request, including which of those block the run.
_Avoid_: gate script, pre-check

#### Phases

**Phase**:
One of the six numbered parts of a run: triage (0), branch (1), implement (2), validate (3), review cycle (4), hand back (5).
_Avoid_: stage; not "step", which is a numbered step inside a phase

**Phase boundary**:
The point where a phase's done condition is met and the next phase is about to start.
_Avoid_: checkpoint, transition

**Review cycle**:
`/pr-review-bot-loop` to a clean bot pass, then one `/pr-review-adversarial` pass; when the run establishes that no reviewer the bot loop can drive is configured, the adversarial pass alone. The bot loop's own rounds happen inside a cycle.
_Avoid_: iteration; not "round", which names a fix round or a bot-loop round

**Hand back**:
The final phase, which turns a reviewed draft into a pull request ready for human review.
_Avoid_: handover, wrap-up

#### Triage

**Triage**:
Phase 0: reading the handoff document, fixing a verification method for each acceptance criterion, classifying the task and every open question, and settling the mode.
_Avoid_: assessment, intake

**Triage file**:
The local record a run keeps of its triage and its stops: the preflight result, classifications, blockers, and any finding that must not reach GitHub. It survives a run that never opens a pull request.
_Avoid_: triage log

**Verification method**:
How a run will prove an acceptance criterion, fixed at triage: automated, observed (the app driven for real), or visual, which is a gap left for the human rather than proof.
_Avoid_: test plan

**Unverified**:
Anything the run could not prove, listed in the pull request description; this includes every criterion left at visual, and such a criterion never counts as met.
_Avoid_: untested

**Open question**:
Something the handoff document leaves undecided. Each one is classed as a hard blocker or a judgment call.
_Avoid_: ambiguity; not "unknown", which is a state the run could not establish: a read that failed, was truncated, or returned something it cannot interpret

**Judgment call**:
An open question that matches no hard blocker and is cheap to reverse; however it is resolved, by the run or by the human, the resolution is recorded in the Decisions Log.
_Avoid_: decision point, soft decision, fork

**Hard blocker**:
A condition that stops the run in every mode, which `--force` does not reach: an open question, a property of the task itself, or the state of its inputs or environment. Preflight reports some of them.
_Avoid_: blocker (unqualified), showstopper

**Decisions Log**:
The table in a pull request description recording each judgment call and each Wrong finding without a thread: what was chosen, what was rejected, why, and where in the diff it shows.
_Avoid_: decision log, decision record

#### Review and CI

**Fix round**:
One fix for a failed local or CI validation, followed by that validation again: local first, then CI once local is green. Each one is counted on `Phase 3 attempts`, wherever the failure surfaces; a fix for a review finding is not one.
_Avoid_: attempt, round (unqualified)

**Cap**:
A limit on fix rounds or on review cycles, kept as a counter in the pull request description that only a human can lower.
_Avoid_: quota

**Cap path**:
The stop a run takes when a cap is spent, when CI cannot be judged or settled, or when a review cycle cannot finish or converge, leaving the pull request a draft with what remains under Outstanding.
_Avoid_: bail-out

**CI settled**:
The state of a pull request's head in which local validation is green and CI has either passed or, as the description records, run nothing that counts; Phase 3's done condition, which must hold again on the final head.
_Avoid_: CI green, CI confirmed

**Clean bot pass**:
A bot review loop that ends because the bot reviewed the head and no finding it judges valid is left unresolved; a loop that merely reports clean, that stops at its round limit, or that ends on a head the bot refused or failed to review, has not made one.
_Avoid_: bot approval

**Confirmed**:
An in-scope review finding the run judges valid, whatever verdict word the reviewing skill used.
_Avoid_: accepted, kept

**Wrong**:
An in-scope review finding the run judges invalid, whatever verdict word the reviewing skill used.
_Avoid_: declined, dropped

**Outstanding**:
The section of the pull request description listing what the run leaves for the human, such as out-of-scope findings, findings the reviewers left as questions for the author or never decided, what remained open when the run took the cap path, and a CI after ready that was red or pending.
_Avoid_: open items; not "follow-up", which is the issue raised for an out-of-scope finding

**Out-of-scope finding**:
A real review finding that reaches past the handoff document's acceptance criteria, recorded under Outstanding instead of fixed; a security finding in code that predates the diff is the exception, and is never written to GitHub.
_Avoid_: scope creep

#### Modes

**Mode**:
How much a human takes part in a run: `afk`, `semi` or `hitl`. For the mode gate they are ordered `afk` < `semi` < `hitl`, by how much the human sees before implementation starts.
_Avoid_: level, autonomy setting

**`afk`**:
The mode with no human present: judgment calls are decided the reversible way and logged, and neither triage nor a phase boundary stops for review.

**`semi`**:
The mode where decisions are provisional and the run stops at triage and at each phase boundary with a batch of its decisions and what is outstanding. Triage never recommends it.

**`hitl`**:
The mode with the human present at triage, resolving every open question before implementation; after triage it runs like `afk`.

**Mode mismatch**:
The halt that occurs when triage recommends a stricter mode than the one requested; `--force` overrides it.
_Avoid_: mode conflict, mode error

**Mode gate**:
The triage step that compares the recommended mode with the requested one and raises a mode mismatch when the recommendation is stricter.
_Avoid_: gate (unqualified)

# Handoff and pickup

The vocabulary of `/handoff` and `/pickup`: how one Claude Code session hands unfinished work to another, and how the receiving session drives it to a pull request a human can review.

## Language

### Handoff and run

**Handoff document**:
A file that compacts one session into what another agent needs to continue its work.
_Avoid_: handoff doc, handoff file, brief

**Run**:
One execution of `/pickup` against one handoff document, ending in a reviewed pull request or a stop.
_Avoid_: session, job, pickup session

**Resume**:
A run that finds the pull request an earlier run of the same handoff document opened and re-enters at the phase that pull request's description records.
_Avoid_: restart, retry

**Phase controller**:
The written procedure in `skills/pickup/SKILL.md` that decides which phase runs next, enforces each phase's done condition and the caps, and says where a resume re-enters. It is prose a model follows, not a program.
_Avoid_: orchestrator, runner

**Preflight**:
The script that checks a run's mechanical preconditions (tool access, tree and branch state, whether the run already has a pull request) and reports what blocks it.
_Avoid_: gate script, pre-check

### Phases

**Phase**:
One of the six numbered stages of a run: triage (0), branch (1), implement (2), validate (3), review cycle (4), hand back (5).
_Avoid_: step, stage

**Phase boundary**:
The point where a phase's done condition is met and the next phase is about to start.
_Avoid_: checkpoint, transition

**Review cycle**:
One pass of the bot review loop to a clean result, followed by one adversarial review. The bot loop's own rounds happen inside a cycle.
_Avoid_: round, iteration

**Hand back**:
The final phase: confirm CI, post the review guidance, mark the pull request ready, request a reviewer, and print the summary.
_Avoid_: handover, wrap-up

### Triage

**Triage**:
Phase 0: reading the handoff document, fixing a verification method for each acceptance criterion, classifying every open question, and recommending a mode.
_Avoid_: assessment, intake

**Triage file**:
The artifact written beside the handoff document as soon as preflight returns, recording the preflight result, classifications and blockers. It survives a run that never opens a pull request.
_Avoid_: triage record, triage log

**Open question**:
Something the handoff document leaves undecided. Each one is classed as a hard blocker or a judgment call.
_Avoid_: unknown, ambiguity

**Judgment call**:
An open question the run decides itself by building the cheaper option to reverse, then records in the Decisions Log.
_Avoid_: decision point, soft decision

**Hard blocker**:
An open question, or a property of the task itself, that stops the run in every mode; `--force` does not reach it. Preflight reports some of them.
_Avoid_: blocker (unqualified), showstopper

**Decisions Log**:
The table in a pull request description recording each judgment call: what was chosen, what was rejected, why, and where in the diff it shows.
_Avoid_: decision log, Decisions log, decision record

### Modes

**Mode**:
How much a human takes part in a run: `afk`, `semi` or `hitl`, ordered by strictness `afk` < `semi` < `hitl`.
_Avoid_: level, autonomy setting

**`afk`**:
The mode with no human present: open questions are decided the reversible way and logged, and the run stops only at a hard blocker or a cap.

**`semi`**:
The mode where decisions are provisional and the run stops at triage and at each phase boundary with a batch of what it decided. Triage never recommends it.

**`hitl`**:
The mode with the human present at triage, resolving every open question before implementation; after triage it runs like `afk`.

**Mode mismatch**:
The halt that occurs when triage recommends a stricter mode than the one requested; `--force` overrides it.
_Avoid_: mode conflict, mode error

**Mode gate**:
The triage step that compares the recommended mode with the requested one and raises a mode mismatch when the recommendation is stricter.
_Avoid_: gate (unqualified)

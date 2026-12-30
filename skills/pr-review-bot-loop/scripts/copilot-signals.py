#!/usr/bin/env python3
"""Report Copilot's loop-terminating signals for one PR.

Usage: copilot-signals.py <owner> <repo> <pr-number>

Answers the two signals that decide whether the bot loop terminates, and prints
the corroborating detail for the rest.

Exit status is the three-state `landed? + suppressed?` result:

    0  clean            current review at head, no inline comments, nothing suppressed
    1  triage-required  current review at head withheld or posted findings
    2  not-applicable   no current review at head; re-request, or wait if one is
                        pending
    3  error            the query or the arguments failed; no verdict

`landed?` and `suppressed?` cannot be answered independently: with no review at
head there is nothing to suppress, so a head-scoped suppressed check reports the
same zero for "clean" and for "never reviewed". Exit 2 keeps them distinct.

A review at head is not always the current one. Re-requesting without a push
leaves the previous review at head until the new one lands, so a review counts
only when no Copilot request is pending and it was submitted after the latest
Copilot request event. With no Copilot request event in a complete timeline, the
pending check alone decides; a truncated window holding none decides nothing and
reads not-applicable.

Copilot's review reads the PR description, and a stale one produces findings on
its own. Fixing one there changes no commit, so head-scoping cannot see it. A
review also does not count when the description changed at or after the latest
Copilot request (at or after the review itself when there is no request event).
A title rename counts the same way, to be safe; it does not move `lastEditedAt`,
so renames are read from their own timeline events.

Inline comments fold into exit 1 alongside suppressed ones so that exit 0 is safe
to read as "terminate". Both need the same loop action; the printout separates
them.

A `ccr-overview-vN` body can carry a finding in neither place: in the headline
verdict or its sentence, in a "Review findings" list, or in a vote-tagged mention
in the per-file table. Those fold into exit 1 too and print as `body_only=N` and
`headline="..."`. Only the known-clean verdict, with nothing else in the body,
stays clean; an unknown verdict, an unreadable layout, or a marker version other
than the verified one is triage-required.

Known bound: the query reads the newest 50 reviews. Each thread reply posted over
REST adds an author-authored review artifact, so a PR that accumulated more than
50 of them after its head review would push that review out of the window and
report not-applicable. Reaching it takes 50-plus replies with no push in between,
roughly ten times anything measured, and the loop's round cap bounds the outcome
to a wrong report rather than a hang.

It also reads the newest 50 review-request events, for any reviewer. A PR whose
newest 50 hold none of Copilot's reports the request time as unknown and reads
not-applicable. That clears itself: the re-request it prescribes puts a Copilot
event back into the window.

Anyone's edit counts, a bot's included. A bot that rewrites the description after
every review keeps the review at head stale, so the loop re-requests until its
round cap and reports there; it never reads that state as clean.
"""
import json
import re
import subprocess
import sys

CLEAN, TRIAGE_REQUIRED, NOT_APPLICABLE, ERROR = 0, 1, 2, 3

QUERY = """
query($owner:String!, $repo:String!, $number:Int!) {
  repository(owner:$owner, name:$repo) {
    pullRequest(number:$number) {
      headRefOid
      lastEditedAt
      reviewRequests(first:20) {
        nodes { requestedReviewer { __typename ... on Bot { login } ... on User { login } } }
      }
      reviews(last:50) {
        nodes {
          author { __typename login }
          submittedAt
          commit { oid }
          comments { totalCount }
          body
        }
      }
      timelineItems(itemTypes:[REVIEW_REQUESTED_EVENT], last:50) {
        filteredCount
        nodes {
          ... on ReviewRequestedEvent {
            createdAt
            requestedReviewer { __typename ... on Bot { login } ... on User { login } }
          }
        }
      }
      titleRenames: timelineItems(itemTypes:[RENAMED_TITLE_EVENT], last:1) {
        nodes { ... on RenamedTitleEvent { createdAt } }
      }
    }
  }
}
"""

# Copilot's login differs by surface: `copilot-pull-request-reviewer` in GraphQL,
# `copilot-pull-request-reviewer[bot]` in REST, and plain `Copilot` in the
# re-request response. A filter built by equality against any one of them
# silently never matches, which presents as a review that never lands.
COPILOT = re.compile(r"copilot", re.IGNORECASE)


def is_copilot(actor):
    """Whether a GraphQL actor (a review author, or a requested reviewer) is Copilot.

    Two independent conditions. Requiring __typename Bot excludes a human
    collaborator whose login happens to contain "copilot", and the login match
    stays a loose substring on purpose: the bot's login differs across API
    surfaces, and anchoring it would trade a false positive for a false negative
    on any future surface, which presents as a review that never lands.

    Known false positive: Copilot's coding agent (`copilot-swe-agent`) is also a
    Bot with "copilot" in its login, and its thread replies create review
    artifacts that read here as reviewer verdicts.
    """
    # TODO: exclude Copilot's coding agent from the reviewer match (#151)
    actor = actor or {}
    return actor.get("__typename") == "Bot" and bool(COPILOT.search(actor.get("login") or ""))


# Copilot marks withheld findings with a labelled, parenthesised count, but it
# has moved that label between surfaces. It has been the <summary> text
# ("Suppressed comments (N)", "Comments suppressed due to low confidence (N)")
# and, more recently, a heading inside a generic "<summary>Review details</summary>"
# block. Match the label plus its count anywhere in the <details> block, not only
# in the <summary>, or the newer layout parses as "no suppressed block", returns
# CLEAN, and the loop terminates on findings it never read.
#
# The label is matched tightly: the "suppressed comments" / "comments suppressed"
# phrase adjacent to a parenthesised count, never a bare /suppress/. Copilot's
# per-file overview restates each changed file's description, so a PR that is
# *about* suppressing something (e.g. a global error alert) puts the word
# "suppress" in an otherwise clean block; a loose match fires on it. Expect the
# phrasing to drift again, so the no-count variant still flags an unparsable
# label as undeclared rather than skipping it.
SUPPRESSED_LABEL = re.compile(
    r"(?:comments?\s+suppressed|suppressed\s+comments?)[^\n(]*\((\d+)\)",
    re.IGNORECASE,
)
SUPPRESSED_LABEL_NO_COUNT = re.compile(
    r"comments?\s+suppressed|suppressed\s+comments?", re.IGNORECASE
)
# The <details> container is drift-hardened for the same reason. Attributes
# (<details open>) or different casing would otherwise parse as "no block", which
# returns CLEAN on withheld findings. The floor of matching HTML with a regex is a
# quoted attribute containing ">"; not worth chasing, and it fails toward CLEAN,
# so the count mismatch below is what catches it.
#
# Deliberately NOT here: a body-level backstop treating /suppress/i anywhere in
# the body as triage. Copilot's overview table restates each changed file's
# description, so on a PR that mentions suppression the phrase appears in a
# genuinely clean review body. That backstop was measured firing on this repo's
# own clean rounds, which is a loop with no fixed point: worse than the early
# termination it would be trying to prevent. Scoping the label to a <details>
# block and requiring the tight phrase plus count is what keeps a
# "suppress"-mentioning PR from self-triaging.
DETAILS_BLOCK = re.compile(
    r"<details[^>]*>\s*<summary[^>]*>(?P<summary>.*?)</summary>(?P<inner>.*?)</details>",
    re.DOTALL | re.IGNORECASE,
)
# A non-greedy DETAILS_BLOCK stops at the first nested </details>, so a block that
# contains nested detail children is not matched as a unit: its later children are
# iterated on their own. For the overview that leaks a resolved section's nested
# findings into the count, so its ranges are walked with a depth counter instead,
# keeping each top-level <details> whole.
DETAILS_TAG = re.compile(r"<details\b|</details>", re.IGNORECASE)
DETAILS_OPEN = re.compile(r"<details\b", re.IGNORECASE)
SUMMARY_TAG = re.compile(r"<summary[^>]*>(?P<summary>.*?)</summary>", re.DOTALL | re.IGNORECASE)


def _top_level_detail_ranges(text):
    """Yield (start, end) for each balanced top-level <details>...</details> span.

    Nested children fall inside their parent's span, never their own, so an excluded
    parent carries its whole subtree. An unbalanced tail (a parent whose close is
    missing) yields nothing for that parent, which keeps its content in the countable
    text and so fails toward triage rather than dropping findings.
    """
    depth, start = 0, None
    for tag in DETAILS_TAG.finditer(text):
        if tag.group().lower().startswith("<details"):
            if depth == 0:
                start = tag.start()
            depth += 1
        elif depth > 0:
            depth -= 1
            if depth == 0:
                yield start, tag.end()


def top_level_details(text):
    """Yield (full_text, summary) for each top-level <details> block.

    The summary is the block's OWN, which must appear before any nested <details>.
    A nested child's summary is not borrowed: an outer block with no summary of its
    own reports an empty one (and so fails closed) rather than a nested "Resolved"
    summary that would wrongly exclude the whole outer block.
    """
    for start, end in _top_level_detail_ranges(text):
        block = text[start:end]
        opens = [m.start() for m in DETAILS_OPEN.finditer(block)]
        first_nested = opens[1] if len(opens) > 1 else len(block)
        summary = SUMMARY_TAG.search(block)
        yield block, (summary.group("summary") if summary and summary.start() < first_nested else "")


def strip_top_level_details(text):
    """`text` with every top-level <details> span removed, children included."""
    out, last = [], 0
    for start, end in _top_level_detail_ranges(text):
        out.append(text[last:start])
        last = end
    out.append(text[last:])
    return "".join(out)
# Inside the block each real finding is a bold file path ("**path/to/file.ext**"
# or "**path/to/file.ext:line**"). Requiring a dotted extension separates the
# findings from the block's own bold metadata rows ("**Files reviewed:**",
# "**Previously missed (N)**"), which share the bold markup but are not paths.
FINDING = re.compile(
    r"\*\*(?P<file>[^\s*]+\.[A-Za-z0-9]+(?::\d+)?)\*\*\s*(?P<text>.*?)(?=\n\s*\*\*|\Z)",
    re.DOTALL,
)


def parse_suppressed(body):
    """Return (declared_count, [(file, text), ...], [summary_labels], undeclared).

    `undeclared` is True when any suppressed block declared no parsable count.
    It is tracked separately from the running total because summing across
    blocks would otherwise erase it: an undeclared block followed by one
    declaring (0) collapses to a count of 0, and silent-zero is the failure this
    whole signal exists to prevent.
    """
    count = None
    findings = []
    labels = []
    undeclared = False
    for block in DETAILS_BLOCK.finditer(body):
        # The label may live in the <summary> (older layout) or in the block body
        # (the "Review details" layout), so search the whole block, not the summary.
        text = block.group(0)
        with_count = SUPPRESSED_LABEL.search(text)
        no_count = SUPPRESSED_LABEL_NO_COUNT.search(text)
        if with_count:
            labels.append(" ".join(with_count.group(0).split()))
            count = (count or 0) + int(with_count.group(1))
        elif no_count:
            labels.append(" ".join(no_count.group(0).split()))
            undeclared = True
        else:
            continue
        for finding in FINDING.finditer(block.group("inner")):
            finding_text = " ".join(finding.group("text").split())
            if finding_text:
                findings.append((finding.group("file").strip(), finding_text))
    return count, findings, labels, undeclared


# The overview layout (`<!-- ccr-overview-v2 -->`) reports findings in places that are
# neither an inline comment nor a suppressed block: the headline verdict and its
# sentence, a "Review findings" bullet list, vote-tagged mentions in the per-file
# table, and `Open`/`Previously missed` blocks. Each was observed reading CLEAN with a
# real concern in it, including under a green verdict. So the parse fails closed on
# every one of them: a verdict off the allow-list, a sentence off the allow-list, an
# unknown layout version, an unreadable count, or any counted finding in the body is
# triage-required. Only the known-clean verdict and sentence, with nothing else in the
# body, is clean. Both allow-lists hold what a genuinely clean review was observed to
# say; grow them as further clean samples are captured.
OVERVIEW_MARKER = re.compile(r"<!--\s*ccr-overview-(?P<version>v\d+)\s*-->")
VERIFIED_OVERVIEW_VERSION = "v2"
CLEAN_VERDICTS = {"approval recommended"}
VERDICT_HEADING = re.compile(r"^###[ \t]+(?P<heading>.+?)[ \t]*$", re.MULTILINE)
# The metadata rows under the heading, skipped (with fullmatch) when locating the
# sentence. The whole line must be the label plus its own tight value, so prose
# appended to a row ("**Review effort:** Lite - a concern remains.") is not matched
# as a prefix and hidden; it stays prose and reaches the allow-list. A leading run of
# non-word, non-`*` characters allows a badge emoji or "- " before the label. Values
# are tight (a single effort token, a count or None, a number, an N/M ratio) so no
# clause can ride along. An unrecognised row fails to match and fails closed.
METADATA_LINE = re.compile(
    r"[^\w*\n]*\*\*(?:"
    r"Review\s+effort(?:\s+level)?:\*\*\s*\S+"
    r"|Findings:\*\*\s*(?:\d+(?:\s+[A-Za-z]+)?|None)(?:\s*<[^>]*>)*"
    r"|Comments\s+generated:\*\*\s*\d+"
    r"|Files\s+reviewed:\*\*\s*\d+/\d+(?:\s+changed\s+files?)?"
    r")\s*",
    re.IGNORECASE)
# The headline sentence can carry a finding that appears nowhere else: a green
# "Approval recommended" verdict with `Findings: None` and no blocks has still read
# "only a minor test naming nit remains." So the sentence is load-bearing and cannot
# be ignored. It also cannot be classified by rule: an earlier version scanned it for
# concern words with negation, coordination, subordination and resolution handling,
# and Copilot produced a new sentence shape that fooled it every round, several of
# them regressions the previous round's fix introduced. Regex cannot do the reference
# resolution this needs, and the failures were all fail-open (a real leftover reading
# clean), which is the exact failure the loop exists to prevent.
#
# So the sentence is matched against an allow-list of human-verified clean sentences
# instead, and anything else is triage-required. This fails closed: a novel clean
# sentence costs one human read and a disposition, never a missed finding. Match is
# normalised for case, surrounding whitespace and trailing punctuation; an empty
# sentence (verdict plus metadata only) carries no claim and is clean on its own,
# since the structural counts below still run. Grow the set as clean samples appear.
CLEAN_SENTENCES = {
    "the changes are fully reviewed, tested, and have no unresolved blocking issues",
}
# The value must end at the line or markup boundary, not just be followed by
# whitespace: a trailing-whitespace lookahead accepts appended prose ("None A
# boundary case remains.") as a clean declaration, and the same line is then skipped
# as metadata so the concern never reaches the allow-list. A count may carry one
# severity word ("2 moderate", "0 low"); anything more, a decimal, or glued text
# fails to parse and falls through to triage. MULTILINE so `$` is the line end.
DECLARED_FINDINGS = re.compile(
    r"\*\*Findings:\*\*[ \t]*(?:(?P<count>\d+)(?:[ \t]+[A-Za-z]+)?|(?P<none>none))[ \t]*(?=<|$)",
    re.IGNORECASE | re.MULTILINE)
OPEN_COUNT = re.compile(r"\bOpen\s*\((\d+)\)", re.IGNORECASE)
# A standalone block of findings in code the review says did not change. It has no
# inline thread and no vote tag, so under a green headline it is the only place the
# finding appears.
PREVIOUSLY_MISSED = re.compile(r"\bPreviously\s+missed\s*\((\d+)\)", re.IGNORECASE)
# The same two labels with no readable number. A summary that names one of them
# but gives no count is not zero findings, it is a count that could not be read.
OPEN_LABEL = re.compile(r"^\W*Open\b", re.IGNORECASE)
PREVIOUSLY_MISSED_LABEL = re.compile(r"\bPreviously\s+missed\b", re.IGNORECASE)
# Scoped to Copilot's observed label, not a bare `resolved`: this is the only
# matcher that EXCLUDES a block from the count, so a loose match drops a whole
# <details> subtree and fails open (a live finding in a block whose summary merely
# mentions "resolved" reads CLEAN). A narrower label can only count more blocks,
# never fewer, so an unrecognised resolved phrasing fails closed (over-triage).
RESOLVED_LABEL = re.compile(r"resolved\s+since\s+last\s+review", re.IGNORECASE)
REVIEW_FINDINGS_LIST = re.compile(r"\*\*Review findings:\*\*[ \t]*\n(?P<items>(?:[ \t]*[-*][ \t]+.*(?:\n|$))+)")
VOTE_TAG = re.compile(r"\((\d+)\s+votes?\)", re.IGNORECASE)


def normalise_sentence(sentence):
    """Lowercase, collapse whitespace, strip surrounding quotes and trailing marks."""
    return " ".join(sentence.split()).strip().strip('"\'').casefold().rstrip(".!?")


class Overview:
    """What an overview-layout body says outside inline comments and suppressed blocks.

    `body_only` is approximate in both directions. Inline comments and `Open (N)`
    account for some findings, but one finding can become several inline comments,
    so the subtraction can hide a body-only finding while inline comments exist;
    and a finding repeated within one section can be counted more than once. The
    verdict depends only on whether it is non-zero, and inline comments already
    require triage, so the case it exists for, zero inline comments, is the one
    where it is tightest.
    """

    def __init__(self, verdict, sentence, declared, open_count, body_only, reasons):
        self.verdict = verdict
        self.sentence = sentence
        self.declared = declared
        self.open_count = open_count
        self.body_only = body_only
        self.reasons = reasons


# The notice is the whole body's opening, so prose that merely quotes the phrase is
# an unrecognised body, not a refusal.
REFUSAL = re.compile(r"copilot was unable to review\b", re.IGNORECASE)
# The older "## Pull request overview" summary: a clean one has a table and no block.
OLD_OVERVIEW_HEADING = re.compile(r"^#+\s*Pull request overview\s*$",
                                  re.IGNORECASE | re.MULTILINE)


def classify_unreviewed_body(body):
    """Say whether a review body with no overview marker shows the bot reviewed nothing.

    Returns None for an empty body (a clean review with nothing to say), for an
    overview-marker body, and for a body in a known older layout (a complete
    `<details>` block or the old overview heading), which the other parses read.
    Of the rest, "refusal" is the bot's own notice at the start of the body (a
    quota or error refusal posts a COMMENTED review at head) and "unrecognised" is
    any other text. A refusal is checked before layouts, so a notice followed by a
    block is still a refusal. Either one read as clean is a silent zero.
    """
    text = body.strip()
    if not text or OVERVIEW_MARKER.search(text):
        return None
    if REFUSAL.match(text):
        return "refusal"
    if DETAILS_BLOCK.search(text) or OLD_OVERVIEW_HEADING.search(text):
        return None
    return "unrecognised"


def _strip_emoji_prefix(heading):
    return re.sub(r"^[^\w]+", "", heading).strip()


def parse_overview(body, inline):
    """Return an Overview for a `ccr-overview-vN` body, or None for any other body.

    `reasons` is empty only when the headline is on the clean allow-list and
    nothing else in the body carries a finding. Every other outcome, including a
    layout this parser cannot read, carries a reason: a parse that cannot tell is
    triage-required, never clean.
    """
    marker = OVERVIEW_MARKER.search(body)
    if not marker:
        return None
    text = body[marker.end():]
    top_level = strip_top_level_details(text)
    reasons = []

    heading = VERDICT_HEADING.search(top_level)
    verdict, prose = None, []
    if heading:
        verdict = _strip_emoji_prefix(heading.group("heading"))
        # Collect every prose paragraph after the heading, not just the first: a
        # concern can sit in a paragraph after the allow-listed sentence, and reading
        # only the first lets it clear. Only the known metadata labels are skipped (a
        # paragraph whose every line is a recognised `**Label:**` row); anything else,
        # including bold or markup-wrapped prose ("**A boundary case remains.**"), is
        # prose and must reach the allow-list rather than being skipped as formatting.
        paragraphs = [p.strip() for p in re.split(r"\n\s*\n", top_level[heading.end():]) if p.strip()]
        for paragraph in paragraphs:
            lines = [line.strip() for line in paragraph.splitlines() if line.strip()]
            if lines and all(METADATA_LINE.fullmatch(line) for line in lines):
                continue
            prose.append(" ".join(paragraph.split()))
    sentence = " ".join(prose)

    declared_match = DECLARED_FINDINGS.search(top_level)
    declared = None
    if declared_match:
        declared = int(declared_match.group("count")) if declared_match.group("count") else 0

    open_count = None
    previously_missed = 0
    unreadable_counts = []
    counted_blocks = []
    malformed_block = False
    # Each top-level block is read by its own <summary>, and a resolved one is dropped
    # whole (nested children included) so none of its vote tags leaks into the count.
    for block, summary in top_level_details(text):
        if not summary.strip():
            # A top-level block with no readable <summary> cannot be classified, and
            # strip_top_level_details drops its text from the sentence, so a concern
            # inside it would vanish. Fail closed rather than treat it as benign.
            malformed_block = True
            continue
        missed_match = PREVIOUSLY_MISSED.search(summary)
        if missed_match:
            # Do not trust the declared count over the block's own entries: a "(0)"
            # label on a block that still nests findings is a silent zero. Count the
            # nested detail entries (all <details> inside, less this outer one) and
            # take the larger.
            nested = max(0, len(DETAILS_OPEN.findall(block)) - 1)
            previously_missed += max(int(missed_match.group(1)), nested)
        elif PREVIOUSLY_MISSED_LABEL.search(summary):
            unreadable_counts.append("Previously missed")
        open_match = OPEN_COUNT.search(summary)
        if open_match:
            open_count = (open_count or 0) + int(open_match.group(1))
        elif OPEN_LABEL.search(re.sub(r"<[^>]+>", "", summary)):
            unreadable_counts.append("Open")
        # Resolved threads keep their vote tags. They were triaged in an earlier
        # round, so counting them keeps every clean round dirty forever.
        if not RESOLVED_LABEL.search(summary):
            counted_blocks.append(block)
    countable = strip_top_level_details(text) + "\n" + "\n".join(counted_blocks)

    # The list and the per-file table can restate the same finding, so summing
    # them, or counting every vote tag in the body, counts it twice. Count each
    # section on its own and take the larger: a lower bound on distinct findings
    # that never double-counts across sections and does not assume the list is
    # complete. A finding repeated within the table can still overcount; the
    # verdict depends only on whether the number is non-zero.
    list_match = REVIEW_FINDINGS_LIST.search(countable)
    if list_match:
        list_items = len(re.findall(r"^[ \t]*[-*][ \t]+", list_match.group("items"), re.MULTILINE))
        outside_list = countable[:list_match.start()] + countable[list_match.end():]
    else:
        list_items, outside_list = 0, countable
    body_findings = max(list_items, len(VOTE_TAG.findall(outside_list)))
    body_only = max(0, body_findings - max(open_count or 0, inline)) + previously_missed

    # Parsed best-effort, never trusted: a later version can move findings
    # somewhere this parser does not read, so its headline cannot clear a review.
    if marker.group("version") != VERIFIED_OVERVIEW_VERSION:
        reasons.append(f"overview layout {marker.group('version')} is not the verified "
                       f"{VERIFIED_OVERVIEW_VERSION}")
    if verdict is None:
        reasons.append("an overview body with no parsable headline")
    elif verdict.casefold().rstrip(".!") not in CLEAN_VERDICTS:
        reasons.append(f'headline verdict "{verdict}" is not a known-clean verdict')
    elif any(normalise_sentence(p) not in CLEAN_SENTENCES for p in prose):
        reasons.append("the headline sentence is not a known-clean sentence")
    # A declaration that is missing, or says something other than a count or "None",
    # parses to the same value as no declaration. Left alone that is a silent zero:
    # the one number the review states about itself cannot be read, and the verdict
    # would clear on the strength of the headline alone.
    if declared_match is None:
        reasons.append("no parsable Findings declaration")
    for label in unreadable_counts:
        reasons.append(f"a {label} block with no parsable count")
    if malformed_block:
        reasons.append("a details block with no readable summary")
    if declared:
        reasons.append(f"declares {declared} finding{'s' if declared != 1 else ''}")
    if open_count:
        reasons.append(f"lists {open_count} open")
    if body_only:
        reasons.append(f"{body_only} body-only finding{'s' if body_only != 1 else ''}")
    # The old sentence/count cross-check is gone with the prose scanner: a sentence
    # stating a count ("Three unresolved issues ...") is not on the clean allow-list,
    # so it already triages on the sentence reason above.
    return Overview(verdict, sentence, declared, open_count, body_only, reasons)


def fetch(owner, repo, number):
    result = subprocess.run(
        ["gh", "api", "graphql", "-f", f"query={QUERY}",
         "-f", f"owner={owner}", "-f", f"repo={repo}", "-F", f"number={number}"],
        capture_output=True, text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "gh api graphql failed")
    payload = json.loads(result.stdout)
    if payload.get("errors"):
        raise RuntimeError(json.dumps(payload["errors"]))
    repository = (payload.get("data") or {}).get("repository")
    if repository is None:
        # GitHub returns NOT_FOUND in `errors` for a missing or unreadable repo,
        # so this is caught above in practice. The guard exists because the exit
        # status is the interface: without it the message is a bare "'NoneType'
        # object is not subscriptable", which says nothing about what to fix.
        raise RuntimeError(f"cannot read {owner}/{repo}: no such repository, or no access")
    return repository["pullRequest"]


# The request window held events but none of Copilot's, so whether one exists
# outside it is unknown. Its own value, not None: None means "never requested",
# and reading a truncated window as that would clear a stale review.
UNKNOWN = object()


def latest_copilot_request(timeline):
    """Return the newest Copilot request time, None if there is none, or UNKNOWN.

    The query fetches the newest events, so a Copilot request found in the window
    is the latest one. Finding none proves there is none only when the window holds
    every event; otherwise the answer is UNKNOWN.
    """
    times = [node["createdAt"] for node in timeline["nodes"]
             if is_copilot(node.get("requestedReviewer"))]
    if times:
        return max(times)
    if timeline["filteredCount"] > len(timeline["nodes"]):
        return UNKNOWN
    return None


def latest_description_edit(pr):
    """Return the newest description edit or title rename time, or None if neither."""
    times = [node["createdAt"] for node in pr["titleRenames"]["nodes"]]
    if pr["lastEditedAt"]:
        times.append(pr["lastEditedAt"])
    return max(times) if times else None


NO_SUBMIT_TIME = "with no submit time"


def main():
    if len(sys.argv) != 4:
        print(__doc__.strip(), file=sys.stderr)
        return ERROR
    try:
        # The query declares number as Int!, so coerce here rather than letting a
        # bad argument surface as a GraphQL type error from two layers down.
        number = int(sys.argv[3])
    except ValueError:
        print(f"ERROR: pr-number must be an integer, got {sys.argv[3]!r}", file=sys.stderr)
        return ERROR
    pr = fetch(sys.argv[1], sys.argv[2], number)
    if pr is None:
        raise RuntimeError(f"no pull request {number} in {sys.argv[1]}/{sys.argv[2]}")

    head = pr["headRefOid"]
    print(f"head {head}")

    # GraphQL is the only surface that shows a pending Copilot request. Both
    # `gh pr view --json reviewRequests` and REST /requested_reviewers return
    # empty while one is outstanding, so an adapter reading either double-requests.
    # A human collaborator whose login contains "copilot" would otherwise read as
    # a pending bot request, which parks the loop in wait instead of re-requesting.
    # TODO: detect a full reviewRequests page, which can hide Copilot's request (#191)
    pending = [
        node["requestedReviewer"]["login"]
        for node in pr["reviewRequests"]["nodes"]
        if is_copilot(node["requestedReviewer"])
    ]
    print(f"pending {pending if pending else 'none'}")

    latest_request = latest_copilot_request(pr["timelineItems"])
    if latest_request is UNKNOWN:
        timeline = pr["timelineItems"]
        print(f"requested UNKNOWN (no Copilot request among the newest "
              f"{len(timeline['nodes'])} of {timeline['filteredCount']})")
    else:
        print(f"requested {latest_request or 'none'}")
    latest_edit = latest_description_edit(pr)
    print(f"edited {latest_edit or 'none'}")

    at_head = None
    at_head_submitted = ""
    for review in pr["reviews"]["nodes"]:
        # Our own `:zap:` thread replies create author-authored COMMENTED review
        # artifacts with empty bodies. Only Copilot's reviews are verdicts.
        if not is_copilot(review["author"]):
            continue
        oid = (review["commit"] or {}).get("oid")
        count, findings, labels, undeclared = parse_suppressed(review["body"] or "")
        inline = review["comments"]["totalCount"]
        overview = parse_overview(review["body"] or "", inline)
        body_kind = classify_unreviewed_body(review["body"] or "")
        where = "AT HEAD" if oid == head else f"at {oid[:7] if oid else 'unknown'}"
        if not labels:
            shown = "none"
        elif undeclared and count is None:
            shown = f"UNDECLARED via {labels}"
        elif undeclared:
            shown = f"{count} declared plus an undeclared block via {labels}"
        else:
            shown = f"{count} via {labels}"
        body_only = "n/a" if overview is None else overview.body_only
        print(f"\n=== review {review['submittedAt'] or NO_SUBMIT_TIME} {where} "
              f"inline={inline} suppressed={shown} body_only={body_only}")
        if overview is not None:
            # A headline-only concern has no thread and no suppressed block, so an
            # exit 1 caused by it alone is unreadable without the sentence.
            if overview.verdict is None:
                print("  headline=UNPARSABLE")
            else:
                headline = f"{overview.verdict}: {overview.sentence}" if overview.sentence else overview.verdict
                print(f'  headline="{headline[:300]}"')
        for path, text in findings:
            print(f"  - {path}: {text[:300]}")
        # Only meaningful when every block declared a count; with a mixed body
        # `count` sums the declared blocks while `findings` spans all of them,
        # so the comparison would warn spuriously.
        if not undeclared and count is not None and len(findings) != count:
            print(f"  WARNING: declared {count}, parsed {len(findings)}; "
                  f"read the review body directly")
        # A head can carry more than one review (re-requested without pushing), and
        # PullRequest.reviews takes no orderBy argument, so the connection's order is
        # not a contract. Decide on the most recently submitted one explicitly.
        submitted = review["submittedAt"] or ""
        if oid == head and submitted >= at_head_submitted:
            at_head = (inline, count, labels, len(findings), undeclared,
                       overview.reasons if overview else [], body_kind)
            at_head_submitted = submitted

    # Only the review at head decides the loop. A historical review's suppressed
    # block was already triaged and fixed, but it stays in the PR forever, so a
    # detector scanning every review never reaches clean. That failure presents
    # as progress, which makes it worse than terminating early.
    if at_head is None:
        if pending:
            print("\nNOT APPLICABLE: no Copilot review at head, and a Copilot request is "
                  "pending. Wait for the review.")
        else:
            print("\nNOT APPLICABLE: no Copilot review at head. Copilot does not "
                  "re-review on push, so this is silent abandonment, not clean. "
                  "Nothing is pending: re-request.")
        return NOT_APPLICABLE
    # The freshness checks below return before the body is classified, and a stale or
    # edited-after review would then read as an ordinary "re-request". Name a refusal
    # or unrecognised body first, so no path hides that the head was never reviewed.
    if at_head[6] == "refusal":
        print("\nNOTE: the review body at head is a refusal notice (for example a quota "
              "limit): no bot reviewed the head, and a retry does not clear its cause.")
    elif at_head[6] == "unrecognised":
        print("\nNOTE: the review body at head is not a recognised review: the head is "
              "unverified, not proven unreviewed.")
    # A re-request with no push leaves the previous review at head. It answers an
    # earlier request, so its verdict is not the one being waited for. The pending
    # flag and the request timeline are separate surfaces, and the review counts
    # only when both agree it is current: a flag that never clears costs waits up
    # to the round cap, while trusting either surface alone reads a stale review as
    # current whenever the other one is right.
    if pending:
        # The flag alone cannot show the review is stale. Saying so when no request
        # event is newer than the review, or the window cannot tell, matters at
        # max_rounds: it is the only hint that the flag itself may be stuck. Never
        # "re-request" here: that is the double-request trap.
        stale_flag = ("the flag may be stale. Wait for the new review; if it is still "
                      "pending at max_rounds, report the pending request: it may still "
                      "be in flight.")
        if latest_request is UNKNOWN:
            reason = ("and the truncated request window cannot show which request the "
                      f"review at head answers; {stale_flag}")
        elif latest_request is not None and not at_head_submitted:
            reason = ("and the review at head has no submit time, so it cannot be "
                      f"ordered against the latest request; {stale_flag}")
        # A tie counts as no newer event: one-second timestamps cannot order it.
        elif latest_request is None or at_head_submitted >= latest_request:
            reason = ("but no Copilot request event is newer than the review at head, so "
                      f"{stale_flag}")
        else:
            reason = "so the review at head answers an earlier one. Wait for the new review."
        print(f"\nNOT APPLICABLE: a Copilot request is pending, {reason}")
        return NOT_APPLICABLE
    if latest_request is UNKNOWN:
        print("\nNOT APPLICABLE: the request window holds no Copilot request but is "
              "truncated, so the review at head cannot be matched to one. Nothing is "
              "pending: re-request.")
        return NOT_APPLICABLE
    # Strict: timestamps have one-second resolution, so a tie cannot be ordered.
    if latest_request is not None and at_head_submitted <= latest_request:
        print("\nNOT APPLICABLE: the review at head is not newer than the latest Copilot "
              "request, so it answers an earlier one. Nothing is pending: re-request.")
        return NOT_APPLICABLE
    # Copilot may read the description at any point between the request and its
    # review, so an edit in that span counts as unreviewed too. With no request
    # event, the review's own time is the only bound. Ties are stale, as above.
    if latest_request is not None:
        reviewed_before, bound = latest_request, "the latest Copilot request"
    else:
        reviewed_before, bound = at_head_submitted, "the review at head"
    if latest_edit is not None and latest_edit >= reviewed_before:
        print(f"\nNOT APPLICABLE: the PR description or title changed at {latest_edit}, "
              f"not before {bound}, so the review at head may not have read that change. "
              "Nothing is pending: re-request.")
        return NOT_APPLICABLE
    inline, count, labels, parsed, undeclared, overview_reasons, body_kind = at_head
    # A refusal or unrecognised body is not a review of the head: every other signal
    # reads it as one that found nothing. With nothing posted or withheld there is
    # nothing to triage, so the head counts as unreviewed (never exit 1, which the
    # loop can treat as triaged and finish on). Any inline comment or suppressed
    # block that declares findings (a block declaring zero has nothing to triage) means
    # the body is not what it appears: triage.
    if body_kind and not (inline or parsed or undeclared or (labels and count)):
        if body_kind == "refusal":
            print("\nNOT APPLICABLE: Copilot did not review the head; the review at head "
                  "is a refusal notice (for example a quota limit), not a verdict. This is "
                  "neither a clean pass nor a skip: report it, and re-request only if the "
                  "cause may have cleared.")
        else:
            print("\nNOT APPLICABLE: the review body at head is not a recognised review "
                  "and carries no findings, so Copilot may not have reviewed the head. "
                  "Read the body; report it, and re-request only if the cause may have "
                  "cleared.")
        return NOT_APPLICABLE
    if body_kind:
        overview_reasons = overview_reasons + [
            f"the review body is a {body_kind} yet carries findings or a suppressed "
            "block; read it"]
    # Every review on the head commit prints as AT HEAD, including one a later
    # review superseded, so the verdict names the review it was computed from.
    decided_by = f"review {at_head_submitted or NO_SUBMIT_TIME}"
    if not labels:
        withheld = "no suppressed block"
    elif undeclared:
        withheld = "a suppressed block declaring no parsable count"
    elif parsed != count:
        withheld = f"a suppressed block declaring {count} but carrying {parsed}"
    else:
        withheld = f"{count} suppressed"
    # Parsed findings and an undeclared count each decide alongside the declared
    # total, never under it. A block that declares (0) while carrying findings is
    # a silent zero, which is the failure this signal exists to prevent, and it is
    # the assertive kind: the mismatch means the body format moved and the parse
    # is no longer trustworthy in either direction.
    if inline or parsed or undeclared or overview_reasons or (labels and (count is None or count > 0)):
        overview_detail = f"; overview: {'; '.join(overview_reasons)}" if overview_reasons else ""
        print(f"\nTRIAGE REQUIRED ({decided_by}): {inline} inline, {withheld}{overview_detail}.")
        return TRIAGE_REQUIRED
    print(f"\nCLEAN ({decided_by}): the review at head posted nothing and withheld nothing.")
    return CLEAN


if __name__ == "__main__":
    # Every unexpected failure has to land on ERROR. An uncaught exception would
    # exit 1, which is TRIAGE_REQUIRED, so a crash would read to the loop as a
    # verdict. Reporting no verdict is the one thing this script must get right.
    try:
        sys.exit(main())
    except Exception as error:  # noqa: BLE001
        print(f"ERROR: {error}", file=sys.stderr)
        sys.exit(ERROR)

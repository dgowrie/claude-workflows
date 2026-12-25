#!/usr/bin/env python3
"""Report the mechanically checkable preconditions for a `/pickup` run.

Usage: preflight.py --handoff-doc <path> [--cwd <dir>]
                    [--paths <path>... | --paths-from -]

Prints one JSON object of facts on stdout and exits:

    0  clear    no mechanical blocker; the run may proceed to triage
    1  blocked  at least one blocker; `blockers` says which
    2  usage    the arguments were wrong; no facts were gathered
    3  crashed  the script itself failed; `blockers` holds one
                `preflight-crashed` entry and no other facts are reported

`--help` is the one exit 0 that prints usage text rather than JSON.

The point of this script is that `/pickup` runs unattended. A gate that depends
on the model remembering to check is not a gate, so every precondition that can
be settled by looking rather than by reasoning is settled here, once, and
reported as a fact.

The converse bound matters just as much: only mechanically determinable blockers
belong in `blockers`. Whether a handoff document contradicts its linked issue, or
whether a change is irreversible, is model judgment and lives in TRIAGE.md. This
script must never look like it has ruled on those.

Known bounds:

* CODEOWNERS matching follows the gitignore rules GitHub documents: anchoring
  by a leading or inner `/`, directory-only patterns, `*` within one segment,
  `**` across segments, and owner-less rules clearing ownership, with
  last-match-wins. Negation and `[ ]` ranges are treated as GitHub treats
  them, as not working. Under last-match-wins a missed match is not neutral,
  since it hands the path to an earlier rule, which is why the matcher has to
  be faithful rather than conservative. An unreadable CODEOWNERS reports
  `readable: false` rather than an empty owner list.
* The default branch is read from `origin/HEAD`, then from an `origin/main` or
  `origin/master` ref. Only a repo with no remote falls back to a local `main`
  or `master`, then to its current branch; a repo with a remote that resolves
  none of these reports `default-branch-unknown` rather than a guess.
* Resume detection looks for the exact citation line `/pickup` writes, naming
  the handoff document's basename, at the start of the first non-blank line of
  the viewer's own open PR bodies. More
  than one match blocks as `pickup-run-ambiguous` rather than picking one,
  since an abandoned run and two handoffs sharing a basename look the same.
  `/handoff` timestamps its filenames so the second case should not arise.
* The open-PR listing reads one window of `PR_LIST_LIMIT` entries, newest
  first. A repo busy enough to fill it reports `pr-lookup-truncated` rather than
  a possibly incomplete answer, since a resume that cannot see its own pull
  request opens a duplicate.
* A feature branch with no open PR is looked up across every PR state. A
  merged one whose head HEAD is, or is an ancestor of, is reported as
  `branch_pr_merged` (a fact: Phase 1 branches fresh from the default branch);
  one with later commits blocks as `branch-ahead-of-merged-pr` (or
  `branch-ancestry-unknown` when git cannot answer), and a
  closed-unmerged one as `branch-pr-closed`. A resume skips these checks, since
  it leaves the current branch for its own.
* A run whose pull request already merged is found by a search of the
  viewer's merged PRs for the handoff document's basename, then the same exact
  citation test, and blocks as `pickup-run-finished`; a full window blocks as
  `merged-pr-lookup-truncated`. A closed-unmerged run PR does not block, since
  starting again after an abandoned run is legitimate. The host's search index
  decides what the first step sees.
* The repository `gh` targets is resolved before any pull request lookup. A
  mismatch or an unresolved side blocks and skips the lookups, leaving
  `existing_pr`, `current_branch_pr` and `branch_pr_merged` null, since their
  answers would describe another repository.
* A resume drops `detached-head`, `default-branch-ahead` and
  `default-branch-ahead-unknown`, since it checks out the run PR's own branch;
  a failed lookup of that PR keeps them, and the dirty tree still blocks.
* Every command's output, and the paths read from stdin, are decoded as UTF-8
  whatever the locale; undecodable stdin is reported as a crash (exit 3).
* `origin/HEAD` is trusted as the default branch's name even when the
  `origin/<name>` ref it points at is absent (a remote added and `set-head`
  but never fetched). Phase 1's fetch and ref probe verify it on the
  default-branch path; a run that starts on a feature branch does not
  re-verify it, so a dangling `origin/HEAD` is a known bound.
* The host `gh` talks to comes from `GH_HOST` or the `origin` URL; when neither
  yields one (an unreadable or hostless URL such as a local path) it is unknown,
  never github.com: the login check reports `unknown-host` and blocks as
  `gh-host-unknown` when a remote exists.
* Only git's own exit 128 from the repository probe reads as not a
  repository; any other failure blocks as `git-failed` (or the more specific
  `git-unavailable`, `git-timeout`, `git-output-undecodable`). Git's "dubious
  ownership" refusal and a broken config line are also 128 and still read as
  not a repository.
* `viewer` is the authenticated login (null when unknown, which also blocks),
  so the procedure compares authors against the same host's answer.
* A command whose output is not valid UTF-8 returns `OUTPUT_UNDECODABLE_EXIT`
  and blocks as `git-output-undecodable` when it is the repository probe,
  instead of reading as a git that could not start.
* `codeowners.checked` is false when no paths were given, so an empty owner
  list there is "not looked up", not "looked up and nobody owns it".
* A `codeowners` of null means paths were given but no repository was found to
  read from.
* The earlier-PR listing for a branch reads `BRANCH_PR_LIST_LIMIT` entries; a
  full window blocks as `branch-history-truncated`.
* A command that cannot be started returns `EXEC_FAILED_EXIT`, never 1, so the
  probes that read git's own exit 1 as "absent" (ref, `HEAD`) report unknown
  instead. A failed `symbolic-ref` probe blocks as `branch-probe-failed`
  rather than reading as a detached HEAD. A failed `HEAD` probe blocks as
  `head-probe-failed`, and a failed
  `origin/main` probe leaves the default unknown rather than selecting master.
* Unpublished commits on the default branch block as `default-branch-ahead`:
  Phase 1 branches from `origin/<default>` and would leave them out. A count
  that cannot be read blocks as `default-branch-ahead-unknown`.
* A repository with no remote blocks as `no-remote`, and one whose `git remote`
  fails as `remote-lookup-failed`; both skip the `gh` lookups, which would only
  fail. `commits_ahead_of_default` counts HEAD's commits beyond
  `origin/<default>`, or is null when that ref is absent.
* `gh`'s target repository is compared with the one `origin` names, host
  included, and a difference blocks as `gh-base-repo-mismatch`. A side that
  cannot be resolved blocks as `gh-base-repo-unknown`, since a pull request
  that opens on an unverified repository is outward-facing. A repository
  renamed since the remote was added also differs, since `gh` reports the current name.
* Only the `gh` calls carry a deadline. `git status` may legitimately run long
  on a large repo with a cold cache, and timing it out would convert a benign
  state into a blocker.

Run this OUTSIDE the command sandbox. `gh auth status` exits 1 in the sandbox
because the credential keyring is unreachable, which reports a working install as
`gh-unauthenticated` and blocks every run. The `gh` calls the rest of the
pipeline makes have the same constraint, so this is the existing rule for `gh`
rather than a new one.
"""
import argparse
import fnmatch
import json
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlparse

CLEAR, BLOCKED, USAGE_ERROR, CRASHED = 0, 1, 2, 3

# The statuses `run` invents (a timeout, a command that could not start, output
# that could not be decoded) are negative, so no child can produce one: a
# process exits with 0 to 255, or is reported as a negative signal number, and
# these sit below any signal. A conventional positive value (124 for a timeout,
# 126 for "cannot execute") would read a child's own exit of that number as the
# sentinel. They still read as unknown to every caller, being neither 0 nor 1.
TIMEOUT_EXIT = -124
# Blockers about the branch a run starts on, which a resume leaves behind.
RESUME_IRRELEVANT_BLOCKERS = frozenset({
    "detached-head", "default-branch-ahead", "default-branch-ahead-unknown",
})
# Returned when a command could not be started at all. Not 1: git itself exits 1
# for "absent" (`show-ref`, `rev-parse --quiet`) and callers read that as an
# answer, and not a positive status of any kind, which a child could return.
EXEC_FAILED_EXIT = -126
# Returned when a command ran but its output was not valid UTF-8. Distinct from
# EXEC_FAILED_EXIT, which means it could not start: a path git prints in bytes
# this script cannot decode is not a missing git. Read as unknown like any
# other value outside a command's own 0 and 1.
OUTPUT_UNDECODABLE_EXIT = -125

# `gh pr list` pages, and a full page means the window may have cut off the
# run's own PR. Set high enough that saturation signals a pathological repo
# rather than an ordinary busy one: a 634-PR repo returns in about 3 seconds.
PR_LIST_LIMIT = 1000
BRANCH_PR_LIST_LIMIT = 100
MERGED_PR_LIST_LIMIT = 100

# Only the network-bound `gh` calls get a deadline. `git status` can legitimately
# take a long time on a large repo with a cold cache, and timing it out would
# turn a benign state into a blocker.
GH_TIMEOUT_SECONDS = 30

DEFAULT_GH_HOST = "github.com"

# `ssh -G` only reads config, but config can run commands (`Match exec`).
SSH_TIMEOUT_SECONDS = 5

# The sentence `/pickup` writes to start a PR body, period included, and the only
# form resume accepts.
# A bare substring test let `old-handoff.md` claim a run cited as `handoff.md`.
RUN_CITATION = "Picked up from `{}`."

CODEOWNERS_LOCATIONS = (".github/CODEOWNERS", "CODEOWNERS", "docs/CODEOWNERS")


def run(args, cwd, timeout=None):
    """Run a command, returning (returncode, raw stdout). Never raises.

    Deliberately unstripped. `git status --porcelain` encodes the status in the
    first two columns, so leading whitespace is data; stripping it here silently
    shifted every reported path by one character. Callers wanting a scalar strip
    at the call site.

    `subprocess.TimeoutExpired` is a `SubprocessError`, not an `OSError`, so it
    needs naming explicitly; without it a deadline would convert a hang into an
    uncaught traceback, which is worse for a caller that parses stdout as JSON
    on both the clear and the blocked exit.
    """
    try:
        completed = subprocess.run(
            args,
            cwd=str(cwd),
            capture_output=True,
            # Pinned: the locale's encoding turns UTF-8 into mojibake without an
            # error on a latin-1 host, and a non-ASCII path then stops matching.
            encoding="utf-8",
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return TIMEOUT_EXIT, ""
    except UnicodeDecodeError:
        return OUTPUT_UNDECODABLE_EXIT, ""
    except (OSError, ValueError, subprocess.SubprocessError):
        return EXEC_FAILED_EXIT, ""
    return completed.returncode, completed.stdout


ORIGIN_PREFIX = "refs/remotes/origin/"
BRANCH_PREFIX = "refs/heads/"


def _probe(check, path):
    """`check(path)`, or None when the path cannot be examined at all.

    `Path.is_file` and `is_dir` raise on EACCES rather than returning False.
    Uncaught, that exits 1 with empty stdout, which is the blocked exit with
    nothing to read.
    """
    try:
        return check(path)
    except OSError:
        return None


def _exists(path):
    """True or False for a path that can be examined, None when it cannot.

    Stats the path itself rather than calling `Path.exists`, whose treatment of
    a permission error has differed between Python versions: only "not there"
    may read as absent.
    """
    try:
        os.stat(str(path))
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError:
        return None
    return True


def _ref_state(ref, cwd):
    """True when `ref` exists, False when it does not, None when the probe broke.

    `show-ref --verify --quiet` exits 1 for a ref that is not there; any other
    status means the probe itself failed, which says nothing about the ref.
    """
    code, _ = run(["git", "show-ref", "--verify", "--quiet", ref], cwd)
    if code == 0:
        return True
    return False if code == 1 else None


def _current_branch(cwd):
    """`(name, probe_failed)`: the checked-out branch name, or None when HEAD is
    detached, and whether the probe itself broke.

    `symbolic-ref --quiet` exits 1 only for a detached HEAD, so any other
    non-zero status, or a name outside `refs/heads/`, is unknown rather than
    detached.

    Read from the full ref rather than `rev-parse --abbrev-ref HEAD`, which
    prints `heads/main` when a tag is also called `main`: that no longer
    equals the default branch, so a run on main would read as on a feature
    branch and keep committing to it. An unborn branch still has a name here.
    """
    code, out = run(["git", "symbolic-ref", "--quiet", "HEAD"], cwd)
    ref = out.strip()
    if code == 0 and ref.startswith(BRANCH_PREFIX):
        return ref[len(BRANCH_PREFIX):], False
    return None, code != 1


def has_remote(cwd):
    """Whether the repository has any remote: True, False, or None when the
    lookup failed. Unknown is not "has one": a broken config reads as a usable
    remote otherwise, and the run proceeds without knowing it can push."""
    code, remotes = run(["git", "remote"], cwd)
    if code != 0:
        return None
    return bool(remotes.strip())


def _commits_ahead_of_default(cwd, default):
    """`(count, failed)`: how many commits HEAD has beyond `origin/<default>`.

    The count is None when the ref is absent (`failed` False) or when the ref is
    there and the count could not be read (`failed` True). The two differ: an
    absent ref is something Phase 1's fetch can settle, while a failed count on
    a ref that exists would otherwise read as nothing to carry forward.
    """
    if not default:
        return None, False
    state = _ref_state(ORIGIN_PREFIX + default, cwd)
    if state is None:
        return None, True
    if not state:
        return None, False
    code, out = run(
        ["git", "rev-list", "--count", "{}{}..HEAD".format(ORIGIN_PREFIX, default)],
        cwd,
    )
    count = out.strip()
    if code == 0 and count.isdigit():
        return int(count), False
    return None, True


def _default_branch(cwd, current_branch, unborn):
    """The default branch, or None when it cannot be established.

    Resolution runs from most to least authoritative: `origin/HEAD`, then an
    `origin/main` or `origin/master` ref. Only a repo with no remote at all
    falls back to a local `main` or `master`, then the current branch. With a
    remote configured those fallbacks are guesses that read as facts: on a
    feature branch the last one reports the feature branch as the default.
    """
    code, out = run(["git", "symbolic-ref", "--quiet", ORIGIN_PREFIX + "HEAD"], cwd)
    ref = out.strip()
    if code == 0:
        # A successful answer is authoritative even when it is unusable: one
        # outside `refs/remotes/origin/` (or empty) names no branch of this
        # remote, and the guesses below would replace it with a base the remote
        # never named.
        if ref.startswith(ORIGIN_PREFIX) and ref != ORIGIN_PREFIX:
            # Strip the prefix rather than splitting on "/": a default branch
            # may itself contain one, as in `release/x`.
            return ref[len(ORIGIN_PREFIX):]
        return None
    # `--quiet` exits 1 for a ref that is absent or not symbolic. Any other
    # status means the probe broke, and the guesses below would make an unknown
    # default look resolved.
    if code not in (0, 1):
        return None
    for candidate in ("main", "master"):
        state = _ref_state(ORIGIN_PREFIX + candidate, cwd)
        if state is None:
            # A broken `main` probe must not let `master` win by default.
            return None
        if state:
            return candidate
    # Local refs only count without a remote. With one, `origin/main` and
    # `origin/master` are already known absent here, so a local name would be
    # a base Phase 1 cannot find as `origin/<default>`.
    code, remotes = run(["git", "remote"], cwd)
    if code != 0 or remotes.strip():
        return None
    for candidate in ("main", "master"):
        state = _ref_state(BRANCH_PREFIX + candidate, cwd)
        if state is None:
            return None
        if state:
            return candidate
    # An unborn branch has a name but nothing on it, so it is no base to branch
    # from; reporting it as the default would make it trivially "on" default.
    return None if unborn else current_branch


# State git leaves while an operation is stopped partway, and its name. A
# stopped operation can leave nothing to commit, so the tree reads as clean,
# yet the next commit completes it: a stopped merge turns the run's first
# commit into a merge commit carrying another branch's history.
OPERATION_MARKERS = (
    ("MERGE_HEAD", "merge"),
    ("CHERRY_PICK_HEAD", "cherry-pick"),
    ("REVERT_HEAD", "revert"),
    ("rebase-merge", "rebase"),
    ("rebase-apply", "rebase"),
    ("sequencer", "sequencer"),
)


def _operation_in_progress(cwd):
    """The stopped operation's name, None when there is none, or "unknown".

    Located through `rev-parse --git-path`, because in a linked worktree `.git`
    is a file and the state lives elsewhere. A failed lookup is "unknown"
    rather than None, so it blocks instead of reading as quiet.
    """
    args = ["git", "rev-parse"]
    for marker, _ in OPERATION_MARKERS:
        args += ["--git-path", marker]
    code, out = run(args, cwd)
    locations = out.splitlines()
    if code != 0 or len(locations) != len(OPERATION_MARKERS):
        return "unknown"
    for location, (_, name) in zip(locations, OPERATION_MARKERS):
        present = _exists(Path(cwd) / location)
        if present is None:
            return "unknown"
        if present:
            return name
    return None


def _dirty_paths(porcelain):
    """Paths from `git status --porcelain -z`, including untracked.

    Untracked files count as dirty. An unattended run must not bulldoze work
    whose origin it cannot establish, and untracked files are precisely the case
    where it has the least idea what it would be destroying.

    Split on NUL rather than `str.splitlines`, which also breaks on U+0085 and
    other characters git allows in a name. A name split that way leaves
    fragments too short to keep, and the tree reads as clean.
    """
    paths = []
    entries = iter(porcelain.split("\0"))
    for entry in entries:
        if len(entry) < 4:
            continue
        # A rename or copy is followed by a second field naming its origin; the
        # destination, in this entry, is what exists now. Either status column
        # can carry it: the second does for a moved file added with `git add -N`.
        if entry[0] in "RC" or entry[1] in "RC":
            next(entries, None)
        paths.append(entry[3:])
    return paths


def git_facts(cwd):
    code, root = run(["git", "rev-parse", "--show-toplevel"], cwd)
    root = root.strip()
    if code != 0 or not root:
        # Git's own failure (128) is the only status that says this is not a
        # repository (it also covers git's "dubious ownership" refusal and a
        # broken config line, which `run` cannot tell apart because it discards
        # stderr). Any other status, a command that could not start, timed out
        # or was undecodable, a wrapper's exit, or a signal, says nothing about
        # the directory.
        # No git call passes a deadline today, so the timeout entry is
        # defensive.
        failure = {
            EXEC_FAILED_EXIT: "unavailable", TIMEOUT_EXIT: "timeout",
            OUTPUT_UNDECODABLE_EXIT: "undecodable",
        }.get(code)
        if failure is None and code != 128:
            # Reached only on a failure or an empty root, so exit 0 here is
            # silence, not an answer.
            failure = "failed"
        return {
            "repo_root": None,
            "toplevel_failure": failure,
            "current_branch": None,
            "default_branch": None,
            "on_default_branch": False,
            "tree_clean": False,
            "status_ok": False,
            "detached_head": False,
            "unborn_branch": False,
            "head_probe_failed": False,
            "branch_probe_failed": False,
            "operation_in_progress": None,
            "commits_ahead_of_default": None,
            "ahead_count_failed": False,
            "dirty_paths": [],
        }

    branch, branch_probe_failed = _current_branch(cwd)
    # A failed `git status` prints nothing, which is indistinguishable from a
    # clean tree. Keeping the return code is what stops the dirty-tree gate
    # from failing open on an unknown tree state. The explicit flags override
    # config that would hide untracked files or modified submodules, which
    # empties the output the same way; `normal` rather than `all` because
    # listing every file inside an untracked directory can be slow, and this
    # call deliberately has no deadline.
    status_code, porcelain = run(
        [
            "git", "status", "--porcelain", "-z",
            "--untracked-files=normal", "--ignore-submodules=none",
        ],
        cwd,
    )
    status_ok = status_code == 0
    dirty = _dirty_paths(porcelain)

    # `symbolic-ref` fails only when HEAD is detached, leaving no branch name;
    # `rev-parse --verify HEAD` fails only before the first commit.
    # `--quiet` makes a missing HEAD exit 1; any other non-zero status means the
    # probe broke, which says nothing about whether a commit exists.
    verify_code, _ = run(["git", "rev-parse", "--verify", "--quiet", "HEAD"], cwd)
    unborn = verify_code == 1
    head_probe_failed = verify_code not in (0, 1)
    detached = branch is None and not unborn and not branch_probe_failed
    default = _default_branch(cwd, branch, unborn)
    ahead, ahead_failed = (
        (None, False) if unborn else _commits_ahead_of_default(cwd, default)
    )

    return {
        "repo_root": root,
        "toplevel_failure": None,
        "current_branch": branch,
        "default_branch": default,
        "on_default_branch": bool(default) and branch == default,
        "tree_clean": status_ok and not dirty,
        "status_ok": status_ok,
        "detached_head": detached,
        "unborn_branch": unborn,
        "head_probe_failed": head_probe_failed,
        "branch_probe_failed": branch_probe_failed,
        "operation_in_progress": _operation_in_progress(cwd),
        "commits_ahead_of_default": ahead,
        "ahead_count_failed": ahead_failed,
        "dirty_paths": dirty,
    }


def _segments_match(pattern_parts, path_parts):
    """Glob segment by segment, with `**` standing for zero or more segments.

    Matching segment by segment confines `*` to one segment, where `fnmatch`
    on a whole path would let it span separators. `fnmatchcase` because
    CODEOWNERS paths are case sensitive even on a case-insensitive host.
    """
    if not pattern_parts:
        return not path_parts
    head, rest = pattern_parts[0], pattern_parts[1:]
    if head == "**":
        return any(
            _segments_match(rest, path_parts[skip:])
            for skip in range(len(path_parts) + 1)
        )
    return (
        bool(path_parts)
        and fnmatch.fnmatchcase(path_parts[0], head)
        and _segments_match(rest, path_parts[1:])
    )


def _codeowners_matches(pattern, path):
    """Whether a CODEOWNERS pattern claims `path`, by gitignore rules.

    A pattern anchors to the root when it starts with `/` or has a `/` before
    its end; otherwise it matches at any depth. A trailing `/` restricts it to
    directories. Matching a directory claims everything beneath it, so every
    ancestor of `path` is a candidate as well as `path` itself.

    Except after a final bare `*`: GitHub documents that `docs/*` matches
    `docs/getting-started.md` but not `docs/build-app/troubleshooting.md`, so
    there only `path` itself is a candidate. Plain gitignore differs here, and
    GitHub is what decides who reviews.

    `[` is literal: GitHub documents that character ranges do not work, and
    letting `fnmatch` treat one as a range would claim paths GitHub does not.
    """
    directory_only = pattern.endswith("/")
    body = pattern.strip("/")
    if not body:
        return False
    anchored = pattern.startswith("/") or "/" in body
    pattern_parts = body.replace("[", "[[]").split("/")
    if not anchored:
        pattern_parts = ["**"] + pattern_parts
    path_parts = path.strip("/").split("/")
    if pattern_parts[-1] == "*" and not directory_only:
        return _segments_match(pattern_parts, path_parts)
    last = len(path_parts) - 1 if directory_only else len(path_parts)
    return any(
        _segments_match(pattern_parts, path_parts[:depth])
        for depth in range(1, last + 1)
    )


def codeowners_for(repo_root, paths):
    """Owners of `paths`, unioned, using last-match-wins per path.

    `readable` separates "no rule matched" from "the file could not be read".
    Collapsing the two into an empty owner list is a silent zero: the run would
    report that nobody owns the code when it had simply failed to look.
    """
    root = Path(repo_root)
    location = None
    for candidate in CODEOWNERS_LOCATIONS:
        present = _probe(Path.is_file, root / candidate)
        if present is None:
            # Whether a file exists here is unknown, so a later location
            # cannot be trusted to be the one GitHub would use.
            return {"file": None, "owners": [], "readable": False}
        if present:
            location = candidate
            break
    if location is None:
        return {"file": None, "owners": [], "readable": True}

    try:
        # Pin the encoding. Defaulting to the platform's preferred encoding
        # makes the unreadable branch depend on the host locale: on a latin-1
        # host a corrupt file decodes to mojibake, no error is raised, and the
        # result is the silent zero `readable` exists to prevent.
        contents = (root / location).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return {"file": str(root / location), "owners": [], "readable": False}

    rules = []
    for line in contents.splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        fields = line.split()
        # Negation does not work in CODEOWNERS, so a `!` rule matches nothing.
        if fields[0].startswith("!"):
            continue
        # A rule with no owners is kept: it clears ownership for what it
        # matches, so skipping it would hand those paths to an earlier rule.
        rules.append((fields[0], fields[1:]))

    owners = []
    for path in paths or []:
        winner = None
        for pattern, pattern_owners in rules:
            if _codeowners_matches(pattern, path):
                winner = pattern_owners
        for owner in winner or []:
            if owner not in owners:
                owners.append(owner)

    return {"file": str(root / location), "owners": owners, "readable": True}


def _ssh_hostname(host, cwd):
    """The real host behind an SSH alias, as gh resolves it.

    Mirrors go-gh's translator: the last `hostname` line of `ssh -G <host>`,
    the original host on any failure, and `ssh.github.com` (GitHub's port-443
    endpoint) mapped back to github.com.
    """
    code, out = run(["ssh", "-G", host], cwd, timeout=SSH_TIMEOUT_SECONDS)
    resolved = host
    if code == 0:
        for line in out.splitlines():
            key, _, value = line.partition(" ")
            if key == "hostname" and value.strip():
                resolved = value.strip()
    if resolved.lower() == "ssh.github.com":
        return DEFAULT_GH_HOST
    return resolved


def _github_host(cwd):
    """The host `gh` will talk to for this repo.

    `GH_HOST` wins, as it does for `gh` itself, which then ignores remotes on
    other hosts. Otherwise the `origin` URL's host, through the same SSH alias
    translation gh applies to `ssh://` and scp-like `user@host:path` remotes.
    Reading an alias verbatim reports a working login as unauthenticated and
    blocks every run. None when the URL cannot be read or names no host:
    guessing github.com would check a login on a host the repository may not
    use, and the answer would read as established.
    """
    if os.environ.get("GH_HOST"):
        return os.environ["GH_HOST"]
    code, url = run(["git", "remote", "get-url", "origin"], cwd)
    url = url.strip()
    if code != 0 or not url:
        return None
    if "://" in url:
        parsed = urlparse(url)
        if not parsed.hostname:
            return None
        if parsed.scheme == "ssh":
            return _ssh_hostname(parsed.hostname, cwd)
        return parsed.hostname
    if ":" in url:
        host = url.split(":", 1)[0].rsplit("@", 1)[-1]
        return _ssh_hostname(host, cwd) if host else None
    return None


def gh_auth_state(cwd):
    """One of "ok", "timeout", "unauthenticated", "unavailable" or "unknown-host"
    ("skipped" is reported by `collect` when there is no directory to check
    from). "unavailable" is any status other than gh's own 0 and 1: a `gh` that
    could not be run, was killed, or whose answer could not be read, which is
    not a credential problem.

    A hung network call and a missing credential need different remedies, so
    reporting both as unauthenticated sends the reader after the wrong problem.

    Scoped to the active account on the repo's host. Unscoped, `gh auth status`
    exits 1 when any account on any host has a problem, so one stale login
    elsewhere would block every run. A `gh` too old to know `--active` exits 1
    here too, which blocks rather than proceeds.
    """
    host = _github_host(cwd)
    if host is None:
        return "unknown-host"
    code, _ = run(
        ["gh", "auth", "status", "--hostname", host, "--active"],
        cwd,
        timeout=GH_TIMEOUT_SECONDS,
    )
    if code == TIMEOUT_EXIT:
        return "timeout"
    if code == 0:
        return "ok"
    # `gh auth status` exits 1 for a missing login. Any other status (a signal,
    # a wrapper's exit, a command that could not start, undecodable output)
    # says nothing about credentials, so it is not reported as one.
    return "unauthenticated" if code == 1 else "unavailable"


def gh_open_prs(cwd):
    """Open PRs, or None when the lookup failed.

    The distinction carries weight downstream: a resume that cannot see its own
    pull request opens a duplicate one, unattended. `gh pr list --json` prints
    `[]` for a repo with nothing open, so silence means failure rather than
    emptiness.
    """
    code, out = run(
        [
            "gh", "pr", "list",
            "--state", "open",
            "--json", "number,url,headRefName,body,author,isCrossRepository",
            "--limit", str(PR_LIST_LIMIT),
        ],
        cwd,
        timeout=GH_TIMEOUT_SECONDS,
    )
    if code != 0 or not out.strip():
        return None
    try:
        parsed = json.loads(out)
    except ValueError:
        return None
    return parsed if isinstance(parsed, list) else None


def gh_merged_prs(cwd, handoff_doc, viewer):
    """The viewer's merged PRs that mention the handoff document's basename in
    their body, or None when the lookup failed.

    A run whose pull request already merged leaves nothing open, so a re-run
    would start from scratch and repeat the work. The search narrows the window
    to PRs that plausibly cite the document; `find_run_prs` still applies the
    exact citation test. Search matching is the host's, so a PR it fails to
    index is not seen here.
    """
    code, out = run(
        [
            "gh", "pr", "list",
            "--state", "merged",
            "--author", viewer,
            "--search", '"{}" in:body'.format(os.path.basename(handoff_doc)),
            "--json", "number,url,headRefName,body,author,isCrossRepository",
            "--limit", str(MERGED_PR_LIST_LIMIT),
        ],
        cwd,
        timeout=GH_TIMEOUT_SECONDS,
    )
    if code != 0 or not out.strip():
        return None
    try:
        parsed = json.loads(out)
    except ValueError:
        return None
    return parsed if isinstance(parsed, list) else None


def gh_viewer(cwd):
    """The authenticated login on the repo's host, or None when unknown."""
    host = _github_host(cwd)
    if host is None:
        return None
    code, out = run(
        ["gh", "api", "user", "--hostname", host, "--jq", ".login"],
        cwd,
        timeout=GH_TIMEOUT_SECONDS,
    )
    login = out.strip()
    return login if code == 0 and login else None


def gh_branch_prs(cwd, branch):
    """Pull requests of every state whose head is `branch`, or None on failure.

    `gh_open_prs` cannot see a branch whose pull request already merged or
    closed, and "keep the feature branch" would then stack new work on it.
    """
    code, out = run(
        [
            "gh", "pr", "list",
            "--head", branch,
            "--state", "all",
            "--json", "number,state,isCrossRepository,headRefOid",
            "--limit", str(BRANCH_PR_LIST_LIMIT),
        ],
        cwd,
        timeout=GH_TIMEOUT_SECONDS,
    )
    if code != 0 or not out.strip():
        return None
    try:
        parsed = json.loads(out)
    except ValueError:
        return None
    return parsed if isinstance(parsed, list) else None


def gh_base_repo(cwd):
    """`host/owner/name` of the repository `gh` will open pull requests on, or
    None.

    `gh` picks its own target: a remote named `upstream` or `github` outranks
    `origin`, and `gh repo set-default` overrides every remote.
    """
    code, out = run(
        ["gh", "repo", "view", "--json", "url", "--jq", ".url"],
        cwd,
        timeout=GH_TIMEOUT_SECONDS,
    )
    url = out.strip()
    return repo_key(url, cwd) if code == 0 and url else None


def repo_slug(url):
    """`owner/name` from a git remote URL in any of its common forms, or None."""
    url = url.strip().rstrip("/")
    if url.endswith(".git"):
        url = url[: -len(".git")]
    if "://" in url:
        path = urlparse(url).path
    elif ":" in url:
        path = url.split(":", 1)[1]
    else:
        return None
    parts = [part for part in path.split("/") if part]
    return "/".join(parts[-2:]) if len(parts) >= 2 else None


def repo_key(url, cwd):
    """`host/owner/name` for a remote or repository URL, lowercased, or None.

    The host is part of the identity: the same owner and name on another host
    is a different repository, and a pull request opened there is outward-facing.
    SSH aliases resolve the way `gh` resolves them.
    """
    slug = repo_slug(url)
    if slug is None:
        return None
    url = url.strip()
    if "://" in url:
        parsed = urlparse(url)
        host = parsed.hostname
        if host and parsed.scheme == "ssh":
            host = _ssh_hostname(host, cwd)
    else:
        host = url.split(":", 1)[0].rsplit("@", 1)[-1]
        host = _ssh_hostname(host, cwd) if host else None
    return "{}/{}".format(host, slug).lower() if host else None


def _origin_slug(cwd):
    """`repo_key` of `origin`, or None."""
    code, url = run(["git", "remote", "get-url", "origin"], cwd)
    return repo_key(url, cwd) if code == 0 else None


def _head_is_within(cwd, merged_head):
    """Whether HEAD is the merged PR's head or an ancestor of it: True, False,
    or None when git could not answer.

    Ancestry of the default branch would not do: a squash merge leaves the
    branch's own commits out of it. `merge-base --is-ancestor` exits 1 for a
    real non-ancestor and 128 for an unknown object; reading the second as the
    first would tell the human the branch carries unmerged work it may not.
    An absent oid is unknown for the same reason.
    """
    if not merged_head:
        return None
    code, head = run(["git", "rev-parse", "HEAD"], cwd)
    if code != 0 or not head.strip():
        return None
    if head.strip() == merged_head:
        return True
    code, _ = run(["git", "merge-base", "--is-ancestor", "HEAD", merged_head], cwd)
    if code == 0:
        return True
    return False if code == 1 else None


def _cites_on_first_line(body, citation):
    """Whether the first non-blank line of `body` begins with `citation`.

    Anywhere in the body would adopt a pull request that merely quotes or
    negates the sentence, and the resume would check it out and push to it.
    Leading blank lines are skipped, since the host may add them, and the
    citation must end the line or be followed by whitespace.
    """
    for line in (body or "").splitlines():
        if line.strip():
            line = line.lstrip()
            # The run ends the sentence with a space or a line break, so text
            # glued to the closing period is not something it wrote.
            return line.startswith(citation) and (
                len(line) == len(citation) or line[len(citation)].isspace()
            )
    return False


def find_run_prs(prs, handoff_doc, viewer):
    """The viewer's open PRs citing this handoff document, lowest number first.

    Keyed on the citation rather than on the branch name, so a run resumes even
    when the branch was renamed between sessions. Only the viewer's own PRs
    qualify: the mandate forbids touching anyone else's, and a colleague's PR
    citing the same filename is not this run. A fork's PR is excluded too, as
    fork workflows are out of scope. All matches are returned so the
    caller can refuse to guess between them.
    """
    citation = RUN_CITATION.format(os.path.basename(handoff_doc))
    matches = [
        pr for pr in prs
        if _cites_on_first_line(pr.get("body"), citation)
        and (pr.get("author") or {}).get("login") == viewer
        and not pr.get("isCrossRepository")
    ]
    return sorted(matches, key=lambda pr: pr.get("number", 0))


def find_branch_pr(prs, branch):
    """The open same-repo PR whose head is `branch`, or None.

    Fork PRs are excluded: they routinely reuse names like `patch-1`, and fork
    workflows are out of scope (see SKILL.md), so a cross-repository head is
    never the branch the run pushes to.
    """
    for pr in sorted(prs, key=lambda pr: pr.get("number", 0)):
        if pr.get("headRefName") == branch and not pr.get("isCrossRepository"):
            return pr
    return None


def collect(cwd, handoff_doc, paths=None):
    facts = git_facts(cwd)
    blockers = []
    # A directory can exist and still not be enterable (no execute bit), which
    # makes every command started in it fail to start.
    cwd_readable = bool(_probe(Path.is_dir, Path(cwd))) \
        and os.access(str(cwd), os.R_OK | os.X_OK)
    # Outside a repository there is no remote to ask about, and the `gh` lookups
    # that need one would only fail and be blamed for it.
    remote_state = has_remote(cwd) if facts["repo_root"] else False
    remote_present = remote_state is True

    if not cwd_readable:
        # An unreachable directory fails the same git call as a real directory
        # outside any repo, so the causes have to be told apart here.
        blockers.append({
            "code": "cwd-unreadable",
            "detail": "{} does not exist or cannot be read.".format(cwd),
        })
    elif facts["toplevel_failure"] == "unavailable":
        blockers.append({
            "code": "git-unavailable",
            "detail": "`git` could not be started, so nothing about {} can be "
                      "checked. Is it installed and on PATH?".format(cwd),
        })
    elif facts["toplevel_failure"] == "undecodable":
        blockers.append({
            "code": "git-output-undecodable",
            "detail": "`git` answered in bytes this script cannot decode as "
                      "UTF-8, so whether {} is a repository is unknown."
                      .format(cwd),
        })
    elif facts["toplevel_failure"] == "failed":
        blockers.append({
            "code": "git-failed",
            "detail": "`git rev-parse --show-toplevel` failed in a way that does "
                      "not say {} is outside a repository, so whether it is "
                      "one is unknown.".format(cwd),
        })
    elif facts["toplevel_failure"] == "timeout":
        blockers.append({
            "code": "git-timeout",
            "detail": "`git` did not answer in time, so whether {} is a "
                      "repository is unknown.".format(cwd),
        })
    elif facts["repo_root"] is None:
        blockers.append({
            "code": "not-a-git-repo",
            "detail": "{} is not inside a git repository.".format(cwd),
        })
    elif not facts["status_ok"]:
        blockers.append({
            "code": "git-status-failed",
            "detail": "`git status` failed, so the tree state is unknown. "
                      "A clean-looking empty result cannot be trusted here.",
        })
    elif facts["head_probe_failed"]:
        blockers.append({
            "code": "head-probe-failed",
            "detail": "`git rev-parse HEAD` failed, so whether the repository "
                      "has a commit to build on is unknown.",
        })
    elif facts["branch_probe_failed"]:
        blockers.append({
            "code": "branch-probe-failed",
            "detail": "`git symbolic-ref HEAD` failed, so the current branch, and "
                      "whether HEAD is detached, is unknown.",
        })
    elif facts["unborn_branch"]:
        blockers.append({
            "code": "unborn-branch",
            "detail": "The repository has no commit yet, so there is no branch "
                      "to build on.",
        })
    else:
        # Past the links above the remaining facts are trustworthy, and none of
        # these depends on another, so each is reported rather than only the
        # first: a reader who fixes one should not then meet a second that was
        # knowable from the start.
        if facts["operation_in_progress"] == "unknown":
            blockers.append({
                "code": "operation-in-progress",
                "detail": "Whether a merge, rebase or similar is stopped partway "
                          "could not be checked, so a stopped one cannot be ruled "
                          "out.",
            })
        elif facts["operation_in_progress"]:
            blockers.append({
                "code": "operation-in-progress",
                "detail": "A {} is stopped partway. The run's next commit would "
                          "complete it, and a stopped merge would make that a "
                          "merge commit. Finish or abort it first.".format(
                              facts["operation_in_progress"]
                          ),
            })
        if facts["detached_head"]:
            blockers.append({
                "code": "detached-head",
                "detail": "HEAD is detached, so there is no branch to keep. "
                          "Committing here orphans the work.",
            })
        if facts["default_branch"] is None:
            blockers.append({
                "code": "default-branch-unknown",
                "detail": "The default branch could not be established, so there "
                          "is no known base to branch from. `git remote set-head "
                          "origin --auto` usually fixes this.",
            })
        if facts["on_default_branch"] and facts["ahead_count_failed"]:
            blockers.append({
                "code": "default-branch-ahead-unknown",
                "detail": "Could not count the commits {} has beyond origin/{}, "
                          "so whether branching from origin would leave "
                          "unpublished commits out is unknown.".format(
                              facts["current_branch"], facts["default_branch"]
                          ),
            })
        elif facts["on_default_branch"] \
                and (facts["commits_ahead_of_default"] or 0) > 0:
            blockers.append({
                "code": "default-branch-ahead",
                "detail": "{} has {} commit(s) not on origin/{}. Branching from "
                          "origin would leave them out of the run's pull "
                          "request. If they already landed upstream under other "
                          "SHAs, reset {} to origin/{}.".format(
                              facts["current_branch"],
                              facts["commits_ahead_of_default"],
                              facts["default_branch"],
                              facts["current_branch"],
                              facts["default_branch"],
                          ),
            })
        if remote_state is None:
            blockers.append({
                "code": "remote-lookup-failed",
                "detail": "`git remote` failed, so whether the run can push its "
                          "branch is unknown. The repository's config is the "
                          "usual cause.",
            })
        elif not remote_present:
            blockers.append({
                "code": "no-remote",
                "detail": "The repository has no remote, so the run cannot push "
                          "its branch or open a pull request.",
            })
        if not facts["tree_clean"]:
            blockers.append({
                "code": "dirty-tree",
                "detail": "Uncommitted or untracked changes: {}.".format(
                    ", ".join(facts["dirty_paths"][:10])
                ),
            })

    doc = Path(handoff_doc)
    doc_readable = bool(_probe(Path.is_file, doc)) and os.access(str(doc), os.R_OK)
    if not doc_readable:
        blockers.append({
            "code": "handoff-doc-unreadable",
            "detail": "Cannot read handoff document at {}.".format(handoff_doc),
        })

    # With no directory to run in every `gh` call fails the same way, so a
    # working login would read as unauthenticated.
    auth_state = gh_auth_state(cwd) if cwd_readable else "skipped"
    authenticated = auth_state == "ok"
    if auth_state == "skipped":
        pass
    elif auth_state == "timeout":
        blockers.append({
            "code": "gh-timeout",
            "detail": "`gh auth status` did not respond within {} seconds; "
                      "the network or proxy is not answering.".format(
                          GH_TIMEOUT_SECONDS
                      ),
        })
    elif auth_state == "unavailable":
        blockers.append({
            "code": "gh-unavailable",
            "detail": "`gh` could not be run, ended abnormally, or its answer "
                      "could not be read, so whether it is authenticated is "
                      "unknown. Is it installed and on PATH?",
        })
    elif auth_state == "unknown-host":
        # With no usable remote that is already reported, and blaming the host
        # for it would be a second, misleading cause.
        if remote_present:
            blockers.append({
                "code": "gh-host-unknown",
                "detail": "`origin` is missing, could not be read, or its URL "
                          "names no host, so which host's login to check is "
                          "unknown.",
            })
    elif not authenticated:
        blockers.append({
            "code": "gh-unauthenticated",
            "detail": "`gh auth status` exited 1: no login, an invalid token, "
                      "or the API could not be reached to validate it (proxy, "
                      "TLS, network). The run could not open or update a PR.",
        })

    # Without a remote `gh` fails every lookup, and the cause is already
    # reported, so the lookups are skipped rather than blamed.
    authenticated = authenticated and remote_present
    # Resolved before any pull request lookup: those lookups ask whatever
    # repository `gh` targets, so when that is not `origin`'s (or is unknown)
    # their answers describe another repository and must not become facts.
    base_unresolved = False
    if authenticated:
        base_repo = gh_base_repo(cwd)
        origin_repo = _origin_slug(cwd)
        if base_repo is None or origin_repo is None:
            base_unresolved = True
            unresolved = "the repository `gh` targets" if base_repo is None \
                else "the repository `origin` names"
            blockers.append({
                "code": "gh-base-repo-unknown",
                "detail": "Could not resolve {}, so whether the run's pull "
                          "request would open on `origin`'s repository is "
                          "unknown.".format(unresolved),
            })
        elif base_repo.lower() != origin_repo.lower():
            base_unresolved = True
            blockers.append({
                "code": "gh-base-repo-mismatch",
                "detail": "`gh` targets {} but origin is {}, so the run's pull "
                          "request would open on the wrong repository. Check "
                          "`gh repo set-default` and any `upstream` remote; a "
                          "renamed repository shows up the same way.".format(
                              base_repo, origin_repo
                          ),
            })
    lookups_ok = authenticated and not base_unresolved
    open_prs = gh_open_prs(cwd) if lookups_ok else None
    if lookups_ok and open_prs is not None and len(open_prs) >= PR_LIST_LIMIT:
        blockers.append({
            "code": "pr-lookup-truncated",
            "detail": "The open-PR listing filled its {}-entry window, so an "
                      "existing run PR cannot be ruled out.".format(PR_LIST_LIMIT),
        })
    if lookups_ok and open_prs is None:
        blockers.append({
            "code": "pr-lookup-failed",
            "detail": "`gh` is authenticated but could not list open pull "
                      "requests, so an existing run PR cannot be ruled out. "
                      "Proceeding would risk opening a duplicate.",
        })
    viewer = gh_viewer(cwd) if lookups_ok and open_prs is not None else None
    if lookups_ok and open_prs is not None and viewer is None:
        blockers.append({
            "code": "gh-viewer-unknown",
            "detail": "Could not read the authenticated login, so this run's "
                      "own PR cannot be told apart from anyone else's.",
        })
    run_prs = find_run_prs(open_prs, handoff_doc, viewer) if open_prs and viewer else []
    existing_pr = run_prs[0] if len(run_prs) == 1 else None
    if existing_pr:
        # A resume checks out the run PR's own branch, so what the current
        # branch looks like says nothing about the run. Only filtered once the
        # run PR is known: a failed lookup keeps them.
        blockers = [
            b for b in blockers if b["code"] not in RESUME_IRRELEVANT_BLOCKERS
        ]
    if len(run_prs) > 1:
        blockers.append({
            "code": "pickup-run-ambiguous",
            "detail": "PRs {} all cite this handoff document, so which run to "
                      "resume is unknown. Close the stale ones or rename the "
                      "handoff document.".format(
                          ", ".join("#{}".format(pr["number"]) for pr in run_prs)
                      ),
        })
    if lookups_ok and open_prs is not None and viewer and not run_prs:
        merged = gh_merged_prs(cwd, handoff_doc, viewer)
        if merged is None:
            blockers.append({
                "code": "pr-lookup-failed",
                "detail": "`gh` could not list merged pull requests, so "
                          "whether this handoff document was already "
                          "picked up and merged is unknown.",
            })
        elif len(merged) >= MERGED_PR_LIST_LIMIT:
            blockers.append({
                "code": "merged-pr-lookup-truncated",
                "detail": "The merged-PR search filled its {}-entry window, so "
                          "an earlier run's merged PR cannot be ruled out."
                          .format(MERGED_PR_LIST_LIMIT),
            })
        else:
            finished = find_run_prs(merged, handoff_doc, viewer)
            if finished:
                blockers.append({
                    "code": "pickup-run-finished",
                    "detail": "PR #{} already merged this handoff document's "
                              "work. Running it again would repeat the work; "
                              "write a new handoff document for what remains."
                              .format(finished[-1]["number"]),
                })
    branch = facts["current_branch"]
    # The run's own pull request is never "another" one on its branch.
    others = [
        pr for pr in open_prs or []
        if not existing_pr or pr.get("number") != existing_pr["number"]
    ]
    current_branch_pr = (
        find_branch_pr(others, branch)
        if others and branch and not facts["on_default_branch"]
        and not facts["detached_head"]
        else None
    )
    # The branch Phase 1 pushes to: a resume checks out the run PR's own branch
    # and leaves the current one, so that is where a second open PR matters.
    push_branch = existing_pr["headRefName"] if existing_pr else branch
    push_branch_pr = (
        current_branch_pr if not existing_pr
        else find_branch_pr(others, push_branch)
    )
    if push_branch_pr:
        blockers.append({
            "code": "branch-has-other-pr",
            "detail": "{} already carries PR #{}, which is not this run's. "
                      "Pushing to the branch would update it.".format(
                          push_branch, push_branch_pr["number"]
                      ),
        })

    branch_pr_merged = None
    on_live_feature_branch = (
        branch and not facts["on_default_branch"] and not facts["detached_head"]
    )
    if lookups_ok and open_prs is not None and on_live_feature_branch \
            and current_branch_pr is None and existing_pr is None:
        history = gh_branch_prs(cwd, branch)
        if history is None:
            blockers.append({
                "code": "pr-lookup-failed",
                "detail": "`gh` could not list earlier pull requests on {}, "
                          "so whether the branch was already merged or "
                          "closed is unknown.".format(branch),
            })
        elif len(history) >= BRANCH_PR_LIST_LIMIT:
            blockers.append({
                "code": "branch-history-truncated",
                "detail": "{} has at least {} earlier pull requests, filling the "
                          "listing window, so the one that decides whether the "
                          "branch was merged or closed may be out of view."
                          .format(branch, BRANCH_PR_LIST_LIMIT),
            })
        else:
            same_repo = [
                pr for pr in history
                if not pr.get("isCrossRepository") and pr.get("state") != "OPEN"
            ]
            latest = max(same_repo, key=lambda pr: pr.get("number", 0), default=None)
            if latest and latest.get("state") == "MERGED":
                within = _head_is_within(cwd, latest.get("headRefOid"))
                if within:
                    branch_pr_merged = latest["number"]
                elif within is None:
                    blockers.append({
                        "code": "branch-ancestry-unknown",
                        "detail": "Could not tell whether {} carries commits PR "
                                  "#{} never merged (its head commit may not be "
                                  "fetched). Fetch it and run again.".format(
                                      branch, latest["number"]
                                  ),
                    })
                else:
                    blockers.append({
                        "code": "branch-ahead-of-merged-pr",
                        "detail": "{} carries commits PR #{} never merged. Branching "
                                  "fresh from the default branch would leave them "
                                  "behind.".format(branch, latest["number"]),
                    })
            elif latest:
                blockers.append({
                    "code": "branch-pr-closed",
                    "detail": "{} last carried PR #{}, which was closed without "
                              "merging. Whether to build on abandoned work is "
                              "not the run's call.".format(branch, latest["number"]),
                })

    if not paths:
        # No paths were asked about, so nothing was looked up: not "checked
        # and found no owners".
        owners = {"file": None, "owners": [], "readable": True,
                  "checked": False}
    elif facts["repo_root"]:
        owners = dict(codeowners_for(facts["repo_root"], paths), checked=True)
    else:
        # Paths were asked about and there is no repository to read CODEOWNERS
        # from, so "nobody owns these" would be a silent zero. Null is unknown.
        owners = None

    result = dict(facts)
    result.update({
        "handoff_doc": {"path": str(handoff_doc), "readable": doc_readable},
        "gh_auth_state": auth_state,
        "viewer": viewer,
        "existing_pr": existing_pr,
        "current_branch_pr": current_branch_pr,
        "branch_pr_merged": branch_pr_merged,
        "codeowners": owners,
        "blockers": blockers,
    })
    return result


def _read_paths_from_stdin():
    """NUL-separated paths from stdin, decoded as UTF-8 whatever the locale.

    Undecodable bytes raise, which `main` reports as a crash rather than
    matching the wrong paths.
    """
    stream = getattr(sys.stdin, "buffer", None)
    text = stream.read().decode("utf-8") if stream else sys.stdin.read()
    return [path for path in text.split("\0") if path]


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Mechanical preconditions for a /pickup run."
    )
    parser.add_argument("--handoff-doc", required=True)
    parser.add_argument("--cwd", default=".")
    path_source = parser.add_mutually_exclusive_group()
    path_source.add_argument("--paths", nargs="*", default=[])
    path_source.add_argument(
        "--paths-from", choices=["-"],
        help="read NUL-separated paths from stdin; unlike --paths it cannot be "
             "split by the shell's argument limit or read as an option",
    )
    try:
        args = parser.parse_args(argv)
    except SystemExit as exit_signal:
        # argparse exits 0 for --help and 2 for a bad argument. Preserve that
        # distinction: --help is a successful request, not a usage error.
        return USAGE_ERROR if exit_signal.code else CLEAR

    try:
        paths = args.paths
        if args.paths_from:
            paths = _read_paths_from_stdin()
        result = collect(args.cwd, args.handoff_doc, paths)
    except Exception as error:  # noqa: BLE001
        # A traceback leaves the caller parsing an empty stdout. Keep the JSON
        # contract and give the failure its own exit code, so "blocked" never
        # has to mean "crashed".
        print(json.dumps({
            "blockers": [{
                "code": "preflight-crashed",
                "detail": "preflight.py raised {}: {}".format(
                    type(error).__name__, error
                ),
            }],
        }, indent=2, sort_keys=True))
        return CRASHED
    print(json.dumps(result, indent=2, sort_keys=True))
    return BLOCKED if result["blockers"] else CLEAR


if __name__ == "__main__":
    sys.exit(main())

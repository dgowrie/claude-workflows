#!/usr/bin/env python3
"""Tests for preflight.py.

    python3 -m unittest discover -s skills/pickup/scripts -v

Fully offline. Git facts run against real temporary repositories rather than
stubs, because the questions preflight asks git ("is this tree dirty", "am I on
the default branch") are exactly the ones a stub would answer by restating the
test's own assumption. The `gh` half is patched instead: it needs network and an
authenticated CLI, and CI has neither.
"""
import contextlib
import importlib.util
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).with_name("preflight.py")


def load():
    spec = importlib.util.spec_from_file_location("preflight", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


preflight = load()
REAL_RUN = preflight.run
# Captured before setUpModule replaces them with defaults for the other tests.
REAL_GH_BRANCH_PRS = getattr(preflight, "gh_branch_prs", None)
REAL_GH_MERGED_PRS = getattr(preflight, "gh_merged_prs", None)
REAL_GH_BASE_REPO = getattr(preflight, "gh_base_repo", None)
REAL_HAS_REMOTE = getattr(preflight, "has_remote", None)
REAL_ORIGIN_SLUG = getattr(preflight, "_origin_slug", None)

_isolated_environment = None
_default_gh_lookups = []


_temp_dirs = []


def make_temp_dir():
    """A temporary directory removed when the module's tests finish.

    `tempfile.mkdtemp` leaves its directory behind, so every run of the suite
    littered the system temp directory with repositories and scratch folders.
    """
    path = tempfile.mkdtemp()
    _temp_dirs.append(path)
    return path


def _remove_tree(path):
    def make_writable(function, target, _excinfo):
        # A test may leave a directory without write or search permission.
        try:
            os.chmod(target, stat.S_IRWXU)
            function(target)
        except OSError:
            pass

    shutil.rmtree(path, onerror=make_writable)


def setUpModule():
    """Hide the developer's git configuration from every git call, including
    the ones preflight itself makes.

    Patching only the fixture helper would leave `git_facts` reading the host's
    config, so a local `status.showUntrackedFiles=no` or `core.hooksPath` would
    change results on one machine and not another. `GIT_CONFIG_GLOBAL` needs git
    2.32; pointing `HOME` and `XDG_CONFIG_HOME` at an empty directory covers
    older git too.
    """
    global _isolated_environment
    empty_home = make_temp_dir()
    _isolated_environment = mock.patch.dict(os.environ, {
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "HOME": empty_home,
        "XDG_CONFIG_HOME": empty_home,
    })
    _isolated_environment.start()
    # `patch.dict` cannot delete keys; `stop` restores it. Left set, it
    # overrides the remote-derived host every GhAuthState test asserts.
    os.environ.pop("GH_HOST", None)
    # Default the two lookups added after the first tests were written to
    # "nothing to report", so tests that mock only the older `gh` calls never
    # reach the real CLI. Tests of the new behavior patch them again.
    global _default_gh_lookups
    _default_gh_lookups = [
        mock.patch.object(preflight, "gh_branch_prs", return_value=[],
                          create=True),
        mock.patch.object(preflight, "gh_merged_prs", return_value=[],
                          create=True),
        # A resolved, matching pair, since an unresolved side now blocks.
        mock.patch.object(preflight, "gh_base_repo",
                          return_value="github.com/me/fork",
                          create=True),
        mock.patch.object(preflight, "_origin_slug",
                          return_value="github.com/me/fork"),
        # Most fixtures are remote-less repos standing in for a working clone.
        mock.patch.object(preflight, "has_remote", return_value=True,
                          create=True),
    ]
    for patcher in _default_gh_lookups:
        patcher.start()


def tearDownModule():
    for patcher in _default_gh_lookups:
        patcher.stop()
    _isolated_environment.stop()
    for path in _temp_dirs:
        _remove_tree(path)
    del _temp_dirs[:]


VIEWER = "me"

GIT_IDENTITY = [
    "-c", "user.name=Test",
    "-c", "user.email=test@example.com",
    "-c", "commit.gpgsign=false",
]


def git(repo, *args):
    subprocess.run(
        ["git", *GIT_IDENTITY, *args],
        cwd=repo,
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def head_sha(repo):
    return subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, check=True,
        capture_output=True, text=True,
    ).stdout.strip()


def make_repo(default_branch="main"):
    """A committed repo on `default_branch`, with no remote.

    `git init -b` would be shorter but only exists from git 2.28; setting HEAD
    directly keeps the fixture working on whatever git the runner ships.
    """
    path = Path(make_temp_dir())
    git(path, "init", "-q")
    subprocess.run(
        ["git", "symbolic-ref", "HEAD", "refs/heads/" + default_branch],
        cwd=path,
        check=True,
    )
    (path / "README.md").write_text("seed\n")
    git(path, "add", "README.md")
    git(path, "commit", "-q", "-m", "seed")
    return path


def make_clone():
    """A clone of a fresh upstream repo, level with it.

    Two separate `make_repo()` calls only share a seed commit when both run in
    the same second, so a test counting commits ahead of `origin` would pass or
    fail on timing. Cloning shares history by construction.
    """
    upstream = make_repo()
    path = Path(make_temp_dir()) / "clone"
    subprocess.run(
        ["git", "clone", "-q", str(upstream), str(path)],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    return path


def add_remote(repo, upstream, origin_head=None):
    """Wire `upstream` in as `origin` and fetch it.

    `origin/HEAD` is then set explicitly, because whether `fetch` creates it
    depends on the git version (newer git does, older git and Apple's do not).
    `None` deletes it, which is the hand-wired-clone state on older git.
    """
    git(repo, "remote", "add", "origin", str(upstream))
    git(repo, "fetch", "-q", "origin")
    if origin_head is None:
        git(repo, "remote", "set-head", "origin", "-d")
    else:
        git(repo, "remote", "set-head", "origin", origin_head)


def make_unborn_repo():
    """An initialised repo with no commit yet, so HEAD points at nothing."""
    path = Path(make_temp_dir())
    git(path, "init", "-q")
    subprocess.run(
        ["git", "symbolic-ref", "HEAD", "refs/heads/main"], cwd=path, check=True
    )
    return path


def make_handoff_doc(name="handoff-thing.md"):
    """A handoff document outside any repository.

    `/handoff` writes to the OS temp directory, not the workspace, and the
    fixture has to match: dropping the document inside the repo under test would
    make the tree dirty and trip the very blocker these tests exercise.
    """
    doc = Path(make_temp_dir()) / name
    doc.write_text("# Handoff\n")
    return str(doc)


SKIP_AS_ROOT = unittest.skipIf(
    hasattr(os, "geteuid") and os.geteuid() == 0,
    "root reads regardless of mode bits",
)


def locked_directory(test):
    """A directory with mode 000, restored on cleanup so tempdir removal works.

    `Path.is_file` and `is_dir` raise on EACCES rather than returning False, on
    both 3.9 and 3.13, so anything beneath this directory is a crash probe.
    """
    locked = Path(make_temp_dir()) / "locked"
    locked.mkdir()
    locked.chmod(0o000)
    test.addCleanup(locked.chmod, 0o755)
    return locked


class Run(unittest.TestCase):
    """`run` never raises: a traceback would leave a caller that parses stdout
    as JSON with nothing to parse."""

    def test_returns_code_and_unstripped_stdout(self):
        code, out = preflight.run([sys.executable, "-c", "print(' x')"], ".")
        self.assertEqual((code, out), (0, " x\n"))

    def test_timeout_maps_to_the_timeout_exit(self):
        code, out = preflight.run(
            [sys.executable, "-c", "import time; time.sleep(5)"], ".", timeout=0.2
        )
        self.assertEqual((code, out), (preflight.TIMEOUT_EXIT, ""))

    def test_missing_executable_maps_to_failure(self):
        self.assertEqual(
            preflight.run(["definitely-not-a-command-xyz"], "."),
            (preflight.EXEC_FAILED_EXIT, ""),
        )

    def test_missing_cwd_maps_to_failure(self):
        missing = Path(make_temp_dir()) / "gone"
        self.assertEqual(
            preflight.run(["git", "status"], missing),
            (preflight.EXEC_FAILED_EXIT, ""),
        )


def git_unchecked(repo, *args):
    """For git commands expected to stop partway with a non-zero exit."""
    subprocess.run(
        ["git", *GIT_IDENTITY, *args],
        cwd=repo,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def start_empty_cherry_pick(repo):
    """Leave a cherry-pick stopped with nothing left to commit.

    The picked change is already on main, so the tree is clean and only
    CHERRY_PICK_HEAD records that an operation is in flight.
    """
    git(repo, "checkout", "-q", "-b", "side")
    (repo / "README.md").write_text("changed\n")
    git(repo, "commit", "-q", "-am", "change")
    git(repo, "checkout", "-q", "main")
    git(repo, "cherry-pick", "side")
    git_unchecked(repo, "cherry-pick", "side")


class GitFacts(unittest.TestCase):
    def test_clean_repo_on_default_branch(self):
        repo = make_repo()
        facts = preflight.git_facts(repo)
        self.assertEqual(Path(facts["repo_root"]).resolve(), repo.resolve())
        self.assertEqual(facts["current_branch"], "main")
        self.assertTrue(facts["tree_clean"])
        self.assertEqual(facts["dirty_paths"], [])
        self.assertTrue(facts["on_default_branch"])

    def test_feature_branch_is_not_default(self):
        repo = make_repo()
        git(repo, "checkout", "-q", "-b", "feat/thing")
        facts = preflight.git_facts(repo)
        self.assertEqual(facts["current_branch"], "feat/thing")
        self.assertFalse(facts["on_default_branch"])

    def test_tag_sharing_the_branch_name_does_not_disguise_the_branch(self):
        """`rev-parse --abbrev-ref HEAD` disambiguates to `heads/main` when a
        tag is also called `main`. That no longer equals the default branch,
        so a run sitting on the default branch reads as on a feature branch
        and keeps it, committing straight onto main."""
        repo = make_repo()
        git(repo, "tag", "main")
        facts = preflight.git_facts(repo)
        self.assertEqual(facts["current_branch"], "main")
        self.assertTrue(facts["on_default_branch"])

    def test_tag_sharing_a_branch_name_without_a_remote(self):
        repo = make_repo(default_branch="develop")
        git(repo, "tag", "develop")
        facts = preflight.git_facts(repo)
        self.assertEqual(facts["default_branch"], "develop")
        self.assertTrue(facts["on_default_branch"])

    def test_detached_head_has_no_current_branch(self):
        repo = make_repo()
        git(repo, "checkout", "-q", "--detach")
        self.assertIsNone(preflight.git_facts(repo)["current_branch"])

    def test_no_operation_in_a_quiet_repo(self):
        self.assertIsNone(preflight.git_facts(make_repo())["operation_in_progress"])

    def test_merge_in_progress_is_reported(self):
        repo = make_repo()
        git(repo, "checkout", "-q", "-b", "side")
        (repo / "side.txt").write_text("side\n")
        git(repo, "add", "side.txt")
        git(repo, "commit", "-q", "-m", "side")
        git(repo, "checkout", "-q", "main")
        git(repo, "merge", "-q", "--no-commit", "--no-ff", "side")
        self.assertEqual(preflight.git_facts(repo)["operation_in_progress"], "merge")

    def test_empty_cherry_pick_reads_clean_but_is_reported(self):
        """Nothing left to commit, so the tree looks clean. The next commit
        would still complete the cherry-pick, and on a kept feature branch a
        stopped merge would turn it into a two-parent merge commit."""
        repo = make_repo()
        start_empty_cherry_pick(repo)
        facts = preflight.git_facts(repo)
        self.assertTrue(facts["tree_clean"])
        self.assertEqual(facts["operation_in_progress"], "cherry-pick")

    def test_operation_in_a_linked_worktree_is_reported(self):
        """In a linked worktree `.git` is a file, not a directory, so state
        files have to be located through git rather than under `cwd/.git`."""
        repo = make_repo()
        linked = Path(make_temp_dir()) / "linked"
        git(repo, "worktree", "add", "-q", "-b", "wt", str(linked))
        git(linked, "checkout", "-q", "-b", "side")
        (linked / "side.txt").write_text("side\n")
        git(linked, "add", "side.txt")
        git(linked, "commit", "-q", "-m", "side")
        git(linked, "checkout", "-q", "wt")
        git(linked, "merge", "-q", "--no-commit", "--no-ff", "side")
        self.assertEqual(
            preflight.git_facts(linked)["operation_in_progress"], "merge"
        )

    def test_master_repo_detected_as_default(self):
        repo = make_repo(default_branch="master")
        facts = preflight.git_facts(repo)
        self.assertEqual(facts["default_branch"], "master")
        self.assertTrue(facts["on_default_branch"])

    def test_remote_default_is_used_when_origin_head_is_unset(self):
        """`git remote add` plus a fetch never sets `origin/HEAD`, so this is the
        ordinary state of a hand-wired clone, not an exotic one. Falling back to
        the current branch there reports a feature branch as the default."""
        upstream = make_repo()
        repo = make_repo(default_branch="trunk")
        add_remote(repo, upstream)
        git(repo, "checkout", "-q", "-b", "feat/x")
        facts = preflight.git_facts(repo)
        self.assertEqual(facts["default_branch"], "main")
        self.assertFalse(facts["on_default_branch"])

    def test_unresolvable_default_with_a_remote_is_unknown(self):
        upstream = make_repo(default_branch="develop")
        repo = make_repo(default_branch="trunk")
        add_remote(repo, upstream)
        git(repo, "checkout", "-q", "-b", "feat/x")
        facts = preflight.git_facts(repo)
        self.assertIsNone(facts["default_branch"])
        self.assertFalse(facts["on_default_branch"])

    def test_local_main_is_not_the_default_when_the_remote_lacks_it(self):
        """By the time the local fallback runs, `origin/main` and
        `origin/master` are known absent, so with a remote it can only name a
        branch Phase 1 then fails to find as `origin/<default>`."""
        upstream = make_repo(default_branch="develop")
        repo = make_repo()
        add_remote(repo, upstream)
        facts = preflight.git_facts(repo)
        self.assertIsNone(facts["default_branch"])
        self.assertFalse(facts["on_default_branch"])

    def test_default_branch_containing_a_slash_is_kept_whole(self):
        upstream = make_repo(default_branch="release/x")
        repo = make_repo(default_branch="trunk")
        add_remote(repo, upstream, origin_head="release/x")
        facts = preflight.git_facts(repo)
        self.assertEqual(facts["default_branch"], "release/x")

    def test_current_branch_is_default_only_without_a_remote(self):
        repo = make_repo(default_branch="develop")
        facts = preflight.git_facts(repo)
        self.assertEqual(facts["default_branch"], "develop")
        self.assertTrue(facts["on_default_branch"])

    def test_modified_file_is_dirty(self):
        repo = make_repo()
        (repo / "README.md").write_text("changed\n")
        facts = preflight.git_facts(repo)
        self.assertFalse(facts["tree_clean"])
        self.assertIn("README.md", facts["dirty_paths"])

    def test_untracked_file_is_dirty(self):
        """Untracked counts. An unattended run must not bulldoze work whose
        origin it cannot establish, and untracked files are the case where it
        has the least idea what it would be destroying."""
        repo = make_repo()
        (repo / "stray.txt").write_text("who put this here\n")
        facts = preflight.git_facts(repo)
        self.assertFalse(facts["tree_clean"])
        self.assertIn("stray.txt", facts["dirty_paths"])

    def test_staged_file_is_dirty(self):
        repo = make_repo()
        (repo / "new.txt").write_text("staged\n")
        git(repo, "add", "new.txt")
        facts = preflight.git_facts(repo)
        self.assertFalse(facts["tree_clean"])
        self.assertIn("new.txt", facts["dirty_paths"])

    def test_untracked_file_is_dirty_when_config_hides_untracked(self):
        """`status.showUntrackedFiles=no` can come from user, repo, or system
        config, none of which the script controls. Honouring it would empty the
        status output and let the dirty-tree gate fail open."""
        repo = make_repo()
        git(repo, "config", "status.showUntrackedFiles", "no")
        (repo / "stray.txt").write_text("hidden by config\n")
        facts = preflight.git_facts(repo)
        self.assertFalse(facts["tree_clean"])
        self.assertIn("stray.txt", facts["dirty_paths"])

    def test_dirty_submodule_is_dirty_when_config_ignores_it(self):
        """`submodule.<name>.ignore` hides a modified submodule from status the
        same way, and is just as outside the script's control."""
        inner = make_repo()
        repo = make_repo()
        git(repo, "-c", "protocol.file.allow=always",
            "submodule", "add", "-q", str(inner), "sub")
        git(repo, "commit", "-q", "-m", "add submodule")
        git(repo, "config", "submodule.sub.ignore", "all")
        (repo / "sub" / "README.md").write_text("changed inside\n")
        facts = preflight.git_facts(repo)
        self.assertFalse(facts["tree_clean"])
        self.assertIn("sub", facts["dirty_paths"])

    def test_unicode_line_separator_in_a_name_is_still_dirty(self):
        """`str.splitlines` also breaks on U+0085 and similar, which git does
        not treat as line ends. With `core.quotePath=false` such a name reaches
        the parser raw, splits into fragments too short to keep, and the tree
        reads as clean."""
        repo = make_repo()
        git(repo, "config", "core.quotePath", "false")
        (repo / "\u0085x").write_text("odd name\n")
        facts = preflight.git_facts(repo)
        self.assertFalse(facts["tree_clean"])
        self.assertIn("\u0085x", facts["dirty_paths"])

    def test_staged_rename_reports_the_new_path(self):
        repo = make_repo()
        git(repo, "mv", "README.md", "RENAMED.md")
        facts = preflight.git_facts(repo)
        self.assertEqual(facts["dirty_paths"], ["RENAMED.md"])

    def test_intent_to_add_rename_reports_the_new_path_and_drops_the_origin(self):
        """`git add -N` on a moved file reports the rename in the second status
        column. Reading only the first left the origin path in the list, and a
        garbled one at that."""
        repo = make_repo()
        (repo / "README.md").rename(repo / "RENAMED.md")
        git(repo, "add", "-N", "RENAMED.md")
        facts = preflight.git_facts(repo)
        self.assertEqual(facts["dirty_paths"], ["RENAMED.md"])

    def test_failed_status_reports_unknown_rather_than_clean(self):
        """A gate that fails open is worse than no gate. When `git status`
        fails its output is empty, which looks exactly like a clean tree; the
        run must refuse rather than proceed on an unknown tree state."""
        repo = make_repo()
        real_run = preflight.run

        def fake_run(args, cwd):
            if "status" in args:
                return 1, ""
            return real_run(args, cwd)

        with mock.patch.object(preflight, "run", side_effect=fake_run):
            facts = preflight.git_facts(repo)
        self.assertFalse(facts["status_ok"])
        self.assertFalse(facts["tree_clean"])

    def test_successful_status_is_marked_ok(self):
        repo = make_repo()
        facts = preflight.git_facts(repo)
        self.assertTrue(facts["status_ok"])

    def test_detached_head_is_reported(self):
        """`rev-parse --abbrev-ref HEAD` prints the literal "HEAD" when detached,
        which reads as an ordinary branch name. Left unflagged, the run commits
        onto a detached HEAD and the work is orphaned."""
        repo = make_repo()
        git(repo, "checkout", "-q", "--detach")
        facts = preflight.git_facts(repo)
        self.assertTrue(facts["detached_head"])

    def test_unborn_branch_is_reported(self):
        """An unborn HEAD also prints "HEAD", and the default-branch fallback
        then returns that same string, making on_default_branch trivially true."""
        repo = make_unborn_repo()
        facts = preflight.git_facts(repo)
        self.assertTrue(facts["unborn_branch"])
        self.assertNotEqual(facts["default_branch"], "HEAD")
        self.assertFalse(facts["on_default_branch"])

    def test_ordinary_repo_is_neither_detached_nor_unborn(self):
        repo = make_repo()
        facts = preflight.git_facts(repo)
        self.assertFalse(facts["detached_head"])
        self.assertFalse(facts["unborn_branch"])

    def test_non_repo_reports_no_root(self):
        outside = Path(make_temp_dir())
        facts = preflight.git_facts(outside)
        self.assertIsNone(facts["repo_root"])


class Codeowners(unittest.TestCase):
    def test_absent_file_yields_no_owners(self):
        repo = make_repo()
        result = preflight.codeowners_for(repo, ["skills/pickup/SKILL.md"])
        self.assertIsNone(result["file"])
        self.assertEqual(result["owners"], [])

    def test_owners_file_in_dot_github_is_found_and_read(self):
        """The catch-all `*` never exercises glob matching; what this covers is
        locating `.github/CODEOWNERS`."""
        repo = make_repo()
        (repo / ".github").mkdir()
        (repo / ".github" / "CODEOWNERS").write_text("* @default-owner\n")
        result = preflight.codeowners_for(repo, ["skills/pickup/SKILL.md"])
        self.assertEqual(result["owners"], ["@default-owner"])
        self.assertTrue(result["file"].endswith(".github/CODEOWNERS"))

    def test_last_matching_rule_wins(self):
        repo = make_repo()
        (repo / "CODEOWNERS").write_text(
            "* @default-owner\n"
            "skills/ @skills-team\n"
        )
        result = preflight.codeowners_for(repo, ["skills/pickup/SKILL.md"])
        self.assertEqual(result["owners"], ["@skills-team"])

    def test_a_negated_pattern_matches_nothing_even_a_file_named_like_it(self):
        """GitHub does not support negation, so `!foo` is not a pattern for a
        file literally called `!foo` either."""
        repo = make_repo()
        (repo / "CODEOWNERS").write_text("* @default-owner\n!foo @other\n")
        result = preflight.codeowners_for(repo, ["!foo"])
        self.assertEqual(result["owners"], ["@default-owner"])

    def test_comments_and_blank_lines_ignored(self):
        repo = make_repo()
        (repo / "CODEOWNERS").write_text(
            "# ownership\n"
            "\n"
            "*.md @docs-team\n"
        )
        result = preflight.codeowners_for(repo, ["README.md"])
        self.assertEqual(result["owners"], ["@docs-team"])

    def test_owners_from_several_paths_are_unioned(self):
        repo = make_repo()
        (repo / "CODEOWNERS").write_text(
            "skills/ @skills-team\n"
            "*.yml @ci-team\n"
        )
        result = preflight.codeowners_for(
            repo, ["skills/pickup/SKILL.md", ".github/workflows/tests.yml"]
        )
        self.assertEqual(sorted(result["owners"]), ["@ci-team", "@skills-team"])

    def test_unmatched_path_contributes_nothing(self):
        repo = make_repo()
        (repo / "CODEOWNERS").write_text("docs/ @docs-team\n")
        result = preflight.codeowners_for(repo, ["skills/pickup/SKILL.md"])
        self.assertEqual(result["owners"], [])
        self.assertTrue(result["readable"])

    def test_anchored_patterns_match_only_at_the_root(self):
        """A leading `/` anchors a CODEOWNERS rule to the repository root.
        Stripping it before deciding which branch to take sends anchored rules
        down the basename path, which names owners for files they do not own."""
        repo = make_repo()
        (repo / "CODEOWNERS").write_text(
            "/*.md @root-glob\n"
            "/README.md @root-literal\n"
        )
        self.assertEqual(
            preflight.codeowners_for(repo, ["docs/sub/file.md"])["owners"], []
        )
        self.assertEqual(
            preflight.codeowners_for(repo, ["docs/README.md"])["owners"], []
        )
        self.assertEqual(
            preflight.codeowners_for(repo, ["README.md"])["owners"], ["@root-literal"]
        )
        self.assertEqual(
            preflight.codeowners_for(repo, ["CHANGELOG.md"])["owners"], ["@root-glob"]
        )

    def test_anchored_directory_still_matches_below_itself(self):
        repo = make_repo()
        (repo / "CODEOWNERS").write_text("/docs @docs-team\n")
        result = preflight.codeowners_for(repo, ["docs/sub/file.md"])
        self.assertEqual(result["owners"], ["@docs-team"])

    def test_star_does_not_cross_a_path_separator(self):
        """Python's fnmatch lets `*` match `/`, so `docs/*.md` would otherwise
        claim ownership of `docs/sub/file.md` and name the wrong reviewer."""
        repo = make_repo()
        (repo / "CODEOWNERS").write_text("docs/*.md @docs-team\n")
        nested = preflight.codeowners_for(repo, ["docs/sub/file.md"])
        self.assertEqual(nested["owners"], [])
        direct = preflight.codeowners_for(repo, ["docs/file.md"])
        self.assertEqual(direct["owners"], ["@docs-team"])

    def test_directory_prefix_still_matches_at_any_depth(self):
        repo = make_repo()
        (repo / "CODEOWNERS").write_text("skills/ @skills-team\n")
        result = preflight.codeowners_for(repo, ["skills/pickup/scripts/preflight.py"])
        self.assertEqual(result["owners"], ["@skills-team"])

    def owners(self, rules, path):
        repo = make_repo()
        (repo / "CODEOWNERS").write_text(rules)
        return preflight.codeowners_for(repo, [path])["owners"]

    def test_unanchored_directory_matches_at_any_depth(self):
        """GitHub's `apps/` example owns an `apps` directory anywhere. Missing
        a nested match is not harmless under last-match-wins: the earlier
        catch-all wins instead, and the wrong team is asked to review."""
        rules = "* @default\ndocs/ @docs\n"
        self.assertEqual(self.owners(rules, "src/docs/a.md"), ["@docs"])

    def test_double_star_matches_a_directory_at_any_depth(self):
        rules = "* @default\n**/logs @logs\n"
        self.assertEqual(self.owners(rules, "x/logs/y.txt"), ["@logs"])
        self.assertEqual(self.owners(rules, "logs/y.txt"), ["@logs"])

    def test_bare_name_matches_a_directory_as_well_as_a_file(self):
        rules = "* @default\nbuild @build\n"
        self.assertEqual(self.owners(rules, "build/out.js"), ["@build"])
        self.assertEqual(self.owners(rules, "src/build/out.js"), ["@build"])
        self.assertEqual(self.owners(rules, "tools/build"), ["@build"])

    def test_inner_slash_anchors_the_pattern(self):
        """Under gitignore rules a slash before the end anchors a pattern to
        the root, so `docs/api/` must not claim `src/docs/api/`."""
        rules = "* @default\ndocs/api/ @api\n"
        self.assertEqual(self.owners(rules, "docs/api/x.md"), ["@api"])
        self.assertEqual(self.owners(rules, "src/docs/api/x.md"), ["@default"])

    def test_rule_without_owners_clears_ownership(self):
        """GitHub's own example: an owner-less `/apps/github` leaves that
        directory unowned. Skipping the line hands it to the rule above."""
        rules = "/apps/ @octocat\n/apps/github\n"
        self.assertEqual(self.owners(rules, "apps/github/x.js"), [])
        self.assertEqual(self.owners(rules, "apps/other/x.js"), ["@octocat"])

    def test_trailing_star_does_not_claim_nested_files(self):
        """GitHub's own example: `docs/*` matches `docs/getting-started.md` but
        not `docs/build-app/troubleshooting.md`. Treating the matched directory
        `docs/build-app` as owning its contents hands nested docs to the wrong
        team under last-match-wins."""
        rules = "* @default\ndocs/* @docs\n"
        self.assertEqual(self.owners(rules, "docs/getting-started.md"), ["@docs"])
        self.assertEqual(
            self.owners(rules, "docs/build-app/troubleshooting.md"), ["@default"]
        )

    def test_root_star_claims_only_root_files(self):
        rules = "* @default\n/* @root\n"
        self.assertEqual(self.owners(rules, "README.md"), ["@root"])
        self.assertEqual(self.owners(rules, "src/x.py"), ["@default"])

    def test_partial_wildcard_directory_still_claims_its_contents(self):
        rules = "* @default\npackages/app-* @apps\n"
        self.assertEqual(self.owners(rules, "packages/app-web/src/i.ts"), ["@apps"])

    def test_brackets_are_not_a_character_range(self):
        rules = "* @default\nfile[ab].md @range\n"
        self.assertEqual(self.owners(rules, "filea.md"), ["@default"])

    def test_negation_is_not_supported(self):
        rules = "*.md @docs\n!README.md @nobody\n"
        self.assertEqual(self.owners(rules, "README.md"), ["@docs"])

    def test_matching_is_case_sensitive(self):
        rules = "* @default\n*.MD @shouty\n"
        self.assertEqual(self.owners(rules, "README.md"), ["@default"])

    def test_undecodable_file_reports_unreadable_rather_than_no_owners(self):
        """An empty owner list must mean "no rule matched", never "the file
        could not be read". Collapsing the two is a silent zero: the run would
        report nobody owns the code when it simply failed to look."""
        repo = make_repo()
        (repo / "CODEOWNERS").write_bytes(b"\xff\xfe* @default-owner\n")
        result = preflight.codeowners_for(repo, ["skills/pickup/SKILL.md"])
        self.assertFalse(result["readable"])
        self.assertEqual(result["owners"], [])

    @SKIP_AS_ROOT
    def test_unreadable_file_does_not_raise(self):
        repo = make_repo()
        owners_file = repo / "CODEOWNERS"
        owners_file.write_text("* @default-owner\n")
        owners_file.chmod(0o000)
        try:
            result = preflight.codeowners_for(repo, ["skills/pickup/SKILL.md"])
        finally:
            owners_file.chmod(0o644)
        self.assertFalse(result["readable"])
        self.assertEqual(result["owners"], [])

    @SKIP_AS_ROOT
    def test_unsearchable_location_reports_unreadable_rather_than_raising(self):
        """When a CODEOWNERS location cannot even be probed, whether a file
        exists there is unknown, which is not the same as there being none."""
        repo = make_repo()
        github = repo / ".github"
        github.mkdir()
        (github / "CODEOWNERS").write_text("* @default-owner\n")
        github.chmod(0o000)
        self.addCleanup(github.chmod, 0o755)
        result = preflight.codeowners_for(repo, ["skills/pickup/SKILL.md"])
        self.assertFalse(result["readable"])

    def test_absent_file_counts_as_readable(self):
        """No CODEOWNERS is a known state, not a failure to read one."""
        repo = make_repo()
        result = preflight.codeowners_for(repo, ["skills/pickup/SKILL.md"])
        self.assertTrue(result["readable"])


class UnknownGitHubHost(unittest.TestCase):
    """When the host `origin` points at cannot be established, falling back to
    github.com would check a login on a host the repository may not use."""

    def host_of(self, url):
        repo = make_repo()
        if url is not None:
            git(repo, "remote", "add", "origin", url)
        with mock.patch.dict(os.environ, {}), \
             mock.patch.object(preflight, "run", side_effect=lambda a, c, timeout=None:
                               (255, "") if a[0] == "ssh" else REAL_RUN(a, c, timeout)):
            os.environ.pop("GH_HOST", None)
            return preflight._github_host(repo)

    def test_an_unreadable_or_hostless_origin_has_no_host(self):
        for url in (None, "/srv/git/repo.git", "file:///srv/git/repo.git"):
            with self.subTest(url=url):
                self.assertIsNone(self.host_of(url))

    def test_a_readable_origin_still_has_its_host(self):
        self.assertEqual(self.host_of("https://ghe.example.com/o/r.git"),
                         "ghe.example.com")

    def test_the_auth_check_makes_no_gh_call_without_a_host(self):
        repo = make_repo()
        calls = []

        def fake(args, cwd, timeout=None):
            calls.append(args)
            return REAL_RUN(args, cwd, timeout)

        with mock.patch.dict(os.environ, {}), \
             mock.patch.object(preflight, "run", side_effect=fake):
            os.environ.pop("GH_HOST", None)
            state = preflight.gh_auth_state(repo)
            viewer = preflight.gh_viewer(repo)
        self.assertEqual(state, "unknown-host")
        self.assertIsNone(viewer)
        self.assertFalse([c for c in calls if c[0] == "gh"])

    def collect(self, remote_present):
        repo = make_repo()
        with mock.patch.object(preflight, "gh_auth_state",
                               return_value="unknown-host"), \
             mock.patch.object(preflight, "gh_open_prs", return_value=[]), \
             mock.patch.object(preflight, "has_remote",
                               return_value=remote_present):
            return preflight.collect(repo, make_handoff_doc())

    def test_it_blocks_by_name_when_there_is_a_remote(self):
        blockers = {b["code"]: b for b in self.collect(True)["blockers"]}
        self.assertIn("gh-host-unknown", blockers)
        self.assertIn("missing", blockers["gh-host-unknown"]["detail"])
        codes = list(blockers)
        self.assertNotIn("gh-unauthenticated", codes)

    def test_it_is_not_blamed_when_the_missing_remote_is_the_cause(self):
        codes = [b["code"] for b in self.collect(False)["blockers"]]
        self.assertIn("no-remote", codes)
        self.assertNotIn("gh-host-unknown", codes)


class GhAuthState(unittest.TestCase):
    def auth_args(self, repo, environment=None, ssh_config=None):
        """The `gh auth status` argv, with git real and gh and ssh stubbed.

        `ssh` is always stubbed: `ssh -G` reads the config under the passwd
        home, which the module's empty `HOME` does not hide. `ssh_config` is
        what `ssh -G` prints; None makes it fail.
        """
        real_run = preflight.run
        self.calls = []

        def fake_run(args, cwd, timeout=None):
            self.calls.append(args)
            if args[0] == "gh":
                return 0, ""
            if args[0] == "ssh":
                return (0, ssh_config) if ssh_config is not None else (255, "")
            return real_run(args, cwd, timeout)

        with mock.patch.dict(os.environ, environment or {}), \
             mock.patch.object(preflight, "run", side_effect=fake_run):
            preflight.gh_auth_state(repo)
        return next(
            call for call in self.calls if call[:3] == ["gh", "auth", "status"]
        )

    def hostname_in(self, args):
        return args[args.index("--hostname") + 1]

    def test_ssh_alias_resolves_to_its_real_host(self):
        """gh translates an SSH alias through `ssh -G` before choosing a host,
        so `git@github-work:...` talks to github.com. Scoping auth to the alias
        reports a working login as unauthenticated and blocks every run."""
        repo = make_repo()
        git(repo, "remote", "add", "origin", "git@github-work:org/repo.git")
        args = self.auth_args(
            repo, ssh_config="user git\nhostname github.com\nport 22\n"
        )
        self.assertEqual(self.hostname_in(args), "github.com")

    def test_ssh_over_port_443_maps_to_github_com(self):
        """GitHub's documented port-443 setup uses `ssh.github.com`, which gh
        maps back to github.com; no alias is involved."""
        repo = make_repo()
        git(repo, "remote", "add", "origin",
            "ssh://git@ssh.github.com:443/org/repo.git")
        args = self.auth_args(repo, ssh_config="hostname ssh.github.com\n")
        self.assertEqual(self.hostname_in(args), "github.com")

    def test_failed_ssh_lookup_keeps_the_parsed_host(self):
        repo = make_repo()
        git(repo, "remote", "add", "origin", "git@ghe.example.com:org/repo.git")
        args = self.auth_args(repo, ssh_config=None)
        self.assertEqual(self.hostname_in(args), "ghe.example.com")

    def test_https_remote_does_not_consult_ssh(self):
        repo = make_repo()
        git(repo, "remote", "add", "origin", "https://github.com/org/repo.git")
        self.auth_args(repo, ssh_config="hostname elsewhere.example\n")
        self.assertFalse([call for call in self.calls if call[0] == "ssh"])

    def test_scoped_to_the_remote_host_and_active_account(self):
        """Unscoped, `gh auth status` exits 1 when any account on any host has
        a problem, so a stale second login blocks every run. Only the account
        the run will actually use matters."""
        repo = make_repo()
        git(repo, "remote", "add", "origin", "git@ghe.example.com:org/repo.git")
        args = self.auth_args(repo)
        self.assertIn("--active", args)
        self.assertEqual(args[args.index("--hostname") + 1], "ghe.example.com")

    def test_https_remote_host_is_parsed(self):
        repo = make_repo()
        git(repo, "remote", "add", "origin", "https://github.com/org/repo.git")
        args = self.auth_args(repo)
        self.assertEqual(args[args.index("--hostname") + 1], "github.com")

    def test_gh_host_overrides_the_remote(self):
        repo = make_repo()
        git(repo, "remote", "add", "origin", "https://github.com/org/repo.git")
        args = self.auth_args(repo, {"GH_HOST": "ghe.example.com"})
        self.assertEqual(args[args.index("--hostname") + 1], "ghe.example.com")

    def test_unauthenticated_does_not_claim_more_than_exit_1_says(self):
        """`gh auth status` exits 1 for no login, an invalid token, and for an
        API it could not reach (a proxy or TLS failure), so the blocker names all
        three instead of calling it a credential problem."""
        repo = make_repo()
        with mock.patch.object(preflight, "gh_auth_state",
                               return_value="unauthenticated"), \
             mock.patch.object(preflight, "gh_open_prs", return_value=[]):
            result = preflight.collect(repo, make_handoff_doc())
        detail = {b["code"]: b["detail"] for b in result["blockers"]}[
            "gh-unauthenticated"]
        for phrase in ("no login", "invalid token", "could not be reached"):
            self.assertIn(phrase, detail)

    def test_exit_codes_map_to_states(self):
        for code, state in ((0, "ok"), (1, "unauthenticated"),
                            (preflight.TIMEOUT_EXIT, "timeout"),
                            (preflight.EXEC_FAILED_EXIT, "unavailable"),
                            (preflight.OUTPUT_UNDECODABLE_EXIT, "unavailable"),
                            (2, "unavailable"), (4, "unavailable"),
                            (-9, "unavailable"), (-15, "unavailable")):
            with self.subTest(code=code), \
                 mock.patch.object(preflight, "_github_host",
                                   return_value="github.com"), \
                 mock.patch.object(preflight, "run", return_value=(code, "")):
                self.assertEqual(preflight.gh_auth_state("."), state)


class GhOpenPrs(unittest.TestCase):
    """`None` means the lookup failed; `[]` means the repo genuinely has no open
    PRs. Collapsing them is a silent zero with an outward-facing consequence: a
    resume that cannot see its own PR opens a duplicate one."""

    def test_valid_empty_list_is_empty(self):
        with mock.patch.object(preflight, "run", return_value=(0, "[]\n")):
            self.assertEqual(preflight.gh_open_prs("."), [])

    def test_populated_list_is_parsed(self):
        payload = '[{"number": 3, "body": "x"}]'
        with mock.patch.object(preflight, "run", return_value=(0, payload)):
            self.assertEqual(preflight.gh_open_prs(".")[0]["number"], 3)

    def test_command_failure_is_none(self):
        with mock.patch.object(preflight, "run", return_value=(1, "")):
            self.assertIsNone(preflight.gh_open_prs("."))

    def test_unparsable_output_is_none(self):
        with mock.patch.object(preflight, "run", return_value=(0, "not json")):
            self.assertIsNone(preflight.gh_open_prs("."))

    def test_empty_output_is_none(self):
        """`gh pr list --json` prints `[]` when there is nothing. Silence means
        something went wrong, so it is a failure rather than an empty result."""
        with mock.patch.object(preflight, "run", return_value=(0, "")):
            self.assertIsNone(preflight.gh_open_prs("."))


def make_pr(number, body=None, login=VIEWER, head="feat/other", fork=False):
    return {
        "number": number,
        "body": body,
        "author": {"login": login},
        "headRefName": head,
        "isCrossRepository": fork,
    }


def citing(handoff_name):
    return "Picked up from `{}`.".format(handoff_name)


class FindRunPrs(unittest.TestCase):
    """Resume detection. Keyed on the handoff document a PR body cites, not on
    the branch name, so a run resumes even from a differently named branch."""

    HANDOFF = "/tmp/scratch/handoff-featurecard-layout.md"
    NAME = "handoff-featurecard-layout.md"

    def numbers(self, prs):
        return [pr["number"] for pr in preflight.find_run_prs(prs, self.HANDOFF, VIEWER)]

    def test_no_open_prs(self):
        self.assertEqual(self.numbers([]), [])

    def test_body_citing_the_handoff_matches(self):
        self.assertEqual(self.numbers([make_pr(7, citing(self.NAME))]), [7])

    def test_unrelated_prs_do_not_match(self):
        prs = [make_pr(4, "unrelated work"), make_pr(5, citing("handoff-other.md"))]
        self.assertEqual(self.numbers(prs), [])

    def test_a_name_containing_the_basename_does_not_match(self):
        """A substring test lets `old-handoff-featurecard-layout.md` claim the
        run as well as the real PR."""
        prs = [make_pr(5, citing("old-" + self.NAME)), make_pr(9, citing(self.NAME))]
        self.assertEqual(self.numbers(prs), [9])

    def test_a_bare_mention_is_not_a_citation(self):
        self.assertEqual(self.numbers([make_pr(5, "see " + self.NAME)]), [])

    def test_another_authors_pr_is_never_adopted(self):
        """The mandate forbids touching any pull request but the run's own. A
        colleague's PR that happens to cite the same name is not one."""
        prs = [make_pr(5, citing(self.NAME), login="someone")]
        self.assertEqual(self.numbers(prs), [])

    def test_prose_that_quotes_the_citation_is_not_a_citation(self):
        """A PR about this very skill can quote a run's citation; adopting it
        would check it out and push to it."""
        cite = citing(self.NAME)
        bodies = (
            "This is not: " + cite,
            "> " + cite,
            "```\n" + cite + "\n```",
            "## Notes\n" + cite,
            "Intro line\n" + cite,
        )
        for body in bodies:
            with self.subTest(body=body):
                self.assertEqual(self.numbers([make_pr(5, body)]), [])

    def test_a_longer_name_sharing_the_prefix_is_not_the_citation(self):
        """The run writes a sentence ending in a period. A line that merely
        starts with the same words, such as a backup copy's name, is not it."""
        prefix = "Picked up from `{}`".format(self.NAME)
        for body in (prefix + "-backup.", prefix + " and more", prefix):
            with self.subTest(body=body):
                self.assertEqual(self.numbers([make_pr(5, body)]), [])

    def test_text_glued_onto_the_closing_period_is_not_the_citation(self):
        """The run writes the sentence and then a space or a line break. A
        suffix attached to the period is not what the run wrote."""
        cite = citing(self.NAME)
        for suffix in ("x", "5", ".", "`", "-evil"):
            with self.subTest(suffix=suffix):
                self.assertEqual(self.numbers([make_pr(5, cite + suffix)]), [])

    def test_whitespace_or_the_end_of_the_line_after_the_period_is_a_citation(self):
        cite = citing(self.NAME)
        for body in (cite, cite + " Closes #1", cite + "\tMode: afk", cite + "\nMore"):
            with self.subTest(body=body):
                self.assertEqual(self.numbers([make_pr(5, body)]), [5])

    def test_the_citation_survives_layout_the_run_does_not_control(self):
        cite = citing(self.NAME)
        bodies = (
            cite + " Closes #123.",
            cite + "\r\n\r\nPhase: 2",
            "\n\n" + cite,
            "  " + cite,
        )
        for body in bodies:
            with self.subTest(body=body):
                self.assertEqual(self.numbers([make_pr(5, body)]), [5])

    def test_a_fork_pr_citing_the_handoff_is_never_adopted(self):
        """Fork workflows are out of scope, and resuming one would check out
        and push to a branch outside this repository."""
        prs = [make_pr(5, citing(self.NAME), fork=True)]
        self.assertEqual(self.numbers(prs), [])

    def test_every_match_is_returned_in_number_order(self):
        prs = [make_pr(9, citing(self.NAME)), make_pr(3, citing(self.NAME))]
        self.assertEqual(self.numbers(prs), [3, 9])

    def test_missing_body_is_tolerated(self):
        self.assertEqual(self.numbers([{"number": 2}, make_pr(3, None)]), [])


class FindBranchPr(unittest.TestCase):
    def test_same_repo_pr_on_the_branch_is_found(self):
        prs = [make_pr(4, head="feat/thing")]
        self.assertEqual(preflight.find_branch_pr(prs, "feat/thing")["number"], 4)

    def test_fork_pr_sharing_the_branch_name_is_ignored(self):
        """Fork heads routinely reuse names like `patch-1` or `main`; only a
        branch in this repository is the one the run would push to."""
        prs = [make_pr(4, head="feat/thing", fork=True)]
        self.assertIsNone(preflight.find_branch_pr(prs, "feat/thing"))

    def test_no_pr_on_the_branch(self):
        prs = [make_pr(4, head="feat/other")]
        self.assertIsNone(preflight.find_branch_pr(prs, "feat/thing"))


class RepoSlug(unittest.TestCase):
    def test_remote_forms_reduce_to_owner_and_name(self):
        for url in (
            "https://github.com/owner/name.git",
            "https://github.com/owner/name",
            "git@github.com:owner/name.git",
            "ssh://git@github.com/owner/name.git",
            "https://github.com/owner/name/",
        ):
            with self.subTest(url=url):
                self.assertEqual(preflight.repo_slug(url), "owner/name")

    def test_unparsable_url_is_none(self):
        for url in ("", "name", "/local/path-only"):
            with self.subTest(url=url):
                self.assertIsNone(preflight.repo_slug(url))


class RepoKey(unittest.TestCase):
    """The host belongs in the comparison: the same owner and name on another
    host is a different repository, and the pull request is outward-facing."""

    def key(self, url):
        with mock.patch.object(preflight, "_ssh_hostname",
                               side_effect=lambda host, cwd: host):
            return preflight.repo_key(url, ".")

    def test_forms_reduce_to_host_owner_and_name(self):
        for url in (
            "https://github.com/Owner/name.git",
            "git@github.com:owner/name.git",
            "ssh://git@github.com/owner/name",
        ):
            with self.subTest(url=url):
                self.assertEqual(self.key(url), "github.com/owner/name")

    def test_another_host_is_a_different_key(self):
        self.assertEqual(self.key("https://ghe.example.com/owner/name"),
                         "ghe.example.com/owner/name")

    def test_unparsable_url_is_none(self):
        for url in ("", "name", "/local/path-only"):
            with self.subTest(url=url):
                self.assertIsNone(self.key(url))


class BranchHistory(unittest.TestCase):
    """A feature branch whose pull request already merged or closed is not
    the live branch Phase 1 assumes: "keep it" would stack new work on commits
    that are already in the default branch, or on work someone abandoned."""

    def collect(self, history, **extra):
        repo = make_repo()
        git(repo, "checkout", "-q", "-b", "feat/thing")
        head = head_sha(repo)
        prs = extra.pop("prs", [])
        # Entries default to a PR whose head is this checkout, the case where
        # the branch has nothing newer than what merged.
        history = None if history is None else [
            dict({"headRefOid": head}, **entry) for entry in history
        ]
        with mock.patch.object(preflight, "gh_open_prs", return_value=prs), \
             mock.patch.object(preflight, "gh_auth_state", return_value="ok"), \
             mock.patch.object(preflight, "gh_viewer", return_value=VIEWER), \
             mock.patch.object(preflight, "gh_branch_prs", return_value=history):
            return preflight.collect(repo, make_handoff_doc())

    def codes(self, result):
        return [b["code"] for b in result["blockers"]]

    def test_merged_pr_is_reported_as_a_fact_not_a_blocker(self):
        result = self.collect([{"number": 6, "state": "MERGED",
                                "isCrossRepository": False}])
        self.assertEqual(result["branch_pr_merged"], 6)
        self.assertEqual(result["blockers"], [])

    def test_an_open_entry_in_the_history_is_not_the_latest_closed_one(self):
        """An open pull request on the branch is the open listing's business;
        reading it as the latest earlier one would report a closed-unmerged
        branch, or hide the merged one beneath it."""
        result = self.collect([
            {"number": 6, "state": "MERGED", "isCrossRepository": False},
            {"number": 9, "state": "OPEN", "isCrossRepository": False},
        ])
        self.assertEqual(result["branch_pr_merged"], 6)
        self.assertEqual(result["blockers"], [])

    def test_closed_unmerged_pr_blocks(self):
        result = self.collect([{"number": 6, "state": "CLOSED",
                                "isCrossRepository": False}])
        self.assertIn("branch-pr-closed", self.codes(result))
        self.assertIsNone(result["branch_pr_merged"])

    def test_the_most_recent_pr_decides(self):
        history = [
            {"number": 3, "state": "CLOSED", "isCrossRepository": False},
            {"number": 8, "state": "MERGED", "isCrossRepository": False},
        ]
        result = self.collect(history)
        self.assertEqual(result["branch_pr_merged"], 8)
        self.assertNotIn("branch-pr-closed", self.codes(result))

    def test_fork_prs_sharing_the_branch_name_are_ignored(self):
        result = self.collect([{"number": 6, "state": "MERGED",
                                "isCrossRepository": True}])
        self.assertIsNone(result["branch_pr_merged"])
        self.assertEqual(result["blockers"], [])

    def test_commits_made_after_the_merge_block(self):
        """The branch carries work the merged PR never saw, and Phase 1 would
        branch fresh from the default branch and leave it behind."""
        repo = make_repo()
        git(repo, "checkout", "-q", "-b", "feat/thing")
        merged_head = head_sha(repo)
        (repo / "later.txt").write_text("x\n")
        git(repo, "add", "later.txt")
        git(repo, "commit", "-q", "-m", "later")
        history = [{"number": 6, "state": "MERGED", "isCrossRepository": False,
                    "headRefOid": merged_head}]
        with mock.patch.object(preflight, "gh_open_prs", return_value=[]), \
             mock.patch.object(preflight, "gh_auth_state", return_value="ok"), \
             mock.patch.object(preflight, "gh_viewer", return_value=VIEWER), \
             mock.patch.object(preflight, "gh_branch_prs", return_value=history):
            result = preflight.collect(repo, make_handoff_doc())
        self.assertIn("branch-ahead-of-merged-pr", self.codes(result))
        self.assertIsNone(result["branch_pr_merged"])

    def test_a_checkout_behind_the_merged_head_counts_as_merged(self):
        repo = make_repo()
        git(repo, "checkout", "-q", "-b", "feat/thing")
        (repo / "later.txt").write_text("x\n")
        git(repo, "add", "later.txt")
        git(repo, "commit", "-q", "-m", "pushed from the web")
        merged_head = head_sha(repo)
        git(repo, "reset", "-q", "--hard", "HEAD~1")
        history = [{"number": 6, "state": "MERGED", "isCrossRepository": False,
                    "headRefOid": merged_head}]
        with mock.patch.object(preflight, "gh_open_prs", return_value=[]), \
             mock.patch.object(preflight, "gh_auth_state", return_value="ok"), \
             mock.patch.object(preflight, "gh_viewer", return_value=VIEWER), \
             mock.patch.object(preflight, "gh_branch_prs", return_value=history):
            result = preflight.collect(repo, make_handoff_doc())
        self.assertEqual(result["branch_pr_merged"], 6)
        self.assertEqual(result["blockers"], [])

    def test_a_resume_from_an_unrelated_branch_ignores_its_history(self):
        """Phase 1 checks the run's own branch out, so what the current branch
        carried is not what the run builds on."""
        repo = make_repo()
        git(repo, "checkout", "-q", "-b", "feat/unrelated")
        doc = make_handoff_doc()
        prs = [make_pr(7, citing(os.path.basename(doc)), head="feat/run"),
               make_pr(8, "other work", head="feat/unrelated")]
        history = [{"number": 6, "state": "CLOSED", "isCrossRepository": False}]
        with mock.patch.object(preflight, "gh_open_prs", return_value=prs), \
             mock.patch.object(preflight, "gh_auth_state", return_value="ok"), \
             mock.patch.object(preflight, "gh_viewer", return_value=VIEWER), \
             mock.patch.object(preflight, "gh_branch_prs", return_value=history):
            result = preflight.collect(repo, doc)
        self.assertEqual(result["existing_pr"]["number"], 7)
        self.assertEqual(result["blockers"], [])

    def test_a_live_pr_on_the_branch_outranks_the_history(self):
        """The branch is in use, so earlier PRs on it are not what the run
        should react to."""
        live = [make_pr(9, citing("handoff-thing.md"), head="feat/thing")]
        history = [{"number": 6, "state": "CLOSED", "isCrossRepository": False}]
        result = self.collect(history, prs=live)
        self.assertNotIn("branch-pr-closed", self.codes(result))

    def test_failed_history_lookup_blocks(self):
        result = self.collect(None)
        self.assertIn("pr-lookup-failed", self.codes(result))

    def test_default_branch_skips_the_lookup(self):
        repo = make_repo()
        with mock.patch.object(preflight, "gh_open_prs", return_value=[]), \
             mock.patch.object(preflight, "gh_auth_state", return_value="ok"), \
             mock.patch.object(preflight, "gh_viewer", return_value=VIEWER), \
             mock.patch.object(preflight, "gh_branch_prs") as lookup:
            result = preflight.collect(repo, make_handoff_doc())
        lookup.assert_not_called()
        self.assertIsNone(result["branch_pr_merged"])

    def test_lookup_asks_for_every_state_on_the_branch(self):
        captured = {}

        def fake_run(args, cwd, timeout=None):
            captured["args"] = args
            return 0, "[]"

        with mock.patch.object(preflight, "run", side_effect=fake_run):
            history = REAL_GH_BRANCH_PRS(".", "feat/thing")
        self.assertEqual(history, [])
        self.assertIn("--state", captured["args"])
        self.assertEqual(captured["args"][captured["args"].index("--state") + 1], "all")
        self.assertEqual(captured["args"][captured["args"].index("--head") + 1],
                         "feat/thing")


class BaseRepo(unittest.TestCase):
    """`gh` resolves its target repository itself, ahead of `origin` when an
    `upstream` or `github` remote exists, or `gh repo set-default` says
    otherwise. An unattended run in a fork would open its PR on the parent."""

    def collect(self, base, origin_url):
        repo = make_repo()
        git(repo, "remote", "add", "origin", origin_url)
        with mock.patch.object(preflight, "gh_open_prs", return_value=[]), \
             mock.patch.object(preflight, "gh_auth_state", return_value="ok"), \
             mock.patch.object(preflight, "gh_viewer", return_value=VIEWER), \
             mock.patch.object(preflight, "gh_base_repo", return_value=base), \
             mock.patch.object(preflight, "_origin_slug", REAL_ORIGIN_SLUG), \
             mock.patch.object(preflight, "_ssh_hostname",
                               side_effect=lambda host, cwd: host):
            return preflight.collect(repo, make_handoff_doc())

    def test_matching_repository_does_not_block(self):
        result = self.collect("github.com/me/fork", "git@github.com:me/fork.git")
        self.assertNotIn("gh-base-repo-mismatch",
                         [b["code"] for b in result["blockers"]])

    def test_comparison_ignores_case(self):
        result = self.collect("github.com/Me/Fork", "https://github.com/me/fork.git")
        self.assertNotIn("gh-base-repo-mismatch",
                         [b["code"] for b in result["blockers"]])

    def test_a_different_target_blocks(self):
        result = self.collect("github.com/parent/fork", "git@github.com:me/fork.git")
        self.assertIn("gh-base-repo-mismatch",
                      [b["code"] for b in result["blockers"]])

    def test_the_same_slug_on_another_host_blocks(self):
        result = self.collect("ghe.example.com/me/fork", "git@github.com:me/fork.git")
        self.assertIn("gh-base-repo-mismatch",
                      [b["code"] for b in result["blockers"]])

    def test_unresolved_gh_target_blocks(self):
        """"Could not verify where the pull request will open" is not the same
        as "no mismatch", and the run's pull request is outward-facing."""
        result = self.collect(None, "git@github.com:me/fork.git")
        codes = [b["code"] for b in result["blockers"]]
        self.assertIn("gh-base-repo-unknown", codes)
        self.assertNotIn("gh-base-repo-mismatch", codes)

    def test_unparsable_origin_blocks(self):
        """A local-path origin parses to nothing, and `gh` is by construction
        not targeting it, so the check would otherwise be skipped silently."""
        result = self.collect("github.com/me/fork", "../elsewhere")
        self.assertIn("gh-base-repo-unknown",
                      [b["code"] for b in result["blockers"]])

    def test_lookup_runs_gh_repo_view(self):
        captured = {}

        def fake_run(args, cwd, timeout=None):
            captured["args"] = args
            return 0, "https://github.com/me/fork\n"

        with mock.patch.object(preflight, "run", side_effect=fake_run):
            with mock.patch.object(preflight, "_ssh_hostname",
                                   side_effect=lambda host, cwd: host):
                key = REAL_GH_BASE_REPO(".")
        self.assertEqual(key, "github.com/me/fork")
        self.assertEqual(captured["args"][:3], ["gh", "repo", "view"])


class NoRemote(unittest.TestCase):
    """With no remote the run cannot push or open a pull request, and `gh`
    fails with a cause the generic lookup blocker would misreport."""

    def test_a_repo_without_a_remote_blocks_regardless_of_gh(self):
        repo = make_repo()
        with mock.patch.object(preflight, "has_remote", REAL_HAS_REMOTE), \
             mock.patch.object(preflight, "gh_open_prs", return_value=[]), \
             mock.patch.object(preflight, "gh_auth_state", return_value="ok"), \
             mock.patch.object(preflight, "gh_viewer", return_value=VIEWER):
            result = preflight.collect(repo, make_handoff_doc())
        self.assertIn("no-remote", [b["code"] for b in result["blockers"]])

    def test_a_failed_remote_lookup_blocks_instead_of_assuming_a_remote(self):
        repo = make_repo()
        real_run = preflight.run

        def fake_run(args, cwd, timeout=None):
            if args == ["git", "remote"]:
                return 128, ""
            return real_run(args, cwd, timeout)

        with mock.patch.object(preflight, "run", side_effect=fake_run):
            self.assertIsNone(REAL_HAS_REMOTE(repo))
            with mock.patch.object(preflight, "has_remote", REAL_HAS_REMOTE), \
                 mock.patch.object(preflight, "gh_open_prs") as lookup, \
                 mock.patch.object(preflight, "gh_auth_state", return_value="ok"), \
                 mock.patch.object(preflight, "gh_viewer", return_value=VIEWER):
                result = preflight.collect(repo, make_handoff_doc())
        codes = [b["code"] for b in result["blockers"]]
        self.assertIn("remote-lookup-failed", codes)
        self.assertNotIn("no-remote", codes)
        lookup.assert_not_called()

    def test_a_repo_with_a_remote_does_not_block(self):
        upstream = make_repo()
        repo = make_repo()
        add_remote(repo, upstream, origin_head="main")
        with mock.patch.object(preflight, "has_remote", REAL_HAS_REMOTE), \
             mock.patch.object(preflight, "gh_open_prs", return_value=[]), \
             mock.patch.object(preflight, "gh_auth_state", return_value="ok"), \
             mock.patch.object(preflight, "gh_viewer", return_value=VIEWER):
            result = preflight.collect(repo, make_handoff_doc())
        self.assertNotIn("no-remote", [b["code"] for b in result["blockers"]])


class AheadOfDefault(unittest.TestCase):
    """Phase 1 keeps a feature branch, so it needs to know whether the branch
    carries work of its own: an unrelated branch would take this run's commits
    on top of someone's in-flight work."""

    def facts(self, repo):
        return preflight.git_facts(repo)

    def test_branch_with_its_own_commits_is_counted(self):
        repo = make_clone()
        git(repo, "checkout", "-q", "-b", "feat/thing")
        (repo / "mine.txt").write_text("x\n")
        git(repo, "add", "mine.txt")
        git(repo, "commit", "-q", "-m", "mine")
        self.assertEqual(self.facts(repo)["commits_ahead_of_default"], 1)

    def test_fresh_branch_is_zero_ahead(self):
        repo = make_clone()
        git(repo, "checkout", "-q", "-b", "feat/thing")
        self.assertEqual(self.facts(repo)["commits_ahead_of_default"], 0)

    def test_unknown_when_the_default_ref_is_absent(self):
        repo = make_repo()
        self.assertIsNone(self.facts(repo)["commits_ahead_of_default"])


class DefaultBranchAhead(unittest.TestCase):
    """Phase 1 branches from `origin/<default>`, so commits sitting unpublished
    on the default branch would be left out of the run's pull request."""

    def collect(self, repo):
        with mock.patch.object(preflight, "gh_open_prs", return_value=[]), \
             mock.patch.object(preflight, "gh_auth_state", return_value="ok"), \
             mock.patch.object(preflight, "gh_viewer", return_value=VIEWER):
            return preflight.collect(repo, make_handoff_doc())

    def clone(self):
        return make_clone()

    def test_unpublished_commits_on_the_default_branch_block(self):
        repo = self.clone()
        (repo / "mine.txt").write_text("x\n")
        git(repo, "add", "mine.txt")
        git(repo, "commit", "-q", "-m", "mine")
        result = self.collect(repo)
        self.assertIn("default-branch-ahead", [b["code"] for b in result["blockers"]])

    def test_a_default_branch_level_with_origin_does_not_block(self):
        result = self.collect(self.clone())
        self.assertNotIn("default-branch-ahead",
                         [b["code"] for b in result["blockers"]])

    def test_a_feature_branch_ahead_of_the_default_is_not_this_blocker(self):
        repo = self.clone()
        git(repo, "checkout", "-q", "-b", "feat/thing")
        (repo / "mine.txt").write_text("x\n")
        git(repo, "add", "mine.txt")
        git(repo, "commit", "-q", "-m", "mine")
        result = self.collect(repo)
        self.assertNotIn("default-branch-ahead",
                         [b["code"] for b in result["blockers"]])


class AheadCountFailure(unittest.TestCase):
    """An unreadable commit count is not zero: reading it as clean would let the
    run branch from `origin/<default>` and leave unpublished commits behind."""

    def failing_rev_list(self, args, cwd, timeout=None):
        if args[:2] == ["git", "rev-list"]:
            return 128, ""
        return REAL_RUN(args, cwd, timeout)

    def test_a_failed_count_is_flagged_not_zeroed(self):
        repo = make_clone()
        with mock.patch.object(preflight, "run", side_effect=self.failing_rev_list):
            facts = preflight.git_facts(repo)
        self.assertIsNone(facts["commits_ahead_of_default"])
        self.assertTrue(facts["ahead_count_failed"])

    def test_an_absent_origin_ref_is_not_a_failure(self):
        facts = preflight.git_facts(make_repo())
        self.assertIsNone(facts["commits_ahead_of_default"])
        self.assertFalse(facts["ahead_count_failed"])

    def test_a_failed_ref_probe_is_flagged_not_read_as_absent(self):
        """`show-ref --quiet` exits 1 for a ref that is not there; any other
        failure means the probe itself broke, which says nothing about the ref."""
        repo = make_clone()

        def failing_show_ref(args, cwd, timeout=None):
            if args[:2] == ["git", "show-ref"]:
                return 128, ""
            return REAL_RUN(args, cwd, timeout)

        with mock.patch.object(preflight, "run", side_effect=failing_show_ref):
            facts = preflight.git_facts(repo)
        self.assertIsNone(facts["commits_ahead_of_default"])
        self.assertTrue(facts["ahead_count_failed"])

    def test_a_failed_count_on_the_default_branch_blocks(self):
        repo = make_clone()
        with mock.patch.object(preflight, "run", side_effect=self.failing_rev_list), \
             mock.patch.object(preflight, "gh_open_prs", return_value=[]), \
             mock.patch.object(preflight, "gh_auth_state", return_value="ok"), \
             mock.patch.object(preflight, "gh_viewer", return_value=VIEWER):
            result = preflight.collect(repo, make_handoff_doc())
        self.assertIn("default-branch-ahead-unknown",
                      [b["code"] for b in result["blockers"]])


class DefaultBranchProbeFailure(unittest.TestCase):
    """`symbolic-ref --quiet` exits 1 for a ref that is not symbolic or absent;
    any other status means the probe broke. Falling through to the `main` and
    `master` guesses on a broken probe makes an unknown default look resolved."""

    def test_a_broken_origin_head_probe_leaves_the_default_unknown(self):
        repo = make_clone()

        def failing(args, cwd, timeout=None):
            if args[:2] == ["git", "symbolic-ref"] and \
                    preflight.ORIGIN_PREFIX + "HEAD" in args:
                return 128, ""
            return REAL_RUN(args, cwd, timeout)

        with mock.patch.object(preflight, "run", side_effect=failing):
            facts = preflight.git_facts(repo)
        self.assertIsNone(facts["default_branch"])

    def test_an_absent_origin_head_still_falls_back_to_origin_main(self):
        repo = make_clone()
        git(repo, "remote", "set-head", "origin", "-d")
        self.assertEqual(preflight.git_facts(repo)["default_branch"], "main")


class ExecutionFailureIsNotAnExitStatus(unittest.TestCase):
    """`run()` failing to start a command used to return 1, which is also what
    `show-ref` and `rev-parse --quiet` exit with for a plain "absent". Callers
    that read 1 as "absent" then took a broken probe for an answer."""

    def broken(self, subcommand):
        def fake(args, cwd, timeout=None):
            if args[:2] == ["git", subcommand]:
                return preflight.EXEC_FAILED_EXIT, ""
            return REAL_RUN(args, cwd, timeout)
        return fake

    def test_the_failure_code_is_not_a_meaningful_git_status(self):
        self.assertNotIn(preflight.EXEC_FAILED_EXIT, (0, 1, 128))
        self.assertNotEqual(preflight.EXEC_FAILED_EXIT, preflight.TIMEOUT_EXIT)

    def test_a_ref_probe_that_could_not_run_is_unknown_not_absent(self):
        repo = make_clone()
        with mock.patch.object(preflight, "run", side_effect=self.broken("show-ref")):
            self.assertIsNone(preflight._ref_state(preflight.ORIGIN_PREFIX + "main", repo))

    def test_a_failed_origin_main_probe_does_not_select_master(self):
        repo = make_clone()
        git(repo, "remote", "set-head", "origin", "-d")
        git(repo, "update-ref", preflight.ORIGIN_PREFIX + "master", "HEAD")

        def fake(args, cwd, timeout=None):
            if args[:2] == ["git", "show-ref"] and \
                    preflight.ORIGIN_PREFIX + "main" in args:
                return preflight.EXEC_FAILED_EXIT, ""
            return REAL_RUN(args, cwd, timeout)

        with mock.patch.object(preflight, "run", side_effect=fake):
            self.assertIsNone(preflight.git_facts(repo)["default_branch"])

    def test_an_origin_head_answer_outside_origin_is_unknown_not_a_guess(self):
        """`origin/HEAD` is the authoritative answer. One that resolves outside
        `refs/remotes/origin/` is not a branch of this remote, and falling
        through to a `main` that happens to exist would branch from a base the
        remote never named."""
        repo = make_clone()
        for answer in ("refs/remotes/upstream/main\n", "\n"):
            def fake(args, cwd, timeout=None, answer=answer):
                if args[:2] == ["git", "symbolic-ref"] and \
                        args[-1] == preflight.ORIGIN_PREFIX + "HEAD":
                    return 0, answer
                return REAL_RUN(args, cwd, timeout)

            with self.subTest(answer=answer), \
                 mock.patch.object(preflight, "run", side_effect=fake):
                self.assertIsNone(preflight.git_facts(repo)["default_branch"])

    def test_an_absent_origin_main_still_selects_master(self):
        repo = make_clone()
        git(repo, "remote", "set-head", "origin", "-d")
        git(repo, "update-ref", "-d", preflight.ORIGIN_PREFIX + "main")
        git(repo, "update-ref", preflight.ORIGIN_PREFIX + "master", "HEAD")
        self.assertEqual(preflight.git_facts(repo)["default_branch"], "master")

    def test_a_head_probe_that_could_not_run_is_not_an_unborn_branch(self):
        """Only the `HEAD` probe is broken. Failing every `rev-parse` also fails
        `--show-toplevel`, which returns the early facts and never reaches it."""
        repo = make_clone()

        def fake(args, cwd, timeout=None):
            if args[:2] == ["git", "rev-parse"] and "--verify" in args \
                    and "HEAD" in args:
                return preflight.EXEC_FAILED_EXIT, ""
            return REAL_RUN(args, cwd, timeout)

        with mock.patch.object(preflight, "run", side_effect=fake):
            facts = preflight.git_facts(repo)
        self.assertEqual(facts["repo_root"], str(repo.resolve()))
        self.assertFalse(facts["unborn_branch"])
        self.assertTrue(facts["head_probe_failed"])
        self.assertFalse(facts["detached_head"])

    def test_a_failed_head_probe_blocks_by_name(self):
        repo = make_clone()

        def fake(args, cwd, timeout=None):
            if args[:2] == ["git", "rev-parse"] and "HEAD" in args \
                    and "--verify" in args:
                return 128, ""
            return REAL_RUN(args, cwd, timeout)

        with mock.patch.object(preflight, "run", side_effect=fake):
            result = preflight.collect(repo, make_handoff_doc())
        codes = [b["code"] for b in result["blockers"]]
        self.assertIn("head-probe-failed", codes)
        self.assertNotIn("unborn-branch", codes)

    def test_a_genuinely_unborn_repo_is_still_unborn(self):
        facts = preflight.git_facts(make_unborn_repo())
        self.assertTrue(facts["unborn_branch"])
        self.assertFalse(facts["head_probe_failed"])


class TemporaryDirectoriesAreRegistered(unittest.TestCase):
    def test_only_the_helper_creates_them(self):
        """A directory made straight with `mkdtemp` is never removed, so the
        suite would litter the temp directory again."""
        source = Path(__file__).read_text(encoding="utf-8")
        calls = [line for line in source.splitlines()
                 if re.search(r"tempfile\.mkdtemp\(\)", line)
                 and not line.lstrip().startswith(("path = ", "`", "#"))]
        self.assertEqual(calls, [])


class SentinelsCannotBeProducedByAChild(unittest.TestCase):
    """The statuses `run` invents for a timeout, a command that could not start
    and undecodable output share one integer space with the child's own exit
    status. A child that really exits 124, 125 or 126 must not read as one."""

    def test_a_childs_own_status_is_never_a_sentinel(self):
        for status in (124, 125, 126):
            with self.subTest(status=status):
                code, _ = preflight.run(
                    [sys.executable, "-c", "import sys; sys.exit(%d)" % status],
                    ".",
                )
                self.assertEqual(code, status)
                self.assertNotIn(code, (preflight.TIMEOUT_EXIT,
                                        preflight.EXEC_FAILED_EXIT,
                                        preflight.OUTPUT_UNDECODABLE_EXIT))

    def test_a_real_exit_124_from_gh_is_neither_a_timeout_nor_a_bad_login(self):
        """Only gh's own exit 1 says it is not logged in; any other status says
        nothing about credentials."""
        with mock.patch.object(preflight, "_github_host",
                               return_value="github.com"), \
             mock.patch.object(preflight, "run", return_value=(124, "")):
            self.assertEqual(preflight.gh_auth_state("."), "unavailable")

    def test_the_sentinels_are_outside_what_a_process_can_return(self):
        for sentinel in (preflight.TIMEOUT_EXIT, preflight.EXEC_FAILED_EXIT,
                         preflight.OUTPUT_UNDECODABLE_EXIT):
            with self.subTest(sentinel=sentinel):
                self.assertLess(sentinel, -64)


class Utf8IsPinned(unittest.TestCase):
    """Decoding with the locale's encoding turns UTF-8 into mojibake without an
    error on a latin-1 host, so a non-ASCII path stops matching its CODEOWNERS
    rule and the answer is an empty, readable owner list."""

    def test_run_asks_subprocess_for_utf8(self):
        completed = subprocess.CompletedProcess([], 0, stdout="", stderr="")
        with mock.patch.object(preflight.subprocess, "run",
                               return_value=completed) as fake:
            preflight.run(["git", "status"], ".")
        self.assertEqual(fake.call_args.kwargs.get("encoding"), "utf-8")

    def test_paths_from_stdin_are_decoded_as_utf8_bytes(self):
        class FakeStdin:
            buffer = io.BytesIO("caf\u00e9.md\0".encode("utf-8"))

        with mock.patch("sys.stdin", FakeStdin()):
            paths = preflight._read_paths_from_stdin()
        self.assertEqual(paths, ["caf\u00e9.md"])

    def test_a_non_ascii_path_finds_its_owner_under_a_latin1_locale(self):
        env = dict(os.environ, LC_ALL="en_US.ISO8859-1", PYTHONUTF8="0",
                   PYTHONIOENCODING="")
        probe = subprocess.run(
            [sys.executable, "-c",
             "import locale; print(locale.getpreferredencoding(False))"],
            env=env, capture_output=True, text=True,
        )
        if "utf" in probe.stdout.lower() or probe.returncode != 0:
            self.skipTest("no latin-1 locale on this host: " + probe.stdout.strip())
        repo = make_repo()
        (repo / "CODEOWNERS").write_text("caf\u00e9.md @alice\n", encoding="utf-8")
        git(repo, "add", "CODEOWNERS")
        git(repo, "commit", "-q", "-m", "owners")
        doc = make_handoff_doc()
        out = subprocess.run(
            [sys.executable, str(SCRIPT), "--handoff-doc", doc,
             "--cwd", str(repo), "--paths-from", "-"],
            input="caf\u00e9.md\0".encode("utf-8"), env=env,
            capture_output=True,
        )
        # Blocked or clear, the JSON is printed; only the owners matter here.
        owners = json.loads(out.stdout.decode("utf-8"))["codeowners"]["owners"]
        self.assertEqual(owners, ["@alice"], out.stderr.decode("utf-8", "replace"))


class UnusableWorkingDirectory(unittest.TestCase):
    """A directory can exist and still be unusable as a process's working
    directory. The commands then fail to start, and blaming git or gh for that
    sends the reader after the wrong cause."""

    @SKIP_AS_ROOT
    def test_a_directory_that_cannot_be_entered_reports_only_that(self):
        directory = Path(make_temp_dir())
        directory.chmod(0o600)
        self.addCleanup(directory.chmod, 0o700)
        with mock.patch.object(preflight, "gh_auth_state",
                               return_value="unauthenticated") as auth:
            result = preflight.collect(directory, make_handoff_doc())
        codes = [b["code"] for b in result["blockers"]]
        self.assertIn("cwd-unreadable", codes)
        self.assertNotIn("git-unavailable", codes)
        self.assertNotIn("gh-unauthenticated", codes)
        auth.assert_not_called()

    def test_an_ordinary_directory_is_usable(self):
        repo = make_repo()
        result = preflight.collect(repo, make_handoff_doc())
        self.assertNotIn("cwd-unreadable",
                         [b["code"] for b in result["blockers"]])


class UndecodableOutput(unittest.TestCase):
    """Output that is not valid UTF-8 is not a command that could not start.
    Reporting it as one sends the reader to check that git is installed."""

    def test_run_gives_undecodable_output_its_own_code(self):
        code, out = preflight.run(
            [sys.executable, "-c",
             "import sys; sys.stdout.buffer.write(b'\\xff\\xfe')"],
            ".",
        )
        self.assertEqual(code, preflight.OUTPUT_UNDECODABLE_EXIT)
        self.assertNotIn(code, (preflight.EXEC_FAILED_EXIT, 0, 1))
        self.assertEqual(out, "")

    def test_an_undecodable_toplevel_blocks_by_name(self):
        repo = make_repo()

        def fake(args, cwd, timeout=None):
            if args[:2] == ["git", "rev-parse"] and "--show-toplevel" in args:
                return preflight.OUTPUT_UNDECODABLE_EXIT, ""
            return REAL_RUN(args, cwd, timeout)

        with mock.patch.object(preflight, "run", side_effect=fake):
            result = preflight.collect(repo, make_handoff_doc())
        codes = [b["code"] for b in result["blockers"]]
        self.assertIn("git-output-undecodable", codes)
        self.assertNotIn("git-unavailable", codes)
        self.assertNotIn("not-a-git-repo", codes)


class ViewerIsReported(unittest.TestCase):
    """The procedure compares a closed run's author with the viewer, so the
    viewer is part of what preflight reports rather than a second lookup that
    could resolve against another host."""

    def collect(self, viewer):
        with mock.patch.object(preflight, "gh_open_prs", return_value=[]), \
             mock.patch.object(preflight, "gh_auth_state", return_value="ok"), \
             mock.patch.object(preflight, "gh_viewer", return_value=viewer):
            return preflight.collect(make_repo(), make_handoff_doc())

    def test_the_viewer_is_in_the_result(self):
        self.assertEqual(self.collect(VIEWER)["viewer"], VIEWER)

    def test_an_unknown_viewer_is_null_and_blocks(self):
        result = self.collect(None)
        self.assertIsNone(result["viewer"])
        self.assertIn("gh-viewer-unknown",
                      [b["code"] for b in result["blockers"]])


class GitUnavailable(unittest.TestCase):
    """A `git` that could not start, or timed out, is not a directory outside a
    repository. Blaming the directory sends the reader after the wrong cause."""

    def collect_with_toplevel(self, code):
        repo = make_repo()

        def fake(args, cwd, timeout=None):
            if args[:2] == ["git", "rev-parse"] and "--show-toplevel" in args:
                return code, ""
            return REAL_RUN(args, cwd, timeout)

        with mock.patch.object(preflight, "run", side_effect=fake):
            return preflight.collect(repo, make_handoff_doc())

    def codes(self, result):
        return [b["code"] for b in result["blockers"]]

    def test_a_git_that_could_not_start_blocks_as_unavailable(self):
        codes = self.codes(self.collect_with_toplevel(preflight.EXEC_FAILED_EXIT))
        self.assertIn("git-unavailable", codes)
        self.assertNotIn("not-a-git-repo", codes)

    def test_a_git_that_timed_out_blocks_as_a_timeout(self):
        codes = self.codes(self.collect_with_toplevel(preflight.TIMEOUT_EXIT))
        self.assertIn("git-timeout", codes)
        self.assertNotIn("not-a-git-repo", codes)

    def test_any_other_failure_is_git_failed_not_a_missing_repository(self):
        """Only git's own 128 says the directory is not a repository. A wrapper
        exiting 124, a signal-killed git, or an exit of 1 says nothing about it."""
        for code in (124, -9, 1, 2):
            with self.subTest(code=code):
                codes = self.codes(self.collect_with_toplevel(code))
                self.assertIn("git-failed", codes)
                self.assertNotIn("not-a-git-repo", codes)

    def test_silence_from_a_successful_probe_is_a_failure_not_a_missing_repo(self):
        """Exit 0 with no root says nothing about the directory either."""
        codes = self.codes(self.collect_with_toplevel(0))
        self.assertIn("git-failed", codes)
        self.assertNotIn("not-a-git-repo", codes)

    def test_gits_own_failure_is_still_not_a_repository(self):
        codes = self.codes(self.collect_with_toplevel(128))
        self.assertIn("not-a-git-repo", codes)
        self.assertNotIn("git-unavailable", codes)


class BranchProbeFailure(unittest.TestCase):
    """`symbolic-ref --quiet` exits 1 only for a detached HEAD. Any other
    non-zero status means the probe broke, and reading that as "detached" tells
    the human about a state the repository may not be in."""

    def facts_with_symbolic_ref(self, code):
        repo = make_clone()

        def fake(args, cwd, timeout=None):
            if args[:2] == ["git", "symbolic-ref"]:
                return code, ""
            return REAL_RUN(args, cwd, timeout)

        with mock.patch.object(preflight, "run", side_effect=fake):
            return preflight.git_facts(repo), repo

    def test_a_probe_that_broke_is_not_a_detached_head(self):
        for code in (128, preflight.EXEC_FAILED_EXIT, preflight.TIMEOUT_EXIT):
            with self.subTest(code=code):
                facts, _ = self.facts_with_symbolic_ref(code)
                self.assertTrue(facts["branch_probe_failed"])
                self.assertFalse(facts["detached_head"])
                self.assertIsNone(facts["current_branch"])

    def test_a_symbolic_head_outside_the_branches_is_a_failed_probe(self):
        """A HEAD that resolves to a tag answers successfully but names no
        branch. It must not read as detached, which a resume would excuse."""
        repo = make_clone()
        git(repo, "tag", "pinned")
        git(repo, "symbolic-ref", "HEAD", "refs/tags/pinned")
        facts = preflight.git_facts(repo)
        self.assertTrue(facts["branch_probe_failed"])
        self.assertFalse(facts["detached_head"])
        self.assertIsNone(facts["current_branch"])

    def test_a_real_detached_head_is_still_detached(self):
        repo = make_clone()
        git(repo, "checkout", "-q", "--detach")
        facts = preflight.git_facts(repo)
        self.assertTrue(facts["detached_head"])
        self.assertFalse(facts["branch_probe_failed"])

    def test_a_normal_branch_is_not_a_probe_failure(self):
        facts = preflight.git_facts(make_clone())
        self.assertFalse(facts["branch_probe_failed"])
        self.assertIsNotNone(facts["current_branch"])

    def test_a_failed_branch_probe_blocks_by_name_and_not_as_detached(self):
        repo = make_clone()

        def fake(args, cwd, timeout=None):
            if args[:2] == ["git", "symbolic-ref"]:
                return 128, ""
            return REAL_RUN(args, cwd, timeout)

        with mock.patch.object(preflight, "run", side_effect=fake):
            result = preflight.collect(repo, make_handoff_doc())
        codes = [b["code"] for b in result["blockers"]]
        self.assertIn("branch-probe-failed", codes)
        self.assertNotIn("detached-head", codes)


class OperationStateUnknown(unittest.TestCase):
    """A stopped merge or rebase can leave nothing to commit, so a lookup that
    failed must not read as a quiet repository."""

    def test_a_failed_marker_lookup_is_unknown(self):
        repo = make_repo()

        def fake(args, cwd, timeout=None):
            if args[:2] == ["git", "rev-parse"] and "--git-path" in args:
                return 128, ""
            return REAL_RUN(args, cwd, timeout)

        with mock.patch.object(preflight, "run", side_effect=fake):
            self.assertEqual(preflight._operation_in_progress(repo), "unknown")

    def test_a_marker_path_that_cannot_be_examined_is_unknown(self):
        repo = make_repo()
        with mock.patch.object(preflight, "_exists", return_value=None):
            self.assertEqual(preflight._operation_in_progress(repo), "unknown")

    def test_exists_tells_absent_from_unexaminable(self):
        """`Path.exists` has changed what it swallows between Python versions,
        so the probe stats the path itself: only "not there" is False."""
        present = Path(make_temp_dir())
        self.assertIs(preflight._exists(present), True)
        self.assertIs(preflight._exists(present / "absent"), False)

    @SKIP_AS_ROOT
    def test_exists_is_unknown_behind_a_locked_directory(self):
        locked = locked_directory(self)
        self.assertIsNone(preflight._exists(locked / "marker"))

    @SKIP_AS_ROOT
    def test_a_marker_behind_a_locked_directory_is_unknown_not_absent(self):
        repo = make_repo()
        locked = locked_directory(self)
        markers = preflight.OPERATION_MARKERS

        def fake(args, cwd, timeout=None):
            if args[:2] == ["git", "rev-parse"] and "--git-path" in args:
                return 0, "".join(
                    str(locked / "marker{}".format(i)) + "\n"
                    for i in range(len(markers))
                )
            return REAL_RUN(args, cwd, timeout)

        with mock.patch.object(preflight, "run", side_effect=fake):
            self.assertEqual(preflight._operation_in_progress(repo), "unknown")

    def test_unknown_blocks_and_does_not_name_an_operation(self):
        repo = make_repo()
        with mock.patch.object(preflight, "_operation_in_progress",
                               return_value="unknown"):
            result = preflight.collect(repo, make_handoff_doc())
        blockers = {b["code"]: b for b in result["blockers"]}
        self.assertIn("operation-in-progress", blockers)
        self.assertIn("could not be checked", blockers["operation-in-progress"]["detail"])
        self.assertNotIn("unknown is", blockers["operation-in-progress"]["detail"])


class BranchHistorySaturation(unittest.TestCase):
    """A full page of earlier pull requests may have cut the answer short, and
    the one that decides the branch's fate can be past the window."""

    def history_codes(self, count):
        repo = make_repo()
        git(repo, "checkout", "-q", "-b", "feat/thing")
        history = [
            {"number": n, "state": "CLOSED", "isCrossRepository": True}
            for n in range(1, count + 1)
        ]
        with mock.patch.object(preflight, "gh_branch_prs", return_value=history), \
             mock.patch.object(preflight, "gh_auth_state", return_value="ok"), \
             mock.patch.object(preflight, "gh_open_prs", return_value=[]), \
             mock.patch.object(preflight, "gh_viewer", return_value=VIEWER):
            result = preflight.collect(repo, make_handoff_doc())
        return [b["code"] for b in result["blockers"]]

    def test_a_full_window_blocks(self):
        self.assertIn(
            "branch-history-truncated",
            self.history_codes(preflight.BRANCH_PR_LIST_LIMIT),
        )

    def test_a_window_with_room_to_spare_does_not(self):
        self.assertNotIn(
            "branch-history-truncated",
            self.history_codes(preflight.BRANCH_PR_LIST_LIMIT - 1),
        )

    def test_the_listing_asks_for_the_documented_window(self):
        seen = []

        def fake(args, cwd, timeout=None):
            seen.append(args)
            return 0, "[]"

        with mock.patch.object(preflight, "run", side_effect=fake):
            REAL_GH_BRANCH_PRS(".", "feat/x")
        self.assertEqual(len(seen), 1)
        self.assertIn(str(preflight.BRANCH_PR_LIST_LIMIT), seen[0])


class AncestryProbeFailure(unittest.TestCase):
    """A broken `merge-base` or `rev-parse` is not an answer. Reading it as "not
    an ancestor" tells the human the branch carries unmerged work it may not."""

    def head_within(self, run_override):
        repo = make_repo()
        git(repo, "checkout", "-q", "-b", "feat/thing")
        merged_head = head_sha(repo)
        with mock.patch.object(preflight, "run", side_effect=run_override(repo)):
            return preflight._head_is_within(repo, merged_head), repo

    def test_a_broken_merge_base_is_unknown(self):
        def override(repo):
            def fake(args, cwd, timeout=None):
                if args[:2] == ["git", "merge-base"]:
                    return 128, ""
                return REAL_RUN(args, cwd, timeout)
            return fake
        repo = make_repo()
        git(repo, "checkout", "-q", "-b", "feat/thing")
        (repo / "later.txt").write_text("x\n")
        git(repo, "add", "later.txt")
        git(repo, "commit", "-q", "-m", "later")
        other = "0" * 40
        with mock.patch.object(preflight, "run", side_effect=override(repo)):
            self.assertIsNone(preflight._head_is_within(repo, other))

    def test_a_broken_rev_parse_is_unknown(self):
        repo = make_repo()

        def fake(args, cwd, timeout=None):
            if args[:2] == ["git", "rev-parse"]:
                return 128, ""
            return REAL_RUN(args, cwd, timeout)

        with mock.patch.object(preflight, "run", side_effect=fake):
            self.assertIsNone(preflight._head_is_within(repo, "1" * 40))

    def test_a_real_non_ancestor_is_false(self):
        repo = make_repo()
        git(repo, "checkout", "-q", "-b", "feat/thing")
        merged_head = head_sha(repo)
        (repo / "later.txt").write_text("x\n")
        git(repo, "add", "later.txt")
        git(repo, "commit", "-q", "-m", "later")
        self.assertFalse(preflight._head_is_within(repo, merged_head))

    def test_an_unknown_answer_blocks_with_its_own_code(self):
        repo = make_repo()
        git(repo, "checkout", "-q", "-b", "feat/thing")
        history = [{"number": 6, "state": "MERGED", "isCrossRepository": False,
                    "headRefOid": head_sha(repo)}]
        with mock.patch.object(preflight, "_head_is_within", return_value=None), \
             mock.patch.object(preflight, "gh_open_prs", return_value=[]), \
             mock.patch.object(preflight, "gh_auth_state", return_value="ok"), \
             mock.patch.object(preflight, "gh_viewer", return_value=VIEWER), \
             mock.patch.object(preflight, "gh_branch_prs", return_value=history):
            result = preflight.collect(repo, make_handoff_doc())
        codes = [b["code"] for b in result["blockers"]]
        self.assertIn("branch-ancestry-unknown", codes)
        self.assertNotIn("branch-ahead-of-merged-pr", codes)


class IndependentBlockers(unittest.TestCase):
    """A reader fixing the first reported blocker should not then meet a
    second one that was knowable from the start."""

    def test_detached_head_and_dirty_tree_are_both_reported(self):
        repo = make_repo()
        git(repo, "checkout", "-q", "--detach")
        (repo / "stray.txt").write_text("x\n")
        with mock.patch.object(preflight, "gh_open_prs", return_value=[]), \
             mock.patch.object(preflight, "gh_auth_state", return_value="ok"), \
             mock.patch.object(preflight, "gh_viewer", return_value=VIEWER):
            result = preflight.collect(repo, make_handoff_doc())
        codes = [b["code"] for b in result["blockers"]]
        self.assertIn("detached-head", codes)
        self.assertIn("dirty-tree", codes)

    def test_a_stopped_operation_and_a_dirty_tree_are_both_reported(self):
        repo = make_repo()
        start_empty_cherry_pick(repo)
        (repo / "stray.txt").write_text("x\n")
        with mock.patch.object(preflight, "gh_open_prs", return_value=[]), \
             mock.patch.object(preflight, "gh_auth_state", return_value="ok"), \
             mock.patch.object(preflight, "gh_viewer", return_value=VIEWER):
            result = preflight.collect(repo, make_handoff_doc())
        codes = [b["code"] for b in result["blockers"]]
        self.assertIn("operation-in-progress", codes)
        self.assertIn("dirty-tree", codes)


class Blockers(unittest.TestCase):
    """Only mechanically determinable blockers belong here. Semantic ones (a doc
    contradicting its issue, an irreversible change) stay model judgment in
    TRIAGE.md; this script must never appear to have ruled on them."""

    def collect(self, repo, handoff, prs=None, authed="ok"):
        with mock.patch.object(preflight, "gh_open_prs", return_value=prs or []), \
             mock.patch.object(preflight, "gh_auth_state", return_value=authed), \
             mock.patch.object(preflight, "gh_viewer", return_value=VIEWER):
            return preflight.collect(repo, handoff)

    def test_clean_run_has_no_blockers(self):
        repo = make_repo()
        git(repo, "checkout", "-q", "-b", "feat/thing")
        result = self.collect(repo, make_handoff_doc())
        self.assertEqual(result["blockers"], [])

    def test_dirty_tree_blocks(self):
        repo = make_repo()
        (repo / "stray.txt").write_text("x\n")
        result = self.collect(repo, make_handoff_doc())
        self.assertIn("dirty-tree", [b["code"] for b in result["blockers"]])

    def test_missing_handoff_doc_blocks(self):
        repo = make_repo()
        result = self.collect(repo, str(repo / "nope.md"))
        self.assertIn(
            "handoff-doc-unreadable", [b["code"] for b in result["blockers"]]
        )

    def test_non_repo_blocks(self):
        outside = Path(make_temp_dir())
        result = self.collect(outside, make_handoff_doc())
        self.assertIn("not-a-git-repo", [b["code"] for b in result["blockers"]])

    def test_missing_cwd_reports_its_own_cause(self):
        """An unreachable directory and a real directory outside any repo fail
        the same git call. Reporting both as "not a git repository" sends the
        reader looking for the wrong problem."""
        missing = Path(make_temp_dir()) / "gone"
        result = self.collect(missing, make_handoff_doc())
        codes = [b["code"] for b in result["blockers"]]
        self.assertIn("cwd-unreadable", codes)
        self.assertNotIn("not-a-git-repo", codes)

    def test_missing_cwd_does_not_also_blame_gh(self):
        """With no directory to run in, every `gh` call fails the same way, so a
        working login would read as unauthenticated. The cause is reported
        once and the check is skipped."""
        missing = Path(make_temp_dir()) / "gone"
        with mock.patch.object(preflight, "gh_auth_state") as auth, \
             mock.patch.object(preflight, "gh_open_prs") as lookup:
            result = preflight.collect(missing, make_handoff_doc())
        auth.assert_not_called()
        lookup.assert_not_called()
        self.assertEqual(result["gh_auth_state"], "skipped")
        self.assertEqual([b["code"] for b in result["blockers"]], ["cwd-unreadable"])

    def test_non_repo_does_not_also_fail_the_pr_lookup(self):
        outside = Path(make_temp_dir())
        with mock.patch.object(preflight, "gh_auth_state", return_value="ok"), \
             mock.patch.object(preflight, "gh_open_prs") as lookup:
            result = preflight.collect(outside, make_handoff_doc())
        lookup.assert_not_called()
        self.assertEqual([b["code"] for b in result["blockers"]], ["not-a-git-repo"])

    @SKIP_AS_ROOT
    def test_handoff_doc_behind_a_locked_directory_is_unreadable(self):
        repo = make_repo()
        doc = str(locked_directory(self) / "handoff.md")
        result = self.collect(repo, doc)
        self.assertIn(
            "handoff-doc-unreadable", [b["code"] for b in result["blockers"]]
        )

    @SKIP_AS_ROOT
    def test_cwd_behind_a_locked_directory_is_unreadable(self):
        cwd = locked_directory(self) / "repo"
        result = self.collect(cwd, make_handoff_doc())
        self.assertIn("cwd-unreadable", [b["code"] for b in result["blockers"]])

    def test_feature_branch_with_an_unrelated_pr_blocks(self):
        """"On a feature branch already, keep it" would push this run's commits
        onto whatever PR that branch already carries."""
        repo = make_repo()
        git(repo, "checkout", "-q", "-b", "feat/thing")
        prs = [make_pr(4, "someone else's work", head="feat/thing")]
        result = self.collect(repo, make_handoff_doc(), prs=prs)
        self.assertIn("branch-has-other-pr", [b["code"] for b in result["blockers"]])
        self.assertEqual(result["current_branch_pr"]["number"], 4)

    def test_feature_branch_carrying_the_run_pr_does_not_block(self):
        repo = make_repo()
        git(repo, "checkout", "-q", "-b", "feat/thing")
        doc = make_handoff_doc()
        prs = [make_pr(4, citing(os.path.basename(doc)), head="feat/thing")]
        result = self.collect(repo, doc, prs=prs)
        self.assertEqual(result["blockers"], [])
        self.assertEqual(result["existing_pr"]["number"], 4)

    def test_a_resume_blocks_when_another_pr_shares_the_run_branch(self):
        """Phase 1 pushes to the run PR's branch. A second open PR with the
        same head would be updated by that push, and it is not this run's."""
        repo = make_repo()
        doc = make_handoff_doc()
        prs = [make_pr(10, citing(os.path.basename(doc)), head="feat/run"),
               make_pr(11, "someone else's", head="feat/run")]
        result = self.collect(repo, doc, prs=prs)
        self.assertEqual(result["existing_pr"]["number"], 10)
        self.assertIn("branch-has-other-pr", [b["code"] for b in result["blockers"]])

    def test_a_resume_on_the_run_branch_blocks_for_a_lower_numbered_sharer(self):
        repo = make_repo()
        git(repo, "checkout", "-q", "-b", "feat/run")
        doc = make_handoff_doc()
        prs = [make_pr(9, "someone else's", head="feat/run"),
               make_pr(10, citing(os.path.basename(doc)), head="feat/run")]
        result = self.collect(repo, doc, prs=prs)
        self.assertEqual(result["existing_pr"]["number"], 10)
        self.assertEqual(result["current_branch_pr"]["number"], 9)
        self.assertIn("branch-has-other-pr", [b["code"] for b in result["blockers"]])

    def test_several_run_prs_citing_one_handoff_block(self):
        """Two of the viewer's PRs citing one handoff name means either an
        abandoned run or two handoffs sharing a basename. Silently picking one
        resumes the wrong run half the time."""
        repo = make_repo()
        doc = make_handoff_doc()
        cite = citing(os.path.basename(doc))
        result = self.collect(repo, doc, prs=[make_pr(3, cite), make_pr(9, cite)])
        self.assertIn(
            "pickup-run-ambiguous", [b["code"] for b in result["blockers"]]
        )
        self.assertIsNone(result["existing_pr"])

    def test_unknown_viewer_blocks(self):
        """Without the authenticated login there is no telling the run's own
        PR from anyone else's, so a resume cannot be ruled out."""
        repo = make_repo()
        with mock.patch.object(preflight, "gh_open_prs", return_value=[]), \
             mock.patch.object(preflight, "gh_auth_state", return_value="ok"), \
             mock.patch.object(preflight, "gh_viewer", return_value=None):
            result = preflight.collect(repo, make_handoff_doc())
        self.assertIn("gh-viewer-unknown", [b["code"] for b in result["blockers"]])

    def test_operation_in_progress_blocks_even_on_a_clean_tree(self):
        repo = make_repo()
        start_empty_cherry_pick(repo)
        result = self.collect(repo, make_handoff_doc())
        self.assertIn(
            "operation-in-progress", [b["code"] for b in result["blockers"]]
        )

    def test_unknown_default_branch_blocks(self):
        """Phase 1 branches from the default branch. A guess there either
        builds on the wrong base or abandons the branch the handoff came from."""
        upstream = make_repo(default_branch="develop")
        repo = make_repo(default_branch="trunk")
        add_remote(repo, upstream)
        result = self.collect(repo, make_handoff_doc())
        self.assertIn(
            "default-branch-unknown", [b["code"] for b in result["blockers"]]
        )

    def test_unauthenticated_gh_blocks(self):
        repo = make_repo()
        result = self.collect(repo, make_handoff_doc(), authed="unauthenticated")
        self.assertIn("gh-unauthenticated", [b["code"] for b in result["blockers"]])

    def test_default_branch_is_not_a_blocker(self):
        """Sitting on main is the expected starting state; the skill branches
        from it. Blocking here would reject the common case."""
        repo = make_repo()
        result = self.collect(repo, make_handoff_doc())
        self.assertNotIn("on-default-branch", [b["code"] for b in result["blockers"]])
        self.assertTrue(result["on_default_branch"])

    def blocker_scenarios(self):
        """One state per blocker code, each producing that code."""
        def repo_with(*steps):
            repo = make_repo()
            for step in steps:
                step(repo)
            return repo

        def failing_status(args, cwd, timeout=None):
            if "status" in args:
                return 1, ""
            return REAL_RUN(args, cwd, timeout)

        on_feature = lambda repo: git(repo, "checkout", "-q", "-b", "feat/thing")
        doc = make_handoff_doc()
        upstream = make_repo(default_branch="develop")
        yield "cwd-unreadable", Path(make_temp_dir()) / "gone", doc, {}
        yield "not-a-git-repo", Path(make_temp_dir()), doc, {}
        yield "git-status-failed", repo_with(), doc, {"run": failing_status}
        yield "unborn-branch", make_unborn_repo(), doc, {}
        yield "detached-head", repo_with(
            lambda repo: git(repo, "checkout", "-q", "--detach")
        ), doc, {}
        yield "default-branch-unknown", repo_with(
            lambda repo: git(repo, "branch", "-q", "-m", "trunk"),
            lambda repo: add_remote(repo, upstream),
        ), doc, {}
        yield "operation-in-progress", repo_with(start_empty_cherry_pick), doc, {}
        yield "dirty-tree", repo_with(
            lambda repo: (repo / "stray.txt").write_text("x\n")
        ), doc, {}
        yield "handoff-doc-unreadable", repo_with(), "/nonexistent/h.md", {}
        yield "gh-timeout", repo_with(), doc, {"authed": "timeout"}
        yield "gh-host-unknown", repo_with(), doc, {"authed": "unknown-host"}
        yield "gh-unavailable", repo_with(), doc, {"authed": "unavailable"}
        yield "gh-unauthenticated", repo_with(), doc, {"authed": "unauthenticated"}
        yield "pr-lookup-truncated", repo_with(), doc, {
            "prs": [make_pr(n) for n in range(preflight.PR_LIST_LIMIT)]
        }
        yield "pr-lookup-failed", repo_with(), doc, {"prs": None}
        yield "gh-viewer-unknown", repo_with(), doc, {"viewer": None}
        cite = citing(os.path.basename(doc))
        yield "pickup-run-ambiguous", repo_with(), doc, {
            "prs": [make_pr(3, cite), make_pr(9, cite)]
        }
        yield "branch-has-other-pr", repo_with(on_feature), doc, {
            "prs": [make_pr(4, head="feat/thing")]
        }
        yield "default-branch-ahead", repo_with(
            lambda repo: add_remote(repo, make_repo(), origin_head="main"),
            lambda repo: (repo / "mine.txt").write_text("x\n"),
            lambda repo: git(repo, "add", "mine.txt"),
            lambda repo: git(repo, "commit", "-q", "-m", "mine"),
        ), doc, {}
        yield "default-branch-ahead-unknown", make_clone(), doc, {
            "run": lambda args, cwd, timeout=None: (
                (128, "") if args[:2] == ["git", "rev-list"]
                else REAL_RUN(args, cwd, timeout)
            )
        }
        yield "branch-ancestry-unknown", repo_with(on_feature), doc, {
            "branch_prs": [{"number": 6, "state": "MERGED",
                            "isCrossRepository": False,
                            "headRefOid": "0" * 40}],
            "run": lambda args, cwd, timeout=None: (
                (128, "") if args[:2] == ["git", "merge-base"]
                else REAL_RUN(args, cwd, timeout)
            ),
        }
        yield "git-unavailable", repo_with(), doc, {
            "run": lambda args, cwd, timeout=None: (
                (preflight.EXEC_FAILED_EXIT, "")
                if args[:2] == ["git", "rev-parse"] and "--show-toplevel" in args
                else REAL_RUN(args, cwd, timeout)
            )
        }
        yield "git-output-undecodable", repo_with(), doc, {
            "run": lambda args, cwd, timeout=None: (
                (preflight.OUTPUT_UNDECODABLE_EXIT, "")
                if args[:2] == ["git", "rev-parse"] and "--show-toplevel" in args
                else REAL_RUN(args, cwd, timeout)
            )
        }
        yield "git-failed", repo_with(), doc, {
            "run": lambda args, cwd, timeout=None: (
                (124, "")
                if args[:2] == ["git", "rev-parse"] and "--show-toplevel" in args
                else REAL_RUN(args, cwd, timeout)
            )
        }
        yield "git-timeout", repo_with(), doc, {
            "run": lambda args, cwd, timeout=None: (
                (preflight.TIMEOUT_EXIT, "")
                if args[:2] == ["git", "rev-parse"] and "--show-toplevel" in args
                else REAL_RUN(args, cwd, timeout)
            )
        }
        yield "branch-probe-failed", repo_with(), doc, {
            "run": lambda args, cwd, timeout=None: (
                (128, "") if args[:2] == ["git", "symbolic-ref"]
                else REAL_RUN(args, cwd, timeout)
            )
        }
        yield "head-probe-failed", repo_with(), doc, {
            "run": lambda args, cwd, timeout=None: (
                (128, "") if args[:2] == ["git", "rev-parse"]
                and "--verify" in args and "HEAD" in args
                else REAL_RUN(args, cwd, timeout)
            )
        }
        yield "branch-history-truncated", repo_with(on_feature), doc, {
            "branch_prs": [
                {"number": n, "state": "CLOSED", "isCrossRepository": True}
                for n in range(preflight.BRANCH_PR_LIST_LIMIT)
            ]
        }
        yield "pickup-run-finished", repo_with(), doc, {
            "merged_prs": [make_pr(8, cite)]
        }
        yield "merged-pr-lookup-truncated", repo_with(), doc, {
            "merged_prs": [make_pr(n, "x") for n in range(preflight.MERGED_PR_LIST_LIMIT)]
        }
        yield "no-remote", repo_with(), doc, {"has_remote": False}
        yield "remote-lookup-failed", repo_with(), doc, {"has_remote": None}
        yield "gh-base-repo-unknown", repo_with(), doc, {"base_repo": None}
        ahead_repo = repo_with(on_feature)
        merged_head = head_sha(ahead_repo)
        (ahead_repo / "later.txt").write_text("x\n")
        git(ahead_repo, "add", "later.txt")
        git(ahead_repo, "commit", "-q", "-m", "later")
        yield "branch-ahead-of-merged-pr", ahead_repo, doc, {
            "branch_prs": [{"number": 6, "state": "MERGED",
                            "isCrossRepository": False,
                            "headRefOid": merged_head}]
        }
        yield "branch-pr-closed", repo_with(on_feature), doc, {
            "branch_prs": [{"number": 6, "state": "CLOSED",
                            "isCrossRepository": False}]
        }
        yield "gh-base-repo-mismatch", repo_with(
            lambda repo: git(repo, "remote", "add", "origin",
                             "git@github.com:me/fork.git")
        ), doc, {"base_repo": "github.com/parent/fork"}

    def test_every_blocker_code_is_produced_and_carries_a_detail(self):
        """A blocker without a detail tells the reader that something is wrong
        but not what. Scenarios are checked against every code in the source,
        so a new blocker cannot ship without one."""
        covered = set()
        for code, cwd, doc, options in self.blocker_scenarios():
            with self.subTest(code=code), \
                 mock.patch.object(preflight, "run",
                                   side_effect=options.get("run", REAL_RUN)), \
                 mock.patch.object(preflight, "gh_open_prs",
                                   return_value=options.get("prs", [])), \
                 mock.patch.object(preflight, "gh_auth_state",
                                   return_value=options.get("authed", "ok")), \
                 mock.patch.object(preflight, "gh_viewer",
                                   return_value=options.get("viewer", VIEWER)), \
                 mock.patch.object(preflight, "gh_branch_prs",
                                   return_value=options.get("branch_prs", [])), \
                 mock.patch.object(preflight, "gh_merged_prs",
                                   return_value=options.get("merged_prs", [])), \
                 mock.patch.object(preflight, "gh_base_repo",
                                   return_value=options.get("base_repo", "github.com/me/fork")), \
                 mock.patch.object(preflight, "has_remote",
                                   return_value=options.get("has_remote", True)):
                result = preflight.collect(cwd, doc)
                blockers = {b["code"]: b for b in result["blockers"]}
                self.assertIn(code, blockers)
                self.assertTrue(blockers[code].get("detail"))
                covered.add(code)
        emitted = set(re.findall(r'"code": "([a-z-]+)"', SCRIPT.read_text()))
        # The crash blocker is emitted by main rather than collect; Cli covers it.
        self.assertEqual(covered, emitted - {"preflight-crashed"})


class ResumeLeavesTheCurrentBranch(unittest.TestCase):
    """A resume checks out the run PR's own branch, so the state of the branch
    it starts on says nothing about the run. The dirty tree still matters."""

    def collect(self, setup, prs):
        repo = make_clone()
        setup(repo)
        with mock.patch.object(preflight, "gh_open_prs", return_value=prs), \
             mock.patch.object(preflight, "gh_auth_state", return_value="ok"), \
             mock.patch.object(preflight, "gh_viewer", return_value=VIEWER):
            return preflight.collect(repo, make_handoff_doc())

    def codes(self, result):
        return [b["code"] for b in result["blockers"]]

    def run_pr(self):
        return [make_pr(11, citing("handoff-thing.md"), head="feat/thing")]

    def detach(self, repo):
        git(repo, "checkout", "-q", "--detach")

    def commit_on_default(self, repo):
        (repo / "mine.txt").write_text("x\n")
        git(repo, "add", "mine.txt")
        git(repo, "commit", "-q", "-m", "mine")

    def test_a_detached_head_does_not_block_a_resume(self):
        result = self.collect(self.detach, self.run_pr())
        self.assertEqual(result["existing_pr"]["number"], 11)
        self.assertNotIn("detached-head", self.codes(result))

    def test_unpublished_default_commits_do_not_block_a_resume(self):
        result = self.collect(self.commit_on_default, self.run_pr())
        self.assertNotIn("default-branch-ahead", self.codes(result))

    def test_the_same_states_still_block_a_fresh_run(self):
        self.assertIn("detached-head", self.codes(self.collect(self.detach, [])))
        self.assertIn("default-branch-ahead",
                      self.codes(self.collect(self.commit_on_default, [])))

    def test_a_dirty_tree_still_blocks_a_resume(self):
        def dirty(repo):
            (repo / "stray.txt").write_text("x\n")

        result = self.collect(dirty, self.run_pr())
        self.assertIn("dirty-tree", self.codes(result))

    def test_an_unknown_run_pr_keeps_the_blockers(self):
        """With the open-PR lookup failed there is no resume to excuse them."""
        result = self.collect(self.detach, None)
        self.assertIn("detached-head", self.codes(result))


class Resume(unittest.TestCase):
    def test_existing_pr_is_surfaced(self):
        repo = make_repo()
        doc = make_handoff_doc()
        prs = [make_pr(11, citing("handoff-thing.md"), head="feat/thing")]
        with mock.patch.object(preflight, "gh_open_prs", return_value=prs), \
             mock.patch.object(preflight, "gh_auth_state", return_value="ok"), \
             mock.patch.object(preflight, "gh_viewer", return_value=VIEWER):
            result = preflight.collect(repo, doc)
        self.assertEqual(result["existing_pr"]["number"], 11)

    def test_absent_pr_is_null(self):
        """A listing that succeeds but holds only unrelated pull requests, so the
        matcher actually runs; the empty listing is covered by `FindRunPrs`."""
        repo = make_repo()
        unrelated = [make_pr(4, "Something else entirely", head="feat/other")]
        with mock.patch.object(preflight, "gh_open_prs", return_value=unrelated), \
             mock.patch.object(preflight, "gh_auth_state", return_value="ok"), \
             mock.patch.object(preflight, "gh_viewer", return_value=VIEWER):
            result = preflight.collect(repo, make_handoff_doc())
        self.assertIsNone(result["existing_pr"])

    def test_failed_git_status_blocks(self):
        repo = make_repo()
        real_run = preflight.run

        def fake_run(args, cwd):
            if "status" in args:
                return 1, ""
            return real_run(args, cwd)

        with mock.patch.object(preflight, "run", side_effect=fake_run), \
             mock.patch.object(preflight, "gh_open_prs", return_value=[]), \
             mock.patch.object(preflight, "gh_auth_state", return_value="ok"), \
             mock.patch.object(preflight, "gh_viewer", return_value=VIEWER):
            result = preflight.collect(repo, make_handoff_doc())
        self.assertIn("git-status-failed", [b["code"] for b in result["blockers"]])

    def test_saturated_lookup_blocks(self):
        """A full page means the window may have cut off the run's own PR.
        `gh pr list` returns newest first, so a stale resume against a busy repo
        is the case that silently opens a duplicate."""
        repo = make_repo()
        page = [{"number": n, "body": ""} for n in range(preflight.PR_LIST_LIMIT)]
        with mock.patch.object(preflight, "gh_open_prs", return_value=page), \
             mock.patch.object(preflight, "gh_auth_state", return_value="ok"), \
             mock.patch.object(preflight, "gh_viewer", return_value=VIEWER):
            result = preflight.collect(repo, make_handoff_doc())
        self.assertIn("pr-lookup-truncated", [b["code"] for b in result["blockers"]])

    def test_short_page_does_not_block(self):
        repo = make_repo()
        page = [{"number": 1, "body": ""}]
        with mock.patch.object(preflight, "gh_open_prs", return_value=page), \
             mock.patch.object(preflight, "gh_auth_state", return_value="ok"), \
             mock.patch.object(preflight, "gh_viewer", return_value=VIEWER):
            result = preflight.collect(repo, make_handoff_doc())
        self.assertNotIn(
            "pr-lookup-truncated", [b["code"] for b in result["blockers"]]
        )

    def test_gh_timeout_is_not_reported_as_unauthenticated(self):
        """A hung network call and a missing credential are different problems
        with different remedies; one label for both sends the reader wrong."""
        repo = make_repo()
        with mock.patch.object(preflight, "gh_auth_state", return_value="timeout"):
            result = preflight.collect(repo, make_handoff_doc())
        codes = [b["code"] for b in result["blockers"]]
        self.assertIn("gh-timeout", codes)
        self.assertNotIn("gh-unauthenticated", codes)

    def test_failed_lookup_blocks_rather_than_reporting_no_pr(self):
        """Proceeding on a failed lookup would open a second PR for a run that
        already has one, unattended and outward-facing."""
        repo = make_repo()
        with mock.patch.object(preflight, "gh_open_prs", return_value=None), \
             mock.patch.object(preflight, "gh_auth_state", return_value="ok"), \
             mock.patch.object(preflight, "gh_viewer", return_value=VIEWER):
            result = preflight.collect(repo, make_handoff_doc())
        self.assertIn("pr-lookup-failed", [b["code"] for b in result["blockers"]])
        self.assertIsNone(result["existing_pr"])

    def test_genuinely_empty_lookup_does_not_block(self):
        repo = make_repo()
        with mock.patch.object(preflight, "gh_open_prs", return_value=[]), \
             mock.patch.object(preflight, "gh_auth_state", return_value="ok"), \
             mock.patch.object(preflight, "gh_viewer", return_value=VIEWER):
            result = preflight.collect(repo, make_handoff_doc())
        self.assertNotIn("pr-lookup-failed", [b["code"] for b in result["blockers"]])

    def test_unauthenticated_gh_does_not_also_report_lookup_failure(self):
        """One root cause, one blocker. The gh-unauthenticated blocker already
        explains why no lookup happened."""
        repo = make_repo()
        with mock.patch.object(preflight, "gh_auth_state", return_value="unauthenticated"):
            result = preflight.collect(repo, make_handoff_doc())
        codes = [b["code"] for b in result["blockers"]]
        self.assertIn("gh-unauthenticated", codes)
        self.assertNotIn("pr-lookup-failed", codes)

    def test_pr_lookup_skipped_when_gh_unauthenticated(self):
        """No auth means no reliable answer about existing PRs. Reporting null
        as though the lookup succeeded would let a resume silently restart."""
        repo = make_repo()
        with mock.patch.object(preflight, "gh_open_prs") as lookup, \
             mock.patch.object(preflight, "gh_auth_state", return_value="unauthenticated"):
            result = preflight.collect(repo, make_handoff_doc())
        lookup.assert_not_called()
        self.assertIsNone(result["existing_pr"])


class BaseRepoResolvedBeforePrLookups(unittest.TestCase):
    """The PR lookups run against whatever repository `gh` targets. When that is
    not `origin`'s, their answers describe the wrong repository, and they must
    not reach the facts a later phase acts on or the triage file records."""

    def collect(self, base, branch="feat/x", branch_prs=None, merged=None,
                open_prs=None):
        repo = make_repo()
        git(repo, "checkout", "-q", "-b", branch)
        with mock.patch.object(preflight, "gh_open_prs",
                               return_value=open_prs if open_prs is not None else []) as opened, \
             mock.patch.object(preflight, "gh_auth_state", return_value="ok"), \
             mock.patch.object(preflight, "gh_viewer", return_value=VIEWER), \
             mock.patch.object(preflight, "gh_base_repo", return_value=base), \
             mock.patch.object(preflight, "gh_merged_prs", return_value=merged or []) as merged_lookup, \
             mock.patch.object(preflight, "gh_branch_prs", return_value=branch_prs or []) as history:
            result = preflight.collect(repo, make_handoff_doc())
        return result, (opened, merged_lookup, history)

    def codes(self, result):
        return [b["code"] for b in result["blockers"]]

    def test_a_mismatch_skips_every_pr_lookup_and_nulls_the_pr_facts(self):
        parent_pr = make_pr(7, citing("handoff-thing.md"), head="feat/x")
        result, lookups = self.collect("github.com/parent/fork",
                                       open_prs=[parent_pr])
        for lookup in lookups:
            lookup.assert_not_called()
        self.assertEqual(self.codes(result), ["gh-base-repo-mismatch"])
        self.assertIsNone(result["existing_pr"])
        self.assertIsNone(result["current_branch_pr"])
        self.assertIsNone(result["branch_pr_merged"])

    def test_an_unknown_base_still_blocks_with_the_lookups_skipped(self):
        """Skipping the lookups must not leave the unknown base unreported."""
        result, lookups = self.collect(None)
        for lookup in lookups:
            lookup.assert_not_called()
        self.assertEqual(self.codes(result), ["gh-base-repo-unknown"])

    def test_a_matching_base_runs_the_lookups(self):
        result, lookups = self.collect("github.com/me/fork")
        for lookup in lookups:
            lookup.assert_called()
        self.assertEqual(result["blockers"], [])


class SeveralLookupFailures(unittest.TestCase):
    def test_each_failed_lookup_is_reported_with_its_own_detail(self):
        repo = make_repo()
        git(repo, "checkout", "-q", "-b", "feat/x")
        with mock.patch.object(preflight, "gh_open_prs", return_value=[]), \
             mock.patch.object(preflight, "gh_auth_state", return_value="ok"), \
             mock.patch.object(preflight, "gh_viewer", return_value=VIEWER), \
             mock.patch.object(preflight, "gh_merged_prs", return_value=None), \
             mock.patch.object(preflight, "gh_branch_prs", return_value=None):
            result = preflight.collect(repo, make_handoff_doc())
        failed = [b for b in result["blockers"] if b["code"] == "pr-lookup-failed"]
        self.assertEqual(len(failed), 2)
        self.assertEqual(len({b["detail"] for b in failed}), 2)


class FinishedRun(unittest.TestCase):
    """A run whose pull request merged leaves nothing open. Without a lookup of
    merged pull requests a re-run reads as a fresh one and repeats the work."""

    def collect(self, merged, open_prs=None):
        repo = make_repo()
        with mock.patch.object(preflight, "gh_open_prs",
                               return_value=open_prs or []), \
             mock.patch.object(preflight, "gh_auth_state", return_value="ok"), \
             mock.patch.object(preflight, "gh_viewer", return_value=VIEWER), \
             mock.patch.object(preflight, "gh_merged_prs",
                               return_value=merged) as lookup:
            result = preflight.collect(repo, make_handoff_doc())
        return result, lookup

    def codes(self, result):
        return [b["code"] for b in result["blockers"]]

    def test_a_merged_run_pr_blocks(self):
        merged = [make_pr(7, citing("handoff-thing.md"))]
        result, _ = self.collect(merged)
        self.assertIn("pickup-run-finished", self.codes(result))

    def test_a_merged_pr_by_someone_else_does_not_block(self):
        merged = [make_pr(7, citing("handoff-thing.md"), login="colleague")]
        result, _ = self.collect(merged)
        self.assertNotIn("pickup-run-finished", self.codes(result))

    def test_a_merged_pr_that_only_quotes_the_citation_does_not_block(self):
        merged = [make_pr(7, "Not " + citing("handoff-thing.md"))]
        result, _ = self.collect(merged)
        self.assertNotIn("pickup-run-finished", self.codes(result))

    def test_nothing_merged_is_clear(self):
        result, _ = self.collect([])
        self.assertEqual(result["blockers"], [])

    def test_a_failed_lookup_fails_closed(self):
        result, _ = self.collect(None)
        self.assertIn("pr-lookup-failed", self.codes(result))

    def test_a_full_window_fails_closed(self):
        merged = [make_pr(n, "unrelated") for n in range(preflight.MERGED_PR_LIST_LIMIT)]
        result, _ = self.collect(merged)
        self.assertIn("merged-pr-lookup-truncated", self.codes(result))

    def test_an_open_run_pr_resumes_without_the_merged_lookup(self):
        open_prs = [make_pr(11, citing("handoff-thing.md"), head="feat/thing")]
        result, lookup = self.collect([], open_prs)
        lookup.assert_not_called()
        self.assertEqual(result["existing_pr"]["number"], 11)

    def test_the_search_asks_for_merged_prs_by_the_viewer_naming_the_document(self):
        seen = []

        def fake(args, cwd, timeout=None):
            seen.append(args)
            return 0, "[]"

        with mock.patch.object(preflight, "run", side_effect=fake):
            found = REAL_GH_MERGED_PRS(".", "/tmp/x/handoff-thing.md", VIEWER)
        self.assertEqual(found, [])
        args = seen[0]
        self.assertEqual(args[args.index("--state") + 1], "merged")
        self.assertEqual(args[args.index("--author") + 1], VIEWER)
        self.assertIn("handoff-thing.md", args[args.index("--search") + 1])
        self.assertIn(str(preflight.MERGED_PR_LIST_LIMIT), args)

    def test_failure_modes_are_none_rather_than_empty(self):
        for result in [(1, ""), (0, ""), (0, "not json"), (0, "{}")]:
            with self.subTest(result=result), \
                 mock.patch.object(preflight, "run", return_value=result):
                self.assertIsNone(
                    REAL_GH_MERGED_PRS(".", "/tmp/x/h.md", VIEWER)
                )


class CodeownersUnknownWithoutRepo(unittest.TestCase):
    """Paths were asked about and there was nowhere to read CODEOWNERS from.
    Reporting an empty, readable result tells the run nobody owns the code."""

    def collect(self, directory, paths):
        with mock.patch.object(preflight, "gh_open_prs", return_value=[]), \
             mock.patch.object(preflight, "gh_auth_state", return_value="ok"), \
             mock.patch.object(preflight, "gh_viewer", return_value=VIEWER):
            return preflight.collect(directory, make_handoff_doc(), paths)

    def test_paths_with_no_repository_report_null(self):
        result = self.collect(Path(make_temp_dir()), ["a.md"])
        self.assertIn("codeowners", result)
        self.assertIsNone(result["codeowners"])

    def test_no_paths_with_no_repository_is_still_the_empty_readable_answer(self):
        result = self.collect(Path(make_temp_dir()), [])
        self.assertEqual(
            result["codeowners"],
            {"file": None, "owners": [], "readable": True, "checked": False},
        )

    def test_a_lookup_that_ran_says_it_was_checked(self):
        repo = make_repo()
        with mock.patch.object(preflight, "gh_open_prs", return_value=[]), \
             mock.patch.object(preflight, "gh_auth_state", return_value="ok"), \
             mock.patch.object(preflight, "gh_viewer", return_value=VIEWER):
            result = preflight.collect(repo, make_handoff_doc(), ["a.md"])
        self.assertTrue(result["codeowners"]["checked"])


class FailureShapesTheOtherTestsMissed(unittest.TestCase):
    def test_open_pr_listing_that_is_not_a_list_is_a_failure(self):
        with mock.patch.object(preflight, "run", return_value=(0, '{"a": 1}')):
            self.assertIsNone(preflight.gh_open_prs("."))

    def test_a_merged_pr_without_a_head_oid_is_unknown(self):
        repo = make_repo()
        for missing in (None, ""):
            with self.subTest(missing=missing):
                self.assertIsNone(preflight._head_is_within(repo, missing))

    @SKIP_AS_ROOT
    def test_a_handoff_document_that_exists_but_cannot_be_read_blocks(self):
        repo = make_repo()
        doc = make_handoff_doc()
        os.chmod(doc, 0o000)
        self.addCleanup(os.chmod, doc, 0o644)
        with mock.patch.object(preflight, "gh_open_prs", return_value=[]), \
             mock.patch.object(preflight, "gh_auth_state", return_value="ok"), \
             mock.patch.object(preflight, "gh_viewer", return_value=VIEWER):
            result = preflight.collect(repo, doc)
        self.assertIn("handoff-doc-unreadable",
                      [b["code"] for b in result["blockers"]])
        self.assertFalse(result["handoff_doc"]["readable"])

    def test_a_directory_only_pattern_does_not_claim_a_file_of_that_name(self):
        self.assertFalse(preflight._codeowners_matches("docs/", "docs"))
        self.assertFalse(preflight._codeowners_matches("docs/", "src/docs"))
        self.assertTrue(preflight._codeowners_matches("docs/", "docs/a.md"))


class Cli(unittest.TestCase):
    def run_main(self, argv, prs=None, authed="ok"):
        out = []
        with mock.patch.object(preflight, "gh_open_prs", return_value=prs or []), \
             mock.patch.object(preflight, "gh_auth_state", return_value=authed), \
             mock.patch.object(preflight, "gh_viewer", return_value=VIEWER), \
             mock.patch("builtins.print", side_effect=lambda *a, **k: out.append(a[0] if a else "")):
            code = preflight.main(argv)
        return code, "\n".join(str(line) for line in out)

    def test_clean_run_exits_zero_with_json(self):
        repo = make_repo()
        git(repo, "checkout", "-q", "-b", "feat/thing")
        code, output = self.run_main(
            ["--handoff-doc", make_handoff_doc(), "--cwd", str(repo)]
        )
        self.assertEqual(code, preflight.CLEAR)
        parsed = json.loads(output)
        self.assertEqual(parsed["current_branch"], "feat/thing")

    def test_blocked_run_exits_one_and_still_emits_json(self):
        """The blocked exit still prints the full fact set. A gate that reports
        only its verdict forces the caller to re-derive why."""
        repo = make_repo()
        (repo / "stray.txt").write_text("x\n")
        code, output = self.run_main(
            ["--handoff-doc", make_handoff_doc(), "--cwd", str(repo)]
        )
        self.assertEqual(code, preflight.BLOCKED)
        parsed = json.loads(output)
        self.assertTrue(parsed["blockers"])

    def test_paths_resolve_owners_end_to_end(self):
        """The `--paths` route (and `--paths-from -`, which Phase 5 uses) names a
        reviewer, and it is the one place the CODEOWNERS matcher is reached
        through `collect`."""
        repo = make_repo()
        (repo / ".github").mkdir()
        (repo / ".github" / "CODEOWNERS").write_text("skills/ @skills-team\n")
        git(repo, "add", ".github/CODEOWNERS")
        git(repo, "commit", "-q", "-m", "owners")
        code, output = self.run_main([
            "--handoff-doc", make_handoff_doc(),
            "--cwd", str(repo),
            "--paths", "skills/pickup/SKILL.md",
        ])
        self.assertEqual(code, preflight.CLEAR)
        parsed = json.loads(output)
        self.assertEqual(parsed["codeowners"]["owners"], ["@skills-team"])
        self.assertTrue(parsed["codeowners"]["readable"])

    def test_paths_can_be_read_from_stdin_nul_separated(self):
        """A path with a space, or one starting with `-`, survives only when it
        never passes through argv."""
        repo = make_repo()
        (repo / ".github").mkdir()
        (repo / ".github" / "CODEOWNERS").write_text("-odd.md @odd-team\n")
        git(repo, "add", ".github/CODEOWNERS")
        git(repo, "commit", "-q", "-m", "owners")
        with mock.patch("sys.stdin", io.StringIO("-odd.md\0a b.md\0")):
            code, output = self.run_main([
                "--handoff-doc", make_handoff_doc(),
                "--cwd", str(repo),
                "--paths-from", "-",
            ])
        self.assertEqual(code, preflight.CLEAR)
        self.assertEqual(json.loads(output)["codeowners"]["owners"], ["@odd-team"])

    def test_paths_from_anything_but_stdin_is_a_usage_error(self):
        with contextlib.redirect_stderr(io.StringIO()):
            code, _ = self.run_main(
                ["--handoff-doc", "x.md", "--paths-from", "somefile"]
            )
        self.assertEqual(code, preflight.USAGE_ERROR)

    def test_paths_and_paths_from_together_are_a_usage_error(self):
        """Taking one silently would report owners for a different list than the
        caller thinks it asked about."""
        with contextlib.redirect_stderr(io.StringIO()), \
             mock.patch("sys.stdin", io.StringIO("")):
            code, _ = self.run_main(
                ["--handoff-doc", "x.md", "--paths", "a.md", "--paths-from", "-"]
            )
        self.assertEqual(code, preflight.USAGE_ERROR)

    def test_crash_exits_distinctly_and_still_emits_json(self):
        """An uncaught exception exits 1 with empty stdout, which is the blocked
        exit with nothing to read. The caller then hunts for blockers in an
        empty string instead of learning the gate itself broke."""
        with mock.patch.object(preflight, "collect", side_effect=RuntimeError("boom")):
            code, output = self.run_main(["--handoff-doc", "x.md"])
        self.assertEqual(code, preflight.CRASHED)
        self.assertNotIn(code, (preflight.CLEAR, preflight.BLOCKED))
        parsed = json.loads(output)
        self.assertEqual(
            [b["code"] for b in parsed["blockers"]], ["preflight-crashed"]
        )
        self.assertIn("boom", parsed["blockers"][0]["detail"])

    def test_missing_required_argument_is_a_usage_error(self):
        with contextlib.redirect_stderr(io.StringIO()):
            code, _ = self.run_main(["--cwd", "/tmp"])
        self.assertEqual(code, preflight.USAGE_ERROR)

    def test_help_exits_zero(self):
        """`--help` is a successful request for help, not a usage error.
        argparse already encodes that distinction in the code it raises with;
        flattening every SystemExit discards it."""
        with contextlib.redirect_stdout(io.StringIO()):
            code = preflight.main(["--help"])
        self.assertEqual(code, preflight.CLEAR)


if __name__ == "__main__":
    unittest.main()

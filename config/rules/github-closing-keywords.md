# GitHub Closing Keywords

Context: a PR that replaced a Renovate PR explained, in its description, that Renovate "closes #N itself" once the replacement merged. `closes #N` is a GitHub closing keyword, so merging the replacement closed the Renovate PR at once, in the very section that asked reviewers not to close it by hand. The closed PR's timeline named the merged PR as the closer and attributed the close to whoever clicked merge.

## What triggers it

- **Keywords:** `close`, `closes`, `closed`, `fix`, `fixes`, `fixed`, `resolve`, `resolves`, `resolved`, in any case, with or without a trailing colon, directly before a reference: `#N`, `owner/repo#N`, `GH-N`, or a full issue or PR URL. The docs list only the first two, but GitHub links `GH-N` and issue URLs as closing references too (checked on public PRs, 2026-12).
- **Where:** a PR description or a commit message, including the one written at merge time. A squash merge can build that message from the PR title and the branch's commits, so a keyword in a title counts once it lands there. It takes effect when that PR, or the commit, lands on the default branch ([GitHub docs](https://docs.github.com/en/issues/tracking-your-work-with-issues/using-issues/linking-a-pull-request-to-an-issue)). While a PR targets any other branch, keywords in its description are ignored, but grep it anyway: GitHub retargets a stacked PR when its base branch is merged and deleted, which can make the keyword live. A keyword in a commit message closes the reference once that commit reaches the default branch, whichever branch it was first merged into.
- **Pull requests close too, not only issues.** The docs only spell this out for a keyword pointing at a PR comment, but a plain `closes #N` naming a PR closed that PR on merge (observed 2026-12).
- **Ordinary prose walks into it:** "and closes #N itself", "which fixes #N", "this resolves #N's flake".

## Rules

1. **Put a closing keyword directly before a reference only when I want GitHub to close it on merge.** Otherwise put the reference first or use another verb: "#N gets closed by Renovate", "Renovate will shut that PR (#N)", "supersedes #N", "relates to #N".
2. **Grep every PR title, PR description and commit message before publishing, and the final merge message before merging.** A hit is either intended (keep it) or a sentence to reword. Join the lines first (`tr`): commit bodies wrap at 72 characters, so a keyword can end one line with the reference starting the next. The GitHub docs say nothing about a line break between keyword and reference, so treat a split form as a hit rather than assume it is safe:

   ```sh
   tr '\n' ' ' < draft.md | grep -oiE '\b(close[sd]?|fix(e[sd])?|resolve[sd]?)(:?[[:space:]]*#|(:[[:space:]]*|[[:space:]]+)([[:alnum:]_.-]+/[[:alnum:]_.-]+#|GH-|https?://github\.com/[[:alnum:]_.-]+/[[:alnum:]_.-]+/(issues|pull)/))[0-9]+'
   ```

   `-o` prints just the matched text, since the joined input is one line. No output means clean only if nothing was printed to stderr: a missing file or `tr: Illegal byte sequence` means some or all of the draft was not checked, even if other hits were printed. Fix the file and rerun.

3. **Editing the text after merge does not undo the close.** If the close was wrong, reopen deliberately (first check what reopening means to any bot that manages the item; Renovate, for one, matches closed PRs by branch name and title), and fix the wording so the record stays accurate.

**Why:** the keyword fires silently at merge time, long after the text was written and reviewed, and a sentence describing something closing reads as harmless prose to every reviewer.

Related: [`temp-file-path-discipline`](temp-file-path-discipline.md) (read outward artifacts back after creating them), [`self-correction-loop`](self-correction-loop.md) (this rule came from a correction).

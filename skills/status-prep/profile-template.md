# Status profile template

A status profile holds one area's sources, so every refresh runs the same queries. Keep it in a durable local folder, never a scratchpad. When it names work repos, people or internal URLs, keep it out of public repos and point to it from the project's memory. Fill what applies and drop any heading with no source.

## Building one

Discover first; ask only for the rest.

- **Repos:** the current repo (`gh repo view --json nameWithOwner`), plus repos the owner opened PRs in over the last month (`gh search prs --author @me --created ">=<date>" --json repository`).
- **Releases and deploys:** the release and deploy workflows in `.github/workflows`, and the deploy repo or API they write to.
- **Flags:** where the repo reads flag names, and the files or service that set them per environment.
- **Chat:** channels found by searching for the repo or product name.
- **Meetings:** recurring calendar events in the next two weeks that name the area or a teammate.
- **Ask the user:** the goals tracker, which meetings matter, and the notes-line prefix.

Show the draft to the user and save it once they confirm.

## Template

```markdown
# Status profile: <area>

Owner: <name>, GitHub <login>, chat id <id>; notes prefix `[XX]`
Artifact: <title>, slug <uuid>, <url>
Last refresh: <YYYY-MM-DD>, version <id>
Local checkout: <path>

## Repos
- <owner/repo>: primary
- <owner/repo>: adjacent (the owner's PRs only)

## Releases
- Cut: <how a release is made, and how to read its date>
- Version per environment: <file or API per environment, and the field to read>
- Deploy runs: <workflow, and how to list its runs>
- Stuck-stage signal: <what a stalled promotion looks like, and how long a normal one takes>

## Flags
- Per environment: <paths or API>
- Report: <flag names>

## Readiness (optional)
- <how to count the regions or cells that run the backend version a feature needs>

## Goals
- Tracker: <url>; read with <connector or browser>
- Planning thread: <link>

## Chat
- <#channel> (<id>): <what to look for>
- Announcements: <#channel>: freezes, incidents

## Meetings
| Meeting | Card | Notes |
| --- | --- | --- |
| <name, day and time> | team sync, 1:1 or design review | <where the notes go> |

For each 1:1: <person>: notes doc <url> (manual and Gemini notes); DM <id>; shared channels <#channel>

## Team
- <name>: <role, if known>

## Constraints
- Freeze gate: <file or check>; announced in <channel>

## Other checks
- <for example open security alerts, and the command>

## Live state
- <memory names, handoff folder>
```

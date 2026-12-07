---
name: release
description: Cut a CAN Toolbox release - version bump PR, then the Release workflow that builds, verifies and publishes the exe.
disable-model-invocation: true
argument-hint: "[X.Y.Z] [rehearsal]"
---

Release CAN Toolbox. The user invoking this skill is the release authorization: do not ask again between steps. Arguments: `$ARGUMENTS` (a version `X.Y.Z`, optionally the word `rehearsal`).

Facts that hold the procedure together (details: `.github/workflows/release.yml`, `scripts/release_check.py`, `docs/architecture.md#build-and-release`):
- A release is two moves: a normal PR bumps the version and the changelog; then `release.yml` is dispatched against `main`.
- The workflow checks the version, runs the full suite and the GUI smoke test, builds the exe, checks its version info, starts it for 25 s, and only then tags and publishes (`publish=true`). Any failure stops it before the tag, so a failed run publishes nothing.
- Never overwrite or move a published version or tag. Dispatch the publishing run exactly once.

## 1. Choose the version
- Use the version in `$ARGUMENTS`. If none was given, read `## [Unreleased]` in `CHANGELOG.md` and the current version in `pyproject.toml`: breaking change (see `docs/migration-*.md`) -> major, `### Added` or a visible behaviour change -> minor, only fixes -> patch. State the choice and continue.
- Stop if `[Unreleased]` is empty or `vX.Y.Z` already exists (`git tag -l`, `gh release view vX.Y.Z`).

## 2. Release PR
1. Start from `origin/main` on `dev/release-X.Y.Z` (a temporary worktree when the checkout has unrelated work, see `~/.claude/ref/git-delivery.md`).
2. Set the version in `src/can_toolbox/__init__.py` and `pyproject.toml` (the only two places).
3. In `CHANGELOG.md` rename `## [Unreleased]` to `## [X.Y.Z] - <today, YYYY-MM-DD>` and add a fresh empty `## [Unreleased]` above it. Do not reword entries.
4. Verify: `python scripts/release_check.py X.Y.Z --notes <scratch dir>/release-notes.md` (a path outside the repo, written in whichever shell you run it in; must pass), `python -m ruff check .`, `python -m pytest -q`.
5. Commit `chore(release): X.Y.Z`, push, open a ready PR. Wait for CI with `gh pr checks <n> --watch --fail-fast` as a background command; on a failure use `ci-watcher`. Merge with `gh pr merge --match-head-commit <sha>` once green and mergeable. Deliberate exception to the global rule: skip the `reviewer` agent, the diff is a mechanical version and changelog edit.

## 3. Dispatch the Release workflow once
After the merge, from the updated `main`:
- Default: `gh workflow run release.yml --ref main -f version=X.Y.Z -f publish=true`
- With `rehearsal`: omit `-f publish=true`. It builds and verifies and uploads the artifact only; report that nothing was published and stop.

Note the newest run id (`gh run list --workflow release.yml --limit 1 --json databaseId`) before dispatching. Afterwards take the first run with a larger id, `event` `workflow_dispatch` and `headSha` equal to the merge commit (`--json databaseId,event,headSha,status`); retry a few times, the new run can take seconds to appear. Then wait without watching in the main session (a hook denies `gh run watch` there): one background Bash command that loops `gh run view <id> --json status -q .status` every 30 s until `completed`, then prints `gh run view <id> --json conclusion,url`. This one script loop is a deliberate exception to "never poll": it costs no model turns. If the run fails, use `ci-watcher` for the cause; fix it in a new PR whose changelog entry goes into the existing `## [X.Y.Z]` section (an entry under `[Unreleased]` makes `release_check.py` refuse), then dispatch again (nothing was tagged, so this is not a second release).

## 4. Check the result
- `gh release view vX.Y.Z --json tagName,assets,url`: one asset `CanToolbox-X.Y.Z.exe`, notes equal to the changelog section.
- Report the release URL, the merged PR, the run URL, and what the workflow verified (version info, exe started 25 s on the runner). State what it did not verify: no run on a machine with Vector or PCAN hardware and no licensed MATLAB for Dataset export, as the project guide says.
- Do not watch CI on `main` after the merge.

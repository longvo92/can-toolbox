---
name: vendor-sync
description: Pull the vendored DBC comparison code from the dbc-compare-tool checkout into CAN Toolbox, verify it and deliver it as a PR.
disable-model-invocation: true
argument-hint: "[path to the dbc-compare-tool checkout]"
---

Sync the vendored DBC comparison files with their source repository. The user invoking this skill is the authorization for the whole flow (branch, commit, PR, merge); do not ask again between steps. Argument: `$ARGUMENTS`, the checkout path; default is the sibling of the main checkout, `C:\Users\LEGION\01_Project_workspace\dbc-compare-tool`.

What is vendored (AGENTS.md, "Invariants"): `src/can_toolbox/dbc_compare/**` (translations included), `ui/compare_tab.py` and `ui/ecu_focus.py`. In the source repo the package is `src/dbc_compare_tool/`, same relative layout. The source repo is the source of truth: never edit these files here, not even to fix a bug found while syncing. Report the bug and stop; the fix belongs in a PR there, then a new sync.

## 1. Check the source
- `git -C <checkout> fetch`, then `git -C <checkout> status -sb`: it must be clean, on its default branch. If behind and clean, `git -C <checkout> pull --ff-only`. Also `git fetch origin` here, so the branch below starts from the current `origin/main`. A dirty checkout, another branch or a diverged one: stop and report (a sync should carry released or merged upstream code only, unless the user said otherwise).
- Note the upstream version and commit (`git -C <checkout> log --oneline -1`) and read its `CHANGELOG.md` for what changed since the last sync.

## 2. Find the drift
`python scripts/check_vendored.py <checkout>`:
- exit 0: nothing to sync; say so and stop.
- exit 2: the check could not be made (wrong folder, unreadable file); fix the invocation, do not guess.
- exit 1: it lists each file that differs or is missing on one side.

## 3. Copy
Start `dev/vendor-dbc-compare-<upstream version or short sha>` from `origin/main` (a temporary worktree when the checkout has unrelated work, see `~/.claude/ref/git-delivery.md`).
- Copy every listed file from `<checkout>/src/dbc_compare_tool/<path>` to `src/can_toolbox/<path>` with `cp` in Bash (the path guard hook asks on Edit/Write for these files because a sync is the only legitimate change).
- A file listed as present here but missing upstream was deleted upstream: delete it here (`git rm`). Create folders as needed. Names differing only by letter case are real differences: use the upstream spelling.
- `dbc_compare/i18n.py` (the comparison translations) is vendored: copy it like the rest. Never copy `__pycache__`, `*.pyc` or anything outside the vendored list, in particular the upstream `src/dbc_compare_tool/{i18n,app_paths,release_notes,__init__,__main__}.py` and every `ui/` file except `compare_tab.py` and `ecu_focus.py` (`ui/widgets.py`, `ui/theme.py` and the others differ here on purpose).
- Re-run `python scripts/check_vendored.py <checkout>`: it must exit 0.

## 4. Fit it to this app
- `compare_tab.py` and `ecu_focus.py` import `TextBinder`, `section`, `scrollable`, `dialog_buttons`, `NoWheelComboBox` and `DropLineEdit` from the non-vendored `ui/widgets.py`, which `check_vendored.py` does not cover. `widgets.py` differs from the upstream one on purpose (it imports `can_toolbox.i18n` and has local additions), so never copy it. Instead diff the two (`diff <(tr -d '\r' < <checkout>/src/dbc_compare_tool/ui/widgets.py) <(tr -d '\r' < src/can_toolbox/ui/widgets.py)`), look only at those six names, and port any change in their signature or behaviour by hand into the local `widgets.py`.
- Then run `python -c "import can_toolbox.ui.compare_tab, can_toolbox.ui.ecu_focus"`. An `ImportError` naming a `widgets.py` name: fix `widgets.py`. An `ImportError` naming anything else (a new upstream `ui` module, `..i18n`, `..app_paths`) means the vendoring boundary changed: stop and report, or in the same PR extend `VENDORED_UI_FILES` in `scripts/check_vendored.py`, the AGENTS.md invariant, the lists in `.claude/hooks/guard_paths.py` and `tests/test_check_vendored.py`.
- A new or changed user-visible DBC comparison feature: update `resources/help/user_guide.md` and `user_guide_vi.md` in the section where a user looks for it (rules in AGENTS.md, "User documentation"), and add one `CHANGELOG.md` bullet under `## [Unreleased]` written for users, not the upstream commit text. A change with no visible effect gets one `### Changed` bullet at most.
- `docs/architecture.md`: only if the vendoring boundary itself changed.

## 5. Verify
`python -m ruff check .`, then `python -m pytest -q` (the whole suite; the Qt tests run offscreen). In Git Bash, to fail fast, first run the tests that import the vendored code: `python -m pytest -q $(grep -lE "dbc_compare|compare_tab|ecu_focus" tests/*.py)` (the list changes, so select it by import), plus `tests/test_startup_imports.py`. After the suite run `python scripts/smoke.py --gui`. `tests/golden/**` must stay untouched; a golden diff is a regression, not something to re-record.

## 6. Deliver
Commit `feat(dbc_compare): sync from dbc-compare-tool <version>` (or `fix(...)` / `chore(...)` to match what the upstream change is), push, open a ready PR whose body lists the upstream version and commit, the copied, added and deleted files and the verification. Run the `reviewer` agent on the PR for the files outside the vendored list only (`widgets.py`, guides, changelog, tests): the vendored files were reviewed upstream. Wait for CI with `gh pr checks <n> --watch --fail-fast` in the background (a failed check goes to `ci-watcher`), confirm `gh pr view <n> --json state,mergeable,mergeStateStatus,statusCheckRollup` is green and mergeable, merge with `gh pr merge --match-head-commit <sha>`, and report the PR, the upstream commit and anything not verified (the comparison engine and its Excel report are covered by tests only, not by a run against the user's own DBC set).

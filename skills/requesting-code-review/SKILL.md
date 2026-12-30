---
name: requesting-code-review
description: Use when performing an independent per-card code review on Hermes Kanban [review] cards
---

# Requesting & Performing Code Review (Hermes Kanban)

Every implementation card carries `[review]` so `calling-mom` routes completion to the independent `reviewer` profile. (`[Final Review]` is an audit-only gate card that runs on the worker profile with a model override and never switches to `reviewer`.)

## Context & Verification Efficiency

1. **Scoped Context & Compact Diffs:** Use the card brief, prior comments, and handoff summary already in the initial prompt. Call `kanban_show(task_id=...)` only to inspect another card. Read only cited line ranges of large Spec or Plan files. Run `git diff --stat` (`--stat` before `--`) first, then inspect changed hunks with `git diff -U3`.
2. **Reuse Verified Checks:**
   - **Rely on matching `calling-mom` passes:** When `calling-mom` stamped a passing **`verified`** result for the exact unchanged code (`HEAD` SHA, clean checkout) and the same `verify:` scope, rely on that pass without routinely repeating the entire suite. Independent review means auditing the diff, spec compliance, callers, and test assertions directly — not re-running identical suites.
   - **Investigate gaps with targeted checks:** Run a fast targeted check (e.g. `git diff --check` or a focused test/probe) only when investigating a weak assertion, suspected bug, or coverage gap.
   - **Require fresh full verification when prior results do not apply:** Run or request fresh full verification on **`[Final Review]`**, when explicitly required by the card or user, or whenever `verify:` is missing, stale, unreliable, skipped, or covers a different commit or scope.

## Full Two-Stage Code Review (Every Pass)

Audit the full card commits on every pass (`<base>..HEAD` for `[Final Review]`):
1. **Inspect Real Code & Tests in `HERMES_KANBAN_WORKSPACE`:**
   - Run `git log`, `git diff --stat` (`--stat` before `--`), and `git diff -U3` over the full card commits.
2. **Stage 1 — Spec Compliance:**
   - Confirm every required interface, constraint, edge case, and behavior in the brief/spec is implemented and tested.
   - On re-reviews, verify every prior `changes_requested` finding is fixed and covered by a real test.
3. **Stage 2 — Code Quality & Test Integrity:**
   - Verify tests assert real behavior against the unit under test.
   - Verify error handling, modularity, security, wire/DTO compatibility, and boundary constraints.
   - **Trace Compatibility & Callers:** Inspect callers, DTOs, schemas, and consumers of modified symbols across the codebase to confirm cross-file compatibility.
   - **Scope Focus on Re-Reviews:** Restrict new findings on previously approved code to genuine **Critical** or **Important** spec, security, data-loss, financial, or contract bugs.
   - See `code-reviewer.md` in this directory for severity grading (`Critical`, `Important`, `Minor`).

## Verdict (Same Card Only)

- **Approved (0 Critical, 0 Important):** Call `kanban_complete` with the reviewed `HEAD` SHA, whether a `calling-mom` `verified` pass was reused (with SHA/scope) or fresh checks were run, and a concise review summary (plus any non-blocking Minor notes).
- **Changes Required (any spec gap, Critical, or Important issue):** Call `kanban_request_changes` starting with the reviewed `HEAD` SHA, exact `file:line` references, why each finding matters, and concrete required fixes on this same card.

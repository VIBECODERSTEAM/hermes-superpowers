---
name: requesting-code-review
description: Use when performing an independent per-card code review on Hermes Kanban [review] cards
---

# Requesting & Performing Code Review (Hermes Kanban)

Every implementation card carries `[review]` so `calling-mom` routes completion to the independent `reviewer` profile. (`[Final Review]` is an audit-only gate card that runs on the worker profile with a model override and never switches to `reviewer`.)

## Context & Verification Efficiency

1. **Scoped Context & Compact Diffs:** Use the card brief, prior comments, and handoff summary already in the initial prompt. Call `kanban_show(task_id=...)` only to inspect another card. Read only cited line ranges of large Spec or Plan files. Run `git diff --stat` (`--stat` before `--`) first, then inspect changed hunks with `git diff -U3`.
2. **Reuse Verified Checks:**
   - When `calling-mom` stamped a fresh **`verified`** pass on the exact clean `HEAD`, accept that pass and inspect test assertions directly; run fast targeted checks (`git diff --check` or a focused test) only if an assertion looks weak or the checkout changed.
   - Run the full verification suite on **`[Final Review]`** or whenever `verify:` is missing, stale, or skipped.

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

- **Approved (0 Critical, 0 Important):** Call `kanban_complete` with the reviewed `HEAD` SHA and a concise verification summary (plus any non-blocking Minor notes).
- **Changes Required (any spec gap, Critical, or Important issue):** Call `kanban_request_changes` starting with the reviewed `HEAD` SHA, exact `file:line` references, why each finding matters, and concrete required fixes on this same card.

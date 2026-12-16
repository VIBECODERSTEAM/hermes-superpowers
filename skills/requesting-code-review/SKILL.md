---
name: requesting-code-review
description: Use when performing an independent per-card code review or Final Whole-Branch Review on Hermes Kanban [review] cards
---

# Requesting & Performing Code Review (Hermes Kanban)

Every implementation card and the Final Whole-Branch Review card carry `[review]` so `calling-mom` routes completion to the independent `reviewer` profile.

## Context & Verification Efficiency

1. **Avoid Duplicate Card Reads & Unbounded Diffs:** The current card's brief, prior comments, and handoff summary are already in the initial prompt — do not call `kanban_show` for the current card unless checking fresh state (use `kanban_show(task_id=...)` only for another card). Read only cited line ranges of large Spec/Plan files. Run `git diff --stat <prev_sha>..HEAD` (`--stat` before `--`) first, then inspect changed hunks with `-U3`; avoid `--function-context` on large files.
2. **Avoid Redundant Full `verify:` Re-Runs:**
   - When `calling-mom` has already stamped a fresh **`verified`** pass on the exact current `HEAD` commit (with clean `git status`), do **not** re-run the entire `verify:` suite just to confirm green — inspect the diff and test assertions directly, and run only fast targeted checks (`git diff --check` or a focused test) if a test looks mocked/weak or the checkout changed.
   - Always run the full verification suite on **`[Final Review]`** or whenever `verify:` is missing, stale, or skipped.

## Initial Review vs. Incremental Re-Review

### Initial Review (First Review on a Card, or `[Final Review]`)
Run the full Two-Stage independent review over the card's commits (`<base>..HEAD` for Final Whole-Branch Review):
1. **Inspect Real Code & Tests in `HERMES_KANBAN_WORKSPACE`:**
   - Run `git log` and `git diff` over the card's commits, and recall relevant project conventions from Mnemosyne if available.
2. **Stage 1 — Spec Compliance:**
   - Did the implementer deliver every required interface, constraint, edge case, and behavior in the brief/spec?
   - Are there silent scope cuts, stubbed behaviors, or unverified claims?
3. **Stage 2 — Code Quality & Test Integrity:**
   - Are tests genuine (asserting real behavior, not mocking out the unit under test)?
   - Are error handling, modularity, security, wire/DTO compatibility, and boundary constraints respected?
   - See `code-reviewer.md` in this directory for severity grading (`Critical`, `Important`, `Minor`).

### Re-Review (Card Already Has a Prior `changes_requested` Comment Citing `<prev_sha>`)
Keep re-reviews focused, fast, and compatibility-safe:
1. **Start From the Fix Diff:** Run `git diff <prev_sha>..HEAD` first rather than re-reading the entire card diff or untouched files that already passed Review #1.
2. **Verify Prior Findings:** Confirm every prior Critical/Important finding is fixed and covered by a real test.
3. **Trace Compatibility & Callers:** For any symbol, DTO, schema, or contract modified in `<prev_sha>..HEAD`, inspect its callers and consumers across the codebase to confirm cross-file compatibility and zero regressions.
4. **Anti-Churn Rule:** Do **not** reopen minor/style/scope nits on untouched code that already passed Review #1. Only raise a new finding on untouched code if it is a genuine **Critical** bug (security, data loss, or financial/correctness corruption).

## Verdict (Same Card Only)

- **Approved (0 Critical, 0 Important):** Call `kanban_complete` with the reviewed `HEAD` SHA and a concise verification summary (plus any non-blocking Minor notes).
- **Changes Required (any spec gap, Critical, or Important issue):** Call `kanban_request_changes` starting with the reviewed `HEAD` SHA (so the next re-review can diff `<prev_sha>..HEAD`), exact `file:line` references, why each finding matters, and concrete required fixes. Do **not** create extra cards; Hermes returns your findings directly to the implementer on this same card (and escalates to Mom takeover automatically if repeated reviews fail).

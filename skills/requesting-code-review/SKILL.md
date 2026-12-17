---
name: requesting-code-review
description: Use when performing an independent per-card code review or Final Whole-Branch Review on Hermes Kanban [review] cards
---

# Requesting & Performing Code Review (Hermes Kanban)

Every implementation card and the Final Whole-Branch Review card carry `[review]` so `calling-mom` routes completion to the independent `reviewer` profile.

## Context & Verification Efficiency

1. **Scoped Context & Compact Diffs:** Use the card brief, prior comments, and handoff summary already in the initial prompt. Call `kanban_show(task_id=...)` only to inspect another card. Read only cited line ranges of large Spec or Plan files. Run `git diff --stat <prev_sha>..HEAD` (`--stat` before `--`) first, then inspect changed hunks with `git diff -U3`.
2. **Reuse Verified Checks:**
   - When `calling-mom` stamped a fresh **`verified`** pass on the exact clean `HEAD`, accept that pass and inspect test assertions directly; run fast targeted checks (`git diff --check` or a focused test) only if an assertion looks weak or the checkout changed.
   - Run the full verification suite on **`[Final Review]`** or whenever `verify:` is missing, stale, or skipped.

## Initial Review vs. Incremental Re-Review

### Initial Review (First Review on a Card, or `[Final Review]`)
Run the full Two-Stage independent review over the card's commits (`<base>..HEAD` for Final Whole-Branch Review):
1. **Inspect Real Code & Tests in `HERMES_KANBAN_WORKSPACE`:**
   - Run `git log`, `git diff --stat`, and `git diff -U3` over the card's commits. Recall relevant project conventions from Mnemosyne when available.
2. **Stage 1 — Spec Compliance:**
   - Confirm every required interface, constraint, edge case, and behavior in the brief/spec is implemented and tested.
3. **Stage 2 — Code Quality & Test Integrity:**
   - Verify tests assert real behavior against the unit under test.
   - Verify error handling, modularity, security, wire/DTO compatibility, and boundary constraints.
   - See `code-reviewer.md` in this directory for severity grading (`Critical`, `Important`, `Minor`).

### Re-Review (Card Already Has a Prior `changes_requested` Comment Citing `<prev_sha>`)
Keep re-reviews focused, fast, and compatibility-safe:
1. **Start From the Fix Diff:** Run `git diff --stat <prev_sha>..HEAD` (`--stat` before `--`) first, then inspect changed hunks with `git diff -U3`.
2. **Verify Prior Findings:** Confirm every prior Critical and Important finding is fixed and covered by a real test.
3. **Trace Compatibility & Callers:** For any symbol, DTO, schema, or contract modified in `<prev_sha>..HEAD`, inspect its callers and consumers across the codebase to confirm cross-file compatibility.
4. **Scope Focus:** Restrict findings on untouched code to genuine **Critical** security, data-loss, or financial-corruption bugs.

## Verdict (Same Card Only)

- **Approved (0 Critical, 0 Important):** Call `kanban_complete` with the reviewed `HEAD` SHA and a concise verification summary (plus any non-blocking Minor notes).
- **Changes Required (any spec gap, Critical, or Important issue):** Call `kanban_request_changes` starting with the reviewed `HEAD` SHA (so the next re-review can diff `<prev_sha>..HEAD`), exact `file:line` references, why each finding matters, and concrete required fixes on this same card.

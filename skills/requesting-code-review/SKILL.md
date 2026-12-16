---
name: requesting-code-review
description: Use when performing an independent per-card code review or Final Whole-Branch Review on Hermes Kanban [review] cards
---

# Requesting & Performing Code Review (Hermes Kanban)

Every implementation card and the Final Whole-Branch Review card carry `[review]` so `calling-mom` routes completion to the independent `reviewer` profile.

## Two-Stage Independent Review Checklist

When reviewing a Kanban card (or Final Whole-Branch Review):
1. **Read Card Context (`kanban_show`):** Read the task brief, Spec link (binding authority), Plan link, prior comments/advice, and the implementer's completion summary.
2. **Inspect Real Code & Tests in `HERMES_KANBAN_WORKSPACE`:**
   - Run `git log` and `git diff` over the card's commits (or `<base>..HEAD` for Final Whole-Branch Review).
   - Recall relevant project conventions from Mnemosyne if available.
3. **Stage 1 — Spec Compliance:**
   - Did the implementer deliver every required interface, constraint, edge case, and behavior in the brief/spec?
   - Are there silent scope cuts, stubbed behaviors, or unverified claims?
4. **Stage 2 — Code Quality & Test Integrity:**
   - Are tests genuine (asserting real behavior, not mocking out the unit under test)?
   - Are error handling, modularity, security, and boundary constraints respected?
   - See `code-reviewer.md` in this directory for severity grading (`Critical`, `Important`, `Minor`).

## Verdict (Same Card Only)

- **Approved (0 Critical, 0 Important):** Call `kanban_complete` with a concise summary of what you verified (and any non-blocking Minor notes).
- **Changes Required (any spec gap, Critical, or Important issue):** Call `kanban_request_changes` with exact `file:line` references, why each finding matters, and concrete required fixes. Do **not** create extra cards; Hermes returns your findings directly to the implementer on this same card (and escalates to Mom takeover automatically if repeated reviews fail).

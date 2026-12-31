---
name: receiving-code-review
description: Use when addressing reviewer changes_requested feedback, Mom second-opinion advice, or Olymp guidance on a Hermes Kanban card
---

# Receiving Code Review (Hermes Kanban)

Verify every reviewer finding and advisory note against the codebase and Design Spec before editing.

## Mandatory Steps on a Returned Card

1. **Read Full Card History (`kanban_show`):** Review the `changes_requested` findings, any `[superpowers/review-escalation]` note, and any `[architecture/second_opinion]` or Olymp guidance already in the prompt (call `kanban_show` when full card history is needed or when inspecting another card).
2. **Verify Each Finding in Code:**
   - Inspect every cited `file:line` directly in `HERMES_KANBAN_WORKSPACE`.
   - Confirm whether each Critical or Important finding identifies a real defect, spec gap, or missing test.
3. **Fix with Strict TDD:**
   - For each valid finding, write or update a failing test reproducing the defect (`RED`), implement the minimal fix (`GREEN`), and run targeted tests on the modified modules.
   - When `calling-mom` verify gate is disabled/absent or the card lacks a `verify:` line, run the card's full verification command once fresh before handoff; when `calling-mom` verify gate is active on a card with `verify:`, commit after targeted tests pass so `calling-mom` runs `verify:` once.
   - If a finding contradicts the Design Spec (binding authority) or is technically incorrect, post your code/spec evidence in `kanban_comment`.
4. **Escalate Structural Blockers:**
   - When running on Mom after repeated review rejections and facing an architectural conflict, call `second_opinion` before editing or blocking.
   - When a user decision is genuinely required, call `kanban_block(kind="needs_input")` with a concise question and options.
5. **Resubmit on the Same Card:** Commit fixes cleanly in `HERMES_KANBAN_WORKSPACE` and call `kanban_complete` with commit SHAs and test evidence. Keep all retries on the existing card.

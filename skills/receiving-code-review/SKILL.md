---
name: receiving-code-review
description: Use when addressing reviewer changes_requested feedback, Mom second-opinion advice, or Olymp guidance on a Hermes Kanban card
---

# Receiving Code Review (Hermes Kanban)

Respond to reviewer findings and Mom/Olymp advisory comments with technical rigor, not performative agreement.

## Mandatory Steps on a Returned Card

1. **Read Full Card History (`kanban_show`):** Read the reviewer's `changes_requested` findings, any `[superpowers/mom-advice]` comment (after rejection #1), any `[superpowers/review-escalation]` note (after rejection #2), and any `[architecture/second_opinion]` / Olymp advice.
2. **Verify Before Editing:**
   - Check every cited `file:line` directly in `HERMES_KANBAN_WORKSPACE`.
   - Confirm whether each Critical/Important finding reflects a real bug, spec gap, or missing test.
3. **Fix with Strict TDD:**
   - For each valid finding, write or update a failing test reproducing the issue (`RED`), implement the minimal fix (`GREEN`), and run the card's full `verify:` test command.
   - If a finding conflicts with the Design Spec (binding authority) or is technically incorrect, explain your evidence clearly in a `kanban_comment` citing the spec/code.
4. **When Stuck After Escalation:**
   - If you are running on Mom after a failed review and still hit a structural or architectural wall, call `calling-mom`'s native `second_opinion` tool (preserving Olymp's advisory gate) before editing or giving up.
   - If a human decision is genuinely required, call `kanban_block(kind="needs_input")` with a concise question.
5. **Resubmit on the Same Card:** Commit your fixes cleanly and call `kanban_complete` with the commit hashes and verification output — never create a new card for retries.

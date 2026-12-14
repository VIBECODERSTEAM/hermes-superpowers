---
name: executing-plans
description: Use when executing an implementation plan inline in the current Hermes chat session instead of publishing cards to Hermes Kanban
---

# Executing Plans (Hermes Inline Fallback)

Execute an approved implementation plan task-by-task directly in your current Hermes chat session when your human partner explicitly chooses inline execution instead of `superpowers:kanban-driven-development`.

## Setup

1. Ensure work happens on a dedicated branch or worktree (`superpowers:using-git-worktrees`) — never commit plan tasks directly to `main`/`master` without explicit consent.
2. Load `skill_view("superpowers:test-driven-development")` and `skill_view("superpowers:verification-before-completion")` before Task 1.
3. Recall relevant project conventions from Mnemosyne if available.
4. Keep a concise progress ledger file (e.g. `.superpowers/progress.md`, git-ignored) so progress and rulings survive context compaction.

## Per-Task Loop

Execute tasks sequentially without pausing for routine check-ins:
1. Read the task's Files, Interfaces, and Steps carefully.
2. Follow strict TDD (`RED -> watch fail -> minimal GREEN -> watch pass -> full suite green`).
3. If a test fails due to code, use `superpowers:systematic-debugging`. If a plan step contradicts the spec, rule against the spec (binding authority) and record the ruling in the ledger.
4. Commit cleanly and log completion in the ledger.

## Final Review & Branch Finishing

1. Run the full test suite and inspect `git diff <base>..HEAD` against the spec and Review Focus (using `superpowers:requesting-code-review`, dispatching a fresh reviewer via `delegate_task` on your strongest configured `advanced-delegation` route if available).
2. Fix any Critical/Important findings via TDD in one pass; report deferred Minors and all Rulings transparently.
3. Store any durable architectural lessons in Mnemosyne (never routine execution logs).
4. Invoke `skill_view("superpowers:finishing-a-development-branch")` — never merge, push, open a PR, or delete the worktree without your human partner's explicit choice.

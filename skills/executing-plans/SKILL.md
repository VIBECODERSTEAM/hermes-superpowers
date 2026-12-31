---
name: executing-plans
description: Use when executing an implementation plan inline in the current Hermes chat session instead of publishing cards to Hermes Kanban
---

# Executing Plans (Hermes Inline Fallback)

Execute an approved implementation plan task-by-task in the current Hermes chat session when the user explicitly selects inline execution instead of `superpowers:kanban-driven-development`.

## Setup

1. Isolate work on a dedicated branch or worktree (`superpowers:using-git-worktrees`); commit directly to `main`/`master` only with explicit user consent.
2. Load `skill_view("superpowers:test-driven-development")` and `skill_view("superpowers:verification-before-completion")` before Task 1.
3. Maintain a concise git-ignored progress ledger (for example `.superpowers/progress.md`) so completed tasks and rulings survive context compaction.

## Per-Task Loop

Execute tasks sequentially without pausing for routine check-ins:
1. Read the task's Files, Interfaces, and Steps.
2. Apply TDD (`RED -> confirm fail -> minimal GREEN -> confirm pass -> targeted module suite green`).
3. On code failures, load `superpowers:systematic-debugging`. When a plan step conflicts with the Design Spec (binding authority), follow the spec and record the ruling in the progress ledger.
4. Commit cleanly and update the progress ledger.

## Final Review and Branch Finishing

1. Run the full repository test suite and audit `git diff <base>..HEAD` against the Design Spec and Review Focus (`superpowers:requesting-code-review`, dispatching a read-only `delegate_task` reviewer when available).
2. Resolve all Critical and Important findings via TDD in one pass and report any deferred Minor notes and rulings.
3. Invoke `skill_view("superpowers:finishing-a-development-branch")`.
4. Never merge, push, open a PR, or delete the worktree without explicit user confirmation.

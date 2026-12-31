---
name: kanban-driven-development
description: Use when executing an approved implementation plan on Hermes Kanban with strictly sequential shared-worktree cards, independent per-card review, Calling Mom escalation, and human branch finishing
---

# Kanban-Driven Development (Hermes-Native)

Execute an approved Superpowers plan through **Hermes Kanban** and **`calling-mom`**, preserving TDD, independent per-card review, single-card retry/escalation history, and a user-controlled branch integration gate.

## Phase 1: Prepare the Single Shared Git Worktree

1. Invoke `skill_view("superpowers:using-git-worktrees")` to create or verify one dedicated git worktree and feature branch for the entire plan (for example `<repo>/.worktrees/<plan-slug>` on branch `feat/<plan-slug>`).
2. Confirm a distinct independent `reviewer` profile is configured (`calling_mom.review.reviewer`, different from the worker `assignee`).
3. Keep all implementation cards in `workspace_mode="shared"` (`dir:<worktree_path>`) so tasks run sequentially on the shared branch with zero git index contention.

## Phase 2: Publish the Deterministic Plan DAG

Call `superpowers_publish_plan` with:
- `plan_title`, `plan_path`, `spec_path`, optional `idea_path`, optional `design_ui_path`
- `worktree_path`: absolute path to the shared git worktree
- `assignee`: regular worker profile name (distinct from `reviewer`)
- `full_test_command`: full repository test suite command for Final Whole-Branch Review
- `brainstorm_task_id`: ID of the open milestone card (marks it `done` with plan links automatically)
- `tasks`: ordered task list (`key`, `title`, `brief`, `verify_command`, optional `depends_on`, optional `critical`). Write each new `brief` in concise **ASD-STE100** Simplified Technical English (short active sentences, exact files/interfaces/tests, line-range refs to `PLAN.MD`/`DESIGN.MD`, zero repeated global boilerplate).

`superpowers_publish_plan` creates:
1. **`Task 1 -> Task 2 -> ... -> Task N`** (`[review]`, `created_by="user"`, `workspace="dir:<worktree>"`, `verify: <cmd>`).
2. **`[Final Review]`** (`[crit]`, parent = last task; audit-only card running full `verify:` on the worker profile with Mom model override, bypassing `reviewer`).
3. **`[Decision] [human] [local-only]`** (unassigned, `blocked` with `needs_input`, parent = Final Review; waits for explicit user choice).

## Phase 3: Single-Card Execution and Escalation Lifecycle

Keep all retries and review rounds on the existing card (create new cards only for new planned work or remediation after a locked `[Final Review]`):

1. **Base Worker Attempt:** The worker implements via TDD (`test-driven-development`), commits to the shared worktree, and calls `kanban_complete`. `calling-mom` runs `verify:` once and routes `[review]` to `reviewer`. When `calling-mom` stamps `verified` for the same unchanged commit and `verify:` scope, `reviewer` relies on that pass while auditing the diff, spec, callers, and test assertions.
2. **Initial Rejections (`changes_requested` below threshold):** Reviewer `file:line` findings return directly to the base worker on the same card (`calling-mom` mid-run advisor remains active).
3. **Automatic Mom Escalation:** Once rejected reviews reach `worker_review_failures_before_mom`, Superpowers pins `model_override` to Mom on the same card at zero token cost while preserving card history and prompt-cache prefixes.
4. **Failures Under Mom:** `calling-mom` advisory and Olymp `second_opinion` remain active. Once rejections under Mom reach `mom_failures_after_advice_before_human`, Superpowers parks the card in `blocked (needs_input)` for user input.
5. **Explicit User Reset:** Routine comments preserve failure counters. Only an explicit user resume (`unblock` or `/retry` / `[retry]` / `[reset]` / `[you via calling-mom]`) resets failure counters while keeping full card history.
6. **Audit-Only `[Final Review]` Blocking and Remediation:** `[Final Review]` runs on the worker profile under Mom override and stays off `reviewer`. When blockers remain, write a plain summary of the defects and concrete solution options on the card (omitting any "leave blocked" option) and call `kanban_block(kind="needs_input")`. A blocked `[Final Review]` card stays permanently locked as audit evidence; remediate with child fix cards followed by a new `[Final Review]` card.

## Phase 4: Monitor and Hand Off to Branch Finishing

1. Query `superpowers_plan_status(plan_slug=...)` to check card progress and `ready_for_decision`.
2. After `[Final Review]` reaches `done` and `[Decision]` is ready, invoke `skill_view("superpowers:finishing-a-development-branch")` in chat to present the 4 explicit integration options and close `[Decision]` after the user chooses.
3. Never auto-merge, auto-push, open a PR, or delete the worktree without explicit user confirmation.

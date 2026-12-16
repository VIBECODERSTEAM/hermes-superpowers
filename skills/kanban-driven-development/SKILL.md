---
name: kanban-driven-development
description: Use when executing an approved implementation plan on Hermes Kanban with strictly sequential shared-worktree cards, independent per-card review, Calling Mom escalation, and human branch finishing
---

# Kanban-Driven Development (Hermes-Native)

Execute an approved Superpowers plan natively through **Hermes Kanban** and **`calling-mom`**, preserving strict TDD, independent code review on every card, single-card retry/escalation history, and a human-controlled branch finishing gate.

## Phase 1: Prepare the Single Shared Git Worktree

1. Invoke `skill_view("superpowers:using-git-worktrees")` to create (or verify) **one dedicated git worktree and feature branch** for this entire plan (e.g., `<repo>/.worktrees/<plan-slug>` on branch `feat/<plan-slug>`).
2. Confirm a distinct independent `reviewer` profile exists (`calling_mom.review.reviewer`, different from the worker `assignee`).
3. Keep all implementation cards in `workspace_mode="shared"` (`dir:<worktree_path>`) so tasks execute strictly sequentially on the shared branch with zero git index races. (Isolated per-card parallel worktrees are deferred in v1 until a branch-integration stage exists.)

## Phase 2: Publish the Deterministic Plan DAG

Call `superpowers_publish_plan` with:
- `plan_title`, `plan_path`, `spec_path`, optional `idea_path`
- `worktree_path`: absolute path to the shared git worktree
- `assignee`: regular worker profile name (distinct from `reviewer`)
- `full_test_command`: full test suite command for Final Whole-Branch Review
- `brainstorm_task_id`: ID of the special Brainstorming card (auto-completes it to `done` with plan links if still open)
- `tasks`: ordered task list (`key`, `title`, `brief`, `verify_command`, optional `depends_on`, optional `critical`). Write each new `brief` in concise **ASD-STE100** Simplified Technical English (short active sentences, exact files/interfaces/tests, line-range refs to `PLAN.MD`/`DESIGN.MD`, no repeated global boilerplate).

`superpowers_publish_plan` deterministically creates:
1. **`Task 1 -> Task 2 -> ... -> Task N`** (`[review]`, `created_by="user"`, `workspace="dir:<worktree>"`, `verify: <cmd>`).
2. **`[Final Review]`** (`[crit] [review]`, parent = last task, runs full suite `verify:` and routes to independent `reviewer` profile).
3. **`[Decision] [human] [local-only]`** (unassigned, `blocked` with `needs_input`, parent = Final Review — pauses visibly for human choice).

## Phase 3: How Cards Execute & Escalate (All Inside One Card)

Every implementation card stays on the **same card** through all retries and reviews — never create extra retry/fix cards:
1. **Attempt 1 (Regular Worker):** Implements via TDD (`test-driven-development`), commits to the shared worktree, calls `kanban_complete` -> `calling-mom` runs `verify:` and routes `[review]` to the independent `reviewer` profile.
2. **1st Failed Review (`changes_requested` #1):** The independent reviewer's `file:line` findings return directly to the Worker for Attempt 2 on the same card (no redundant Superpowers Mom summary call; `calling-mom`'s mid-run advisor remains available during worker execution).
3. **2nd Failed Review (`changes_requested` #2):** Superpowers upgrades the existing card's `model_override` to **Mom-grade** for Attempt 3+, preserving prompt-cache prefixes and full card history.
4. **Subsequent Failures Under Mom:** `calling-mom`'s native advisory & **Olymp** mechanisms remain 100% preserved — Mom is nudged to consult native `second_opinion` (which runs `calling-mom`'s `_GATE` and Olymp caps) before the card is ever parked for human input.
5. **Explicit Human Resume Reset:** Routine human questions/comments never erase escalation progress. Only an explicit human resume/retry (manual unblock or `/retry` / `[retry]` / `[reset]` / `[you via calling-mom]`) resets failure counters while preserving 100% of card comments and advice.

## Phase 4: Monitor & Hand Off to Branch Finishing

- Use `superpowers_plan_status(plan_slug=...)` to check card progress and whether `ready_for_decision` is `true`.
- When `[Final Review]` reaches `done` and `[Decision]` is ready:
  - Do **NOT** auto-merge, auto-push, open a PR, or delete the worktree.
  - Record any durable, high-signal architectural lessons from the run in Mnemosyne (never routine execution chatter).
  - Invoke `skill_view("superpowers:finishing-a-development-branch")` in chat to present the 4 explicit choices to your human partner and complete the `[Decision]` card once they decide.

---
name: finishing-a-development-branch
description: Use ONLY after implementation and independent Final Whole-Branch Review are complete and the user is ready to choose how to integrate the branch
---

# Finishing a Development Branch (Hermes User Decision Gate)

Guide explicit user integration of a completed plan branch after the Final Whole-Branch Review card reaches `done` and the `[Decision] [human] [local-only]` card is ready.

<HARD-GATE>
NEVER merge, push, open a Pull Request, or delete a git worktree or branch without explicit user choice and confirmation.
</HARD-GATE>

## Step 1: Verify Clean State

In the plan's shared git worktree:
1. Confirm the full test suite passes (`exit 0`) and `git status` is clean.
2. Confirm the `[Final Review]` card is `done` (`superpowers_plan_status`).

## Step 2: Present the Four Integration Options

Present these exact four options to the user in Hermes chat:
1. **Merge locally into the base branch** (`git merge`, rerun tests on the base branch, then remove the worktree).
2. **Push and open a Pull Request** (`git push -u origin <branch>` and `gh pr create` with summary and test plan).
3. **Keep the branch and worktree as-is** for later handling.
4. **Discard this work** (require the user to type exact confirmation `"discard"` before deleting the branch or worktree).

## Step 3: Execute Approved Option and Close Decision Card

1. Execute ONLY the option the user explicitly chose.
2. Mark the `[Decision]` Kanban card **`done`** with a summary of the completed action.

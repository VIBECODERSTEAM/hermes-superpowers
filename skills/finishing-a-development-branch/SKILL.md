---
name: finishing-a-development-branch
description: Use ONLY after implementation and independent Final Whole-Branch Review are complete and the human partner is ready to choose how to integrate the branch
---

# Finishing a Development Branch (Hermes Human Decision Gate)

Guide explicit human integration of a completed plan branch after the Final Whole-Branch Review card reaches `done` and the `[Decision] [human] [local-only]` card is ready.

<HARD-GATE>
NEVER merge, push, open a Pull Request, or delete a git worktree/branch automatically without explicit human choice and confirmation.
</HARD-GATE>

## Step 1: Verify Clean State

In the plan's shared git worktree:
1. Confirm the full test suite passes (`exit 0`) and `git status` is clean.
2. Confirm Final Whole-Branch Review card is `done` (`superpowers_plan_status`).

## Step 2: Present the 4 Explicit Choices

Present exactly these 4 options to your human partner in Hermes chat:
1. **Merge back to base branch locally** (`git merge` + re-run tests on base branch + clean up worktree)
2. **Push and create a Pull Request** (`git push -u origin <branch>` + `gh pr create` with summary & test plan)
3. **Keep the branch and worktree as-is** (handle later)
4. **Discard this work** (requires typing exact confirmation `"discard"` before deleting branch/worktree)

## Step 3: Execute Approved Choice & Close Decision Card

1. Execute ONLY the option your human partner explicitly chose.
2. Store any durable, high-signal project lessons or architectural rulings in Mnemosyne (never routine execution chatter).
3. Mark the `[Decision]` Kanban card **`done`** with a summary of the chosen action so the Kanban board reflects complete closure.

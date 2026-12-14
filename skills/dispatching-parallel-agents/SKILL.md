---
name: dispatching-parallel-agents
description: Use ONLY in interactive Hermes chat for 2+ independent read-only research, codebase exploration, or spec validation tasks via delegate_task and advanced-delegation
---

# Dispatching Parallel Agents (Interactive Chat Only)

Use `delegate_task` in **interactive Hermes chat** when you have 2+ independent read-only investigations (codebase recon, documentation lookup, log inspection, or spec checks) that do not share mutable files.

## Boundaries on Hermes

- **Interactive Chat Only:** NEVER use `delegate_task` inside a Kanban worker (`HERMES_KANBAN_TASK` set) to bypass Kanban supervision, Calling Mom, or independent `[review]`.
- **Use `advanced-delegation` Routes When Configured:** Pick named model routes (`option`) or profile routes (`profile`) when `advanced-delegation` is active (e.g., `fast` for quick file lookups, `deep` for architectural analysis).
- **For Plan Implementation:** Always use `superpowers:kanban-driven-development` (strictly sequential shared-worktree Kanban cards) rather than parallel subagents writing to the same workspace.

## Prompt Craft

Give each delegated task:
1. Exact scope (files/questions to investigate).
2. Explicit constraints ("read-only; do not modify files").
3. Concrete return format (concise findings with exact paths and line numbers).

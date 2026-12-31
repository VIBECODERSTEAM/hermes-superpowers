---
name: dispatching-parallel-agents
description: Use ONLY in interactive Hermes chat for 2+ independent read-only research, codebase exploration, or spec validation tasks via delegate_task
---

# Dispatching Parallel Agents (Interactive Chat Only)

Use `delegate_task` in interactive Hermes chat for two or more independent read-only investigations (codebase recon, documentation lookup, log inspection, or spec checks) that do not share mutable files.

## Boundaries on Hermes

- **Interactive Chat Only:** Never invoke `delegate_task` inside a Kanban worker (`HERMES_KANBAN_TASK` set) to bypass Kanban supervision, `calling-mom`, or independent `[review]`.
- **Plan Implementation:** Route multi-task code changes through `superpowers:kanban-driven-development` (sequential shared-worktree cards) rather than parallel subagents writing to one workspace.

## Delegation Prompt Structure

Provide each delegated task with:
1. **Exact scope:** Specific files or questions to investigate.
2. **Read-only constraint:** Explicit instruction to inspect only and leave files unmodified.
3. **Return format:** Concise findings citing exact file paths and line numbers.

---
name: using-superpowers
description: Use when starting any Hermes session - establishes how to find and invoke Superpowers skills, coordinate interactive milestone cards, Kanban execution, Calling Mom, and Mnemosyne
---

<SUBAGENT-STOP>
If you were dispatched as a `delegate_task` subagent to execute a specific task, ignore this skill.
</SUBAGENT-STOP>

<EXTREMELY-IMPORTANT>
If there is even a 1% chance a skill applies to what you are doing, you MUST invoke it before replying or acting.
</EXTREMELY-IMPORTANT>

## The Rule

1. **Invoke relevant skills BEFORE any response or action** — including clarifying questions, exploring files, or checking git status.
2. **Process skills come first:**
   - New feature, redesign, or creative work -> `superpowers:brainstorming` first (ALWAYS in the current Hermes chat session — never ask where design or planning should live).
   - Bug, test failure, or unexpected behavior -> `superpowers:systematic-debugging`.
   - Approved design spec -> `superpowers:writing-plans` (in chat, tracked by a `[planning] [human] [local-only]` milestone card) -> `superpowers:kanban-driven-development` (Hermes Kanban + Calling Mom) or `superpowers:executing-plans` (explicit inline fallback).
3. Announce `"Using superpowers:<skill> to <purpose>"` and follow the skill faithfully.

## Hermes Ecosystem Integration

- **Project Board & Per-Stage Chat Milestone Cards:** Before asking project questions, ensure a project Kanban board exists (auto-created with the project name if missing) and an active `[brainstorming] [human] [local-only]` card exists (`superpowers_brainstorm_card`). Interactive stages (brainstorming, design & planning, final decision) ALWAYS run in chat with protected milestone cards linking to `.superpowers/attachments/` (`IDEA.MD` for brainstorming; both `DESIGN.MD` and `PLAN.MD` on the single `[planning]` card) — workers and `calling-mom` never process them.
- **Session Refresh (`superpowers:refresh-session`):** Move Brainstorming -> Planning into a fresh window (optionally with a stronger model) or refresh a long polishing chat via `/refresh-session` (`superpowers_session_handoff`), writing a timestamped `.superpowers/handoffs/HANDOFF-*.md` and locking the old session. Use `superpowers:refresh-session resume` to choose and reload any handoff manually.
- **Mnemosyne (Continuous, High-Signal Only):** When Mnemosyne memory tools are active, recall relevant architectural decisions, project conventions, and past lessons whenever useful. Store ONLY durable knowledge (approved architectural rulings, conventions, non-obvious root causes) — never routine task progress or execution logs (which live in Kanban card comments).
- **Human Branch Finishing Gate:** Never merge, push, open a PR, or delete a worktree automatically after Final Whole-Branch Review; wait for the human's explicit choice via `superpowers:finishing-a-development-branch`.

## Platform Reference

Hermes tool mapping lives in `references/hermes-tools.md` (already included in your session bootstrap). Project and profile instructions (and direct user requests) take precedence over skills.

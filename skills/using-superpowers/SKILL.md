---
name: using-superpowers
description: Use when starting any Hermes session - establishes how to find and invoke Superpowers skills, coordinate interactive brainstorming cards, Kanban execution, Calling Mom, Mnemosyne, and Advanced Delegation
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
   - New feature, redesign, or creative work -> `superpowers:brainstorming` first (in regular Hermes chat, tracked by a protected Brainstorming Kanban card linked to `IDEA.MD`).
   - Bug, test failure, or unexpected behavior -> `superpowers:systematic-debugging`.
   - Approved design spec -> `superpowers:writing-plans` -> `superpowers:kanban-driven-development` (Hermes Kanban + Calling Mom) or `superpowers:executing-plans` (explicit inline fallback).
3. Announce `"Using superpowers:<skill> to <purpose>"` and follow the skill faithfully.

## Hermes Ecosystem Integration

- **Kanban & Calling Mom:** Interactive brainstorming runs in chat with a protected `[brainstorming] [human] [local-only]` card (`superpowers_brainstorm_card`). Approved plans publish strictly sequential `[review]` cards on one shared git worktree (`superpowers_publish_plan`), preserving all Calling Mom advisory, verification (`verify:`), and Olymp mechanisms.
- **Mnemosyne (Continuous, High-Signal Only):** When Mnemosyne memory tools are active, recall relevant architectural decisions, project conventions, and past lessons whenever useful. Store ONLY durable knowledge (approved architectural rulings, conventions, non-obvious root causes) — never routine task progress or execution logs (which live in Kanban card comments).
- **Advanced Delegation (Interactive Chat Only):** Use `delegate_task` (with configured `model_map` or `profile_routes`) only for interactive research, parallel recon, and spec `builder-check` — never inside Kanban workers.
- **Human Branch Finishing Gate:** Never merge, push, open a PR, or delete a worktree automatically after Final Whole-Branch Review; wait for the human's explicit choice via `superpowers:finishing-a-development-branch`.

## Platform Reference

Hermes tool mapping lives in `references/hermes-tools.md` (already included in your session bootstrap). User instructions (`AGENTS.md`, `~/.hermes/SOUL.md`, direct user requests) take precedence over skills.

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
   - New feature, redesign, or creative work -> `superpowers:brainstorming` first (ALWAYS in the current Hermes chat session — never ask where design or planning should live).
   - Bug, test failure, or unexpected behavior -> `superpowers:systematic-debugging`.
   - Approved design spec -> `superpowers:writing-plans` (in chat, tracked by a `[planning] [human] [local-only]` milestone card) -> `superpowers:kanban-driven-development` (Hermes Kanban + Calling Mom) or `superpowers:executing-plans` (explicit inline fallback).
3. Announce `"Using superpowers:<skill> to <purpose>"` and follow the skill faithfully.

## Hermes Ecosystem Integration

- **Project Board & Per-Stage Chat Milestone Cards:** Before asking project questions, ensure a project Kanban board exists (auto-created with the project name if missing) and an active `[brainstorming] [human] [local-only]` card exists (`superpowers_brainstorm_card`). Interactive stages (brainstorming, planning, final decision) ALWAYS run in chat with protected milestone cards linking to real files (`IDEA.MD`, spec, plan) — workers and `calling-mom` never process them. Completing `[brainstorming]` automatically opens a `[planning]` milestone card; `superpowers_publish_plan` marks `[planning]` `done` and publishes strictly sequential `[review]` cards on one shared git worktree.
- **Mnemosyne (Continuous, High-Signal Only):** When Mnemosyne memory tools are active, recall relevant architectural decisions, project conventions, and past lessons whenever useful. Store ONLY durable knowledge (approved architectural rulings, conventions, non-obvious root causes) — never routine task progress or execution logs (which live in Kanban card comments).
- **Advanced Delegation (Interactive Chat Only):** Use `delegate_task` (with configured `model_map` or `profile_routes`) only for interactive research, parallel recon, and spec `builder-check` — never inside Kanban workers.
- **Human Branch Finishing Gate:** Never merge, push, open a PR, or delete a worktree automatically after Final Whole-Branch Review; wait for the human's explicit choice via `superpowers:finishing-a-development-branch`.

## Platform Reference

Hermes tool mapping lives in `references/hermes-tools.md` (already included in your session bootstrap). Project and profile instructions (and direct user requests) take precedence over skills.

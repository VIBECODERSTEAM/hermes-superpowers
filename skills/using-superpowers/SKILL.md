---
name: using-superpowers
description: Use when starting any Hermes session - establishes how to find and invoke Superpowers skills, coordinate interactive milestone cards, Kanban execution, and Calling Mom
---

<SUBAGENT-STOP>
When dispatched as a `delegate_task` subagent for a specific task, ignore this skill.
</SUBAGENT-STOP>

<EXTREMELY-IMPORTANT>
Invoke every applicable skill via `skill_view("superpowers:<skill>")` before replying or acting.
</EXTREMELY-IMPORTANT>

## Core Routing Rules

1. **Load skills first:** Invoke relevant skills before asking clarifying questions, exploring files, or checking git status.
2. **Select the process skill by stage:**
   - New feature, redesign, or creative work -> `superpowers:brainstorming` (always in the current interactive Hermes chat).
   - Designed projects after brainstorming -> `superpowers:ohmygame-design` (`[ohmygame-design]` card, `IDEA.MD` -> `DESIGN_UI.MD`); approved or skipped `ohmygame-design` -> `superpowers:writing-plans`.
   - Non-designed projects after brainstorming -> `superpowers:writing-plans` (`[planning]` card, `DESIGN.MD` + `PLAN.MD`).
   - Bug, test failure, or unexpected behavior -> `superpowers:systematic-debugging`.
   - Approved plan -> `superpowers:kanban-driven-development` (Hermes Kanban + Calling Mom) or `superpowers:executing-plans` (explicit inline fallback).
3. **Announce and follow:** State `"Using superpowers:<skill> to <purpose>"` and follow the loaded skill.

## Hermes Ecosystem Integration

- **Project Board & Milestone Cards:** Ensure a project Kanban board and an active `[brainstorming] [human] [local-only]` card exist (`superpowers_brainstorm_card`) before asking project questions. Keep interactive stages (`brainstorming` -> `IDEA.MD`, optional `ohmygame-design` -> `DESIGN_UI.MD`, `planning` -> `DESIGN.MD` + `PLAN.MD`, final decision) in chat with protected milestone cards linked to `.superpowers/attachments/`.
- **Session Refresh (`superpowers:refresh-session`):** Move between stages or refresh a long chat via `/refresh-session` (`superpowers_session_handoff`), writing a timestamped `.superpowers/handoffs/HANDOFF-*.md` and locking the closed session. Use `superpowers:refresh-session resume` to select and reload a handoff.
- **Human Integration Gate:** Never merge, push, open a PR, or delete a worktree automatically after Final Whole-Branch Review; wait for explicit user approval via `superpowers:finishing-a-development-branch`.

## Platform Reference

Hermes tool mapping lives in `references/hermes-tools.md` (included in the session bootstrap). Direct user instructions and project/profile rules take precedence over skills.

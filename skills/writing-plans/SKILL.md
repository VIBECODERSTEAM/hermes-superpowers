---
name: writing-plans
description: Use when you have an approved design spec for a multi-step task, before touching code or publishing Kanban cards
---

# Writing Plans (Hermes-Native)

Write bite-sized, unambiguous implementation plans interactively in the current Hermes chat session (tracked by a protected `[planning] [human] [local-only]` milestone card — never dispatched to workers or `calling-mom`), ready for Hermes Kanban execution (`superpowers:kanban-driven-development`) with strict TDD, `calling-mom` verification (`verify:`), and independent per-card `[review]`.

**Announce at start:** "I'm using `superpowers:writing-plans` to create the implementation plan."

**Milestone card & attachments:** Reuse the single `[planning] [human] [local-only]` card opened when `[brainstorming]` or `[ohmygame-design]` completed/skipped (or create one via `superpowers_brainstorm_card(action="start", stage="planning", topic=...)`). Planning accepts `IDEA.MD` plus optional approved `DESIGN_UI.MD` (or `ohmygame-design` skip reason) and optional Option D migration metadata (`old_project_dir`, `migration_mode`, `old_project_retired`), and produces/maintains two separate linked attachment files under `<project>/.superpowers/attachments/`:
- **Design Spec & Q/A (gameplay, rules, software architecture):** `<project>/.superpowers/attachments/DESIGN.MD`
- **Implementation Plan & Q/A (referencing `DESIGN_UI.MD` for UI tasks when approved):** `<project>/.superpowers/attachments/PLAN.MD`
- **Graphical Design Reference (optional, when approved in `ohmygame-design`):** `<project>/.superpowers/attachments/DESIGN_UI.MD`

Keep `DESIGN.MD` and `PLAN.MD` updated as you refine design and plan details together in chat (user path preferences override).

## Plan Header Template

```markdown
# [Feature Name] Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use `superpowers:kanban-driven-development` (recommended on Hermes Kanban) or `superpowers:executing-plans` (explicit inline fallback). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** [One sentence]
**Architecture:** [2-3 sentences]
**Tech Stack:** [Languages/tools]
**Spec:** [Path to approved design spec]

## Global Constraints
[Exact project-wide requirements copied verbatim from the spec.]

## Review Focus
[Up to 5 high-risk failure modes or edge cases implied by the spec; pin each with a test in the owning task.]
```

## Task Right-Sizing & Compact Card Writing (ASD-STE100)

Each task becomes **one sequential Kanban implementation card** running inside the plan's shared git worktree (`dir:<worktree_path>`):
- Size each task so it carries its own RED -> GREEN test cycle and merits an independent `[review]` pass.
- Write **new** card briefs in **Simplified Technical English (ASD-STE100)**: use short active-voice sentences, plain technical verbs, and zero filler prose.
- Keep each card small without losing technical precision: include exact **Files**, **Interfaces** (Consumes / Produces signatures), **Tests**, and one explicit **`verify_command`** whose executable is in `calling_mom.verify.allow` (e.g., `pytest tests/test_foo.py -q`, `npm test`, `go test ./...`).
- Cite exact section headings or line ranges in `PLAN.MD` / `DESIGN.MD` instead of pasting multi-kilobyte spec excerpts or repeating global constraints and workflow boilerplate in every card.

## Self-Review Checklist

Before handing off:
1. Every spec requirement maps to a task.
2. Every step lets an implementer write one unambiguous thing (no "TBD" or vague placeholders).
3. Function names, parameters, and return types match across producer and consumer tasks.
4. Every Review Focus item has a covering test.

## Execution Handoff

Link the saved plan and ask your human partner to confirm it and choose the execution mode:
- **Kanban-driven (`superpowers:kanban-driven-development`, Recommended):** Creates one shared git worktree, marks the `[planning]` milestone card `done` (with Spec & Plan links), and publishes strictly sequential `[review]` cards + `[crit] [review]` Final Whole-Branch Review + protected `[Decision]` card via `superpowers_publish_plan` (pass optional `design_ui_path` alongside `spec_path` pointed at `DESIGN.MD` when `DESIGN_UI.MD` was approved), supervised by `calling-mom`.
- **Inline (`superpowers:executing-plans`):** Marks the `[planning]` milestone card `done` and executes sequentially in the current chat session without dispatching Kanban workers.

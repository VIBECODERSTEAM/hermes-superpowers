---
name: writing-plans
description: Use when you have an approved design spec for a multi-step task, before touching code or publishing Kanban cards
---

# Writing Plans (Hermes-Native)

Write unambiguous, task-sized implementation plans interactively in the current Hermes chat session (tracked by a protected `[planning] [human] [local-only]` milestone card) for Hermes Kanban execution (`superpowers:kanban-driven-development`) with TDD, `calling-mom` verification (`verify:`), and independent per-card `[review]`.

**Announce at start:** `"Using superpowers:writing-plans to create the implementation plan."`

## Milestone Card and Stage Attachments

Reuse the `[planning] [human] [local-only]` card created when `[brainstorming]` or `[ohmygame-design]` completed or skipped (or open one via `superpowers_brainstorm_card(action="start", stage="planning", topic=...)`). Read `IDEA.MD`, optional approved `DESIGN_UI.MD` (or `ohmygame-design` skip reason), and optional migration metadata (`old_project_dir`, `migration_mode`, `old_project_retired`). Maintain these linked attachments under `<project>/.superpowers/attachments/` (unless the user specifies another path):
- **Design Spec & Q/A:** `<project>/.superpowers/attachments/DESIGN.MD` (gameplay, domain rules, software architecture).
- **Implementation Plan & Q/A:** `<project>/.superpowers/attachments/PLAN.MD` (referencing `DESIGN_UI.MD` for UI tasks when approved).
- **Graphical Design Reference (optional):** `<project>/.superpowers/attachments/DESIGN_UI.MD`.

Keep `DESIGN.MD` and `PLAN.MD` updated during interactive refinement.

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
- Include exact **Files**, **Interfaces** (Consumes / Produces signatures), **Tests**, and one explicit **`verify_command`** whose executable is listed in `calling_mom.verify.allow` (for example `pytest tests/test_foo.py -q`, `npm test`, `go test ./...`).
- Cite exact section headings or line ranges in `PLAN.MD` / `DESIGN.MD` instead of pasting multi-kilobyte spec excerpts or repeating global constraints and workflow boilerplate in every card.

## Self-Review Checklist

Before presenting the plan:
1. Verify every spec requirement maps to at least one task.
2. Verify every step specifies one unambiguous deliverable with zero TBD placeholders.
3. Verify function names, parameters, and return types match across producer and consumer tasks.
4. Verify every Review Focus item has a covering automated test.

## Execution Handoff

Link the saved plan and ask the user to approve it and choose the execution mode:
- **Kanban-driven (`superpowers:kanban-driven-development`, Recommended):** Creates one shared git worktree, marks `[planning]` `done` with spec/plan links, and publishes sequential `[review]` cards + `[Final Review] [crit]` + protected `[Decision]` card via `superpowers_publish_plan` (passing optional `design_ui_path` alongside `spec_path` pointed at `DESIGN.MD` when `DESIGN_UI.MD` was approved).
- **Inline (`superpowers:executing-plans`):** Marks `[planning]` `done` and executes tasks sequentially inside the current chat session without dispatching Kanban workers.

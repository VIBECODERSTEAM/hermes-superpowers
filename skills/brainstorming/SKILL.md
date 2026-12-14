---
name: brainstorming
description: "Use before any creative work - creating features, building components, adding functionality, modifying behavior, or planning anything new in interactive Hermes chat"
---

# Brainstorming (Hermes-Native)

Find out what your human partner actually wants and why before anything gets built. Brainstorming ALWAYS runs interactively in regular Hermes chat — never inside a background Kanban worker.

## Step 0: Protected Brainstorming Card, `IDEA.MD`, and Mnemosyne Recall

1. **Ensure the Special Brainstorming Card exists:**
   - If `/using-superpowers` already created a protected Brainstorming card in this session, reuse its `task_id` and `idea_path`.
   - Otherwise call `superpowers_brainstorm_card(action="start", topic="<short topic>", project_dir="<project root>", summary="<initial understanding>")`.
   - This creates a `[brainstorming] [human] [local-only]` card (unassigned, `blocked` with `needs_input`) linked to `IDEA.MD` so neither Kanban workers nor `calling-mom` can touch it.
2. **Recall Durable Context from Mnemosyne (if available):**
   - Query Mnemosyne for existing project conventions, architectural rulings, and past lessons relevant to this topic before asking questions.
3. **Codebase Recon (Interactive Chat):**
   - Inspect existing files first. For broad exploration or parallel read-only recon, use `delegate_task` (leveraging `advanced-delegation`'s configured model/profile routes if active). Never ask what the codebase already answers.

## Step 1: Iterative Q&A and Continuous `IDEA.MD` Maintenance

- Echo your understanding of the request and any technical constraints you discovered.
- Ask **one focused question at a time** when the answer changes what gets built; otherwise state your call and reason as a proposal they can correct.
- **Maintain `IDEA.MD` continuously:** After every question and user answer, update `IDEA.MD` with the updated understanding and the new Q/A entry, and periodically call `superpowers_brainstorm_card(action="update", task_id=..., summary=...)` so the Kanban dashboard reflects current progress.
- Play back each major component in 200-300 words and invite corrections.

## Step 2: Lay Out Approaches

Once intent is clear, present 2-3 concrete architectural approaches in a dedicated message with trade-offs and a clear recommendation. Wait for your human partner to pick an approach.

## Step 3: Write the Design Spec & Run `builder-check`

1. Save the design specification to `docs/superpowers/specs/YYYY-MM-DD-<topic>-design.md` (or the user's preferred path) covering: Intent/Why, Goals/Non-Goals/Anti-Goals, Constraints, Approaches Considered, Detailed Design, and What Is Left to the Builder.
2. Dispatch a fresh read-only subagent (`delegate_task`, using an appropriate `advanced-delegation` route if configured) with `builder-check-prompt.md` from this directory to audit the spec for gaps.
3. Resolve minor calls yourself (labeled clearly as builder calls), ask the human only for truly open decisions, update the spec, and present it for explicit approval.
4. **Store High-Signal Decisions in Mnemosyne:** Record concise, durable architectural rulings and constraints settled here (never routine Q&A chatter).

## Step 4: Complete Brainstorming Card & Hand Off to Planning

<HARD-GATE>
Do NOT write production code or publish Kanban execution cards until your human partner approves the design spec.
</HARD-GATE>

Once the design spec is approved:
1. Update the Brainstorming card with the spec link via `superpowers_brainstorm_card(action="update", task_id=..., spec_path=..., summary=...)`.
2. Invoke `skill_view("superpowers:writing-plans")` to write the bite-sized implementation plan.
3. Once the plan is approved, complete the Brainstorming card to **`done`** (`superpowers_brainstorm_card(action="complete", task_id=..., spec_path=..., plan_path=..., summary=...)`) — leaving a complete brainstorming record linked to `IDEA.MD`, the spec, and the plan for human review — and proceed to `superpowers:kanban-driven-development`.

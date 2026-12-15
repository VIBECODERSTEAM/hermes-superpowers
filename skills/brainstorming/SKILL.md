---
name: brainstorming
description: "Use before any creative work - creating features, building components, adding functionality, modifying behavior, or planning anything new in interactive Hermes chat"
---

# Brainstorming (Hermes-Native)

Find out what your human partner actually wants and why before anything gets built. Brainstorming and planning ALWAYS run interactively in the current Hermes chat session — NEVER ask where brainstorming or planning should live, and NEVER move them to autonomous Kanban worker cards.

## Step 0: Project Board, Protected Brainstorming Card, `IDEA.MD`, and Mnemosyne Recall

1. **Ensure Project Board & Protected Brainstorming Card exist:**
   - First check/ensure the Kanban dashboard has a board for this project (auto-created with the project name if missing) and whether an active `[brainstorming]` card already exists.
   - If `using-superpowers` already created or reused the Brainstorming card in this session, reuse its `task_id`, `board`, and `idea_path`.
   - Otherwise call `superpowers_brainstorm_card(action="start", topic="<short topic>", project_dir="<project root>", summary="<initial understanding>")` — it automatically ensures the project board exists and either reuses an active `[brainstorming]` card or creates the first protected `[brainstorming] [human] [local-only]` card (`assignee=None`, `blocked/needs_input`) linked to `IDEA.MD`.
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
1. Complete the Brainstorming card to **`done`** via `superpowers_brainstorm_card(action="complete", task_id=..., spec_path=..., summary=...)` (leaving `plan_path` unset).
   - This marks `[brainstorming]` **`done`** (preserving `IDEA.MD` and Design Spec links for human review) AND automatically creates a new protected **`[planning] [human] [local-only]`** milestone card linked to `[brainstorming]`.
2. Immediately invoke `skill_view("superpowers:writing-plans")` and continue the interactive planning interview right here in chat, updating the `[planning]` card (`planning_task_id`) with the approved plan link.
3. Once the implementation plan is approved, proceed to `superpowers:kanban-driven-development` (`superpowers_publish_plan` marks the `[planning]` milestone card `done` and publishes the sequential worker cards).

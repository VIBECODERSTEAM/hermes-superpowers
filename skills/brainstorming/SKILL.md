---
name: brainstorming
description: "Use before any creative work - creating features, building components, adding functionality, modifying behavior, or planning anything new in interactive Hermes chat"
---

# Brainstorming (Hermes-Native)

Find out what your human partner actually wants and why before anything gets built. Brainstorming and planning ALWAYS run interactively in the current Hermes chat session — NEVER ask where brainstorming or planning should live, and NEVER move them to autonomous Kanban worker cards.

## Step 0: Project Inbox, Workspace & Git Preflight, Project Board, and Recon

1. **Project Inbox Check (`<project>/.superpowers/inbox/`) — Run First:**
   - Ensure `<project>/.superpowers/inbox/` exists (auto-created by `superpowers_brainstorm_card`) and check both `<project>/.superpowers/inbox/` and any files attached directly in this chat.
   - **If `.zip` archive(s) with starter/existing project code are present:** inspect archive entries first (reject path-traversal entries and ask before overwriting existing files in `<project root>`), then safely extract them to populate the local project directory before the git preflight below.
   - **If spec documents, notes, screenshots, or reference files are present (in inbox or attached in chat):** read and analyze all of them before asking questions, and record key references in `IDEA.MD`.
   - **If the inbox was just created / is empty and no files were attached in chat:** show the exact inbox path (`<project>/.superpowers/inbox/`) and ask your human partner whether they want to drop initial docs, mockups, or `.zip` project archives into the inbox (or attach them directly in chat) before starting brainstorming — or proceed immediately in chat.
2. **Workspace & Git Repository Preflight (Required Before Brainstorming):**
   - Superpowers' shared git worktree (`using-git-worktrees`) and Kanban pipeline require a valid git repository with at least one commit.
   - Run a quick non-destructive check in `<project root>`: confirm it is a git repository (`git rev-parse --is-inside-work-tree`), has an existing `HEAD` commit (`git rev-parse --verify HEAD`), and inspect the active branch, `git status --short`, and configured remotes (`git remote -v`).
   - **If already a git repo linked to the expected remote:** note the branch and remote in one line and proceed immediately.
   - **If git is not initialized, has no initial commit, or is missing/mismatched from the user's remote repository:** pause and set it up with your human partner's confirmation first (e.g., initialize repo, attach `origin <url>`, verify `.gitignore` including whether to ignore `.superpowers/`, create baseline commit from any extracted inbox project files). **Never** push, force-push, or overwrite remote history without explicit approval.
3. **Ensure Project Board & Protected Brainstorming Card exist:**
   - Check/ensure the Kanban dashboard has a board for this project (auto-created with the project name if missing) and whether an active `[brainstorming]` card already exists.
   - If `using-superpowers` already created or reused the Brainstorming card in this session, reuse its `task_id`, `board`, `idea_path`, and `inbox_path`.
   - Otherwise call `superpowers_brainstorm_card(action="start", topic="<short topic>", project_dir="<project root>", summary="<initial understanding>")` — it automatically creates `<project>/.superpowers/inbox/`, ensures the project board exists, and reuses or creates the protected `[brainstorming] [human] [local-only]` card (`assignee=None`, `blocked/needs_input`) linked to `<project>/.superpowers/attachments/IDEA.MD`.
4. **Recall Durable Context from Mnemosyne (if available):**
   - Query Mnemosyne for existing project conventions, architectural rulings, and past lessons relevant to this topic before asking questions.
5. **Codebase Recon (Interactive Chat):**
   - Inspect existing files, git history, and any existing test suite first. For broad exploration or parallel read-only recon, you may use `delegate_task` in chat. Never ask what the codebase already answers.
   - On existing/brownfield codebases, compare what is already built against the user's brief/inbox files and note what to keep, fix, delete & recode cleanly, or build fresh.

## Step 1: Iterative Q&A and Continuous `IDEA.MD` Maintenance

- Echo your understanding of the request and any technical constraints you discovered.
- Ask **one focused question at a time** when the answer changes what gets built; otherwise state your call and reason as a proposal they can correct.
- **Maintain `IDEA.MD` continuously:** After every question and user answer, update `IDEA.MD` with the updated understanding and the new Q/A entry, and periodically call `superpowers_brainstorm_card(action="update", task_id=..., summary=...)` so the Kanban dashboard reflects current progress.
- Play back each major component in 200-300 words and invite corrections.

## Step 2: Lay Out Approaches

Once intent is clear, present 2-3 concrete architectural approaches in a dedicated message with trade-offs and a clear recommendation. Wait for your human partner to pick an approach.

## Step 3: Draft the Design Spec & Run `builder-check`

1. Save the design specification to `<project>/.superpowers/attachments/DESIGN.MD` (or the user's preferred path) covering: Intent/Why, Goals/Non-Goals/Anti-Goals, Constraints, Approaches Considered, Detailed Design, and What Is Left to the Builder.
2. Dispatch a fresh read-only subagent (`delegate_task`) with `builder-check-prompt.md` from this directory to audit the spec for gaps.
3. Resolve minor calls yourself (labeled clearly as builder calls), ask the human only for truly open decisions, update `DESIGN.MD`, and present it for explicit approval.
4. **Store High-Signal Decisions in Mnemosyne:** Record concise, durable architectural rulings and constraints settled here (never routine Q&A chatter).

## Step 4: Complete Brainstorming Card & Hand Off to Design & Planning

<HARD-GATE>
Do NOT write production code or publish Kanban execution cards until your human partner approves the direction/design.
</HARD-GATE>

Once brainstorming is approved:
1. Complete the Brainstorming card to **`done`** via `superpowers_brainstorm_card(action="complete", task_id=..., spec_path=..., summary=...)` (leaving `plan_path` unset).
   - This marks `[brainstorming]` **`done`** (preserving the `.superpowers/attachments/IDEA.MD` link for human review) AND automatically creates **one** protected **`[planning] [human] [local-only]`** milestone card linking **both** `.superpowers/attachments/DESIGN.MD` and `.superpowers/attachments/PLAN.MD`.
2. Ask your human partner whether to:
   - **Continue Design & Planning in this session** — immediately invoke `skill_view("superpowers:writing-plans")` and update `DESIGN.MD` + `PLAN.MD` linked on the `[planning]` card; OR
   - **Move Design & Planning to a fresh chat session** (recommended after a long brainstorm or when switching to a stronger model for planning) — invoke `skill_view("superpowers:refresh-session")` and call `superpowers_session_handoff(action="create", stage="planning", status="in_progress", active_card_id=<planning_task_id>, key_files=[IDEA.MD, DESIGN.MD, PLAN.MD], ...)` to save durable decisions in Mnemosyne, write a timestamped `.superpowers/handoffs/HANDOFF-*.md`, and lock this session so the new session starts clean with `writing-plans` loaded and `brainstorming` skipped.
3. Once the design and implementation plan are approved, proceed to `superpowers:kanban-driven-development` (`superpowers_publish_plan` marks the `[planning]` milestone card `done` and publishes the sequential worker cards).

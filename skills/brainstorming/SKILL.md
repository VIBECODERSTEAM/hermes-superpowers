---
name: brainstorming
description: "Use before any creative work - creating features, building components, adding functionality, modifying behavior, or planning anything new in interactive Hermes chat"
---

# Brainstorming (Hermes-Native)

Find out what your human partner actually wants and why before anything gets built. Brainstorming and planning ALWAYS run interactively in the current Hermes chat session — NEVER ask where brainstorming or planning should live, and NEVER move them to autonomous Kanban worker cards.

## Step 0A: Workspace Initialization (Finish & Confirm BEFORE Reading Specs or Brainstorming)

Complete workspace setup first — do **NOT** deep-read large master plans or audit the full codebase until Step 0A is done:

1. **Project Directory, Board, Protected `[brainstorming]` Card & Inbox:**
   - Resolve the real `<project root>` (never `~/.hermes` or `$HOME`), create it if missing, and immediately call `superpowers_brainstorm_card(action="start", topic="<short topic>", project_dir="<project root>", summary="<initial understanding>")` (or reuse the card if `using-superpowers` already created it for `<project root>`).
   - This creates/activates the project's Kanban board, creates `<project root>/.superpowers/inbox/`, and opens the protected `[brainstorming] [human] [local-only]` card (`assignee=None`, `blocked/needs_input`) linked to `<project root>/.superpowers/attachments/IDEA.MD`.
2. **Project Inbox Intake & `.zip` Extraction (`<project root>/.superpowers/inbox/`):**
   - Check `<project root>/.superpowers/inbox/`, any files attached in chat, and any existing input paths the user asked to move into the workspace — place/keep them in `<project root>/.superpowers/inbox/`.
   - **If `.zip` archive(s) with starter/existing project code are present:** inspect archive entries safely first (reject path-traversal entries, strip a single top-level wrapper folder if present, ask before overwriting existing files), then extract them to populate `<project root>`.
3. **Workspace & Git Repository Preflight:**
   - Superpowers' shared git worktree (`using-git-worktrees`) and Kanban pipeline require a valid git repository with at least one commit.
   - Check `git rev-parse --is-inside-work-tree`, `git rev-parse --verify HEAD`, active branch, `git status --short`, and `git remote -v`.
   - If git is not initialized or has no baseline commit, initialize the repository, add `.superpowers/` to `.gitignore`, link `origin <remote_url>` if provided, and create an initial baseline commit from the project files.
   - **Never** push, force-push, or overwrite remote history without explicit user approval.
4. **Initialization Check-In Gate (STOP Here When Setup Work Ran):**
   - If Step 0A initialized a new workspace/board, extracted a `.zip`, initialized git / linked a remote (or an empty remote awaits an initial push), OR created an empty inbox with no files attached yet:
     **STOP before reading large specs or auditing code** and send a concise **Step 0 Initialization Summary** showing:
     - Project root, Kanban board slug, and `[brainstorming]` card ID
     - Inbox path and files present (or ask if the user wants to drop files/zips into `.superpowers/inbox/` or attach them in chat first)
     - Git branch, baseline commit hash, and `origin` remote — explicitly asking whether to push the baseline commit to `origin` (if unpushed) and proceed into reading the files & codebase audit.
   - Wait for the user's confirmation before continuing to Step 0B.
   - *(If the repo, git remote, and board were already set up and no inbox/zip initialization was needed, note the branch & remote in one line and continue straight to Step 0B.)*

## Step 0B: Mnemosyne Recall & Codebase / Spec Recon

Run after Step 0A is confirmed:
1. **Recall Durable Context from Mnemosyne (if available):**
   - Query Mnemosyne for existing project conventions, architectural rulings, and past lessons relevant to this topic before asking questions.
2. **Read Inbox Docs & Run Codebase Recon (Interactive Chat):**
   - Now read the spec/master-plan files in `.superpowers/inbox/` (or chat attachments) and inspect existing source files, git history, and any existing test suite. For broad exploration or parallel read-only recon, you may use `delegate_task` in chat. Never ask what the codebase already answers.
   - **No Root Elevation & No Dangling Background Processes:** Never run root/superuser elevation commands (they trigger modal prompts). Run tests/builds synchronously in the foreground — if a test needs an ephemeral DB or local service (such as embedded Postgres), start and stop it cleanly inside the single command/script (`try ... finally`) so zero background tasks remain after the turn finishes.
   - On existing/brownfield codebases, compare what is already built against the master plan/brief and present a clear **Keep / Fix / Delete & Recode / Missing** audit before moving into brainstorming Q&A.

## Step 1: Iterative Q&A and Continuous `IDEA.MD` Maintenance

- Echo your understanding of the request and any technical constraints you discovered.
- Ask **one focused question at a time** when the answer changes what gets built; otherwise state your call and reason as a proposal they can correct.
- **Maintain `IDEA.MD` & Stage Attachments continuously:** After every question and user answer, update `IDEA.MD` with the updated understanding and the new Q/A entry. Save any additional brainstorming/audit files (such as `AUDIT.md`) under `<project root>/.superpowers/attachments/` and periodically call `superpowers_brainstorm_card(action="update", task_id=..., summary=..., attachments=[...])` so all stage files and session handoffs stay linked directly on the Kanban card.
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

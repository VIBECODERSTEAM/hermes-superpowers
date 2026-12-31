---
name: brainstorming
description: "Use before any creative work - creating features, building components, adding functionality, modifying behavior, or planning anything new in interactive Hermes chat"
---

# Brainstorming (Hermes-Native)

Clarify what the user wants to build and why before writing production code. Run brainstorming and planning interactively in the current Hermes chat session (keep design and planning out of autonomous Kanban worker cards).

## Step 0A: Workspace Initialization (Complete Before Reading Specs)

Complete workspace setup before reading large specs or auditing the full codebase:

1. **Project Directory, Board, Protected `[brainstorming]` Card, and Inbox:**
   - Resolve the real `<project root>` (a dedicated project directory outside `~/.hermes` and `$HOME`), create it if missing, and call `superpowers_brainstorm_card(action="start", topic="<short topic>", project_dir="<project root>", summary="<initial understanding>")` (or reuse the card created by `using-superpowers`).
   - This initializes or activates the project Kanban board, creates `<project root>/.superpowers/inbox/`, and opens the protected `[brainstorming] [human] [local-only]` card (`assignee=None`, `blocked/needs_input`) linked to `<project root>/.superpowers/attachments/IDEA.MD`.
2. **Project Inbox Intake and `.zip` Extraction (`<project root>/.superpowers/inbox/`):**
   - Inspect `<project root>/.superpowers/inbox/`, chat attachments, and any input paths the user provided; place or keep incoming files in `<project root>/.superpowers/inbox/`.
   - When `.zip` archives with starter or existing project code exist, inspect archive entries safely first (reject path-traversal entries, strip a single top-level wrapper folder when present, ask before overwriting existing files), then extract them into `<project root>`.
3. **Workspace & Git Repository Preflight:**
   - Confirm a valid git repository with at least one commit exists for `using-git-worktrees` and Kanban execution.
   - Run `git rev-parse --is-inside-work-tree`, `git rev-parse --verify HEAD`, active branch check, `git status --short`, and `git remote -v`.
   - When git is uninitialized or has no baseline commit, initialize the repo, add `.superpowers/` to `.gitignore`, configure `origin <remote_url>` when provided, and create an initial baseline commit.
   - Wait for explicit user approval before pushing or modifying remote history (never force-push).
4. **Initialization Check-In Gate:**
   - When Step 0A initialized a workspace/board, extracted a `.zip`, initialized git or linked an unpushed remote, or created an empty inbox with no attached files yet, pause before reading large specs and post a concise **Step 0 Initialization Summary**:
     - Project root, Kanban board slug, and `[brainstorming]` card ID.
     - Inbox path and detected files (or ask whether the user wants to add files/zips to `.superpowers/inbox/` or attach them in chat first).
     - Git branch, baseline commit hash, and `origin` remote, asking whether to push an unpushed baseline commit and proceed to codebase recon.
   - Wait for user confirmation before starting Step 0B.
   - When the repo, remote, and board were already initialized and no inbox/zip setup occurred, report branch and remote in one line and continue directly to Step 0B.

## Step 0B: Codebase & Spec Recon

Run after Step 0A is confirmed:

1. **Read Inbox Docs and Inspect Codebase (Interactive Chat):**
   - Read spec or master-plan files in `.superpowers/inbox/` (or chat attachments) and inspect existing source files, git history, and tests. Use `delegate_task` in chat for parallel read-only recon. Answer factual questions from the codebase directly instead of asking the user.
   - Run all commands unprivileged in user space and synchronously in the foreground. Start and stop any ephemeral test service (such as an embedded DB) inside a single self-cleaning command (`try ... finally`) so zero background processes remain.
   - On existing codebases, compare current code against the master plan and present a **Keep / Fix / Delete & Recode / Missing** audit before starting brainstorming Q&A.

## Step 1: Iterative Q&A and Continuous `IDEA.MD` Maintenance

- State your understanding of the request and discovered technical constraints.
- Ask one focused question at a time when the answer changes what gets built; otherwise state your decision and rationale as a proposal the user can adjust.
- Update `IDEA.MD` after every question and user answer. Save extra brainstorming or audit documents (such as `AUDIT.md`) under `<project root>/.superpowers/attachments/` and call `superpowers_brainstorm_card(action="update", task_id=..., summary=..., attachments=[...])` so all stage files remain linked on the card.
- Summarize each major component in 200-300 words and invite corrections.

## Step 2: Present Architectural Approaches

Once requirements are clear, present 2-3 concrete architectural approaches with trade-offs and one clear recommendation. Wait for the user to select an approach.

## Step 3: Classify Project and Draft Optional Design Spec

1. Determine `project_classification`:
   - **`designed`:** Games, websites, or interactive visual applications that enter `superpowers:ohmygame-design` before `DESIGN.MD` and `PLAN.MD`.
   - **`non-designed`:** Backend services, libraries, CLIs, or non-visual tasks that proceed directly to `superpowers:writing-plans`.
   - **`unknown`:** Ask the user to confirm `designed` vs `non-designed` before completing brainstorming.
2. **For `designed` projects:** Finalize and get approval on `IDEA.MD`. Defer `DESIGN.MD` to `planning` after `ohmygame-design` produces `DESIGN_UI.MD`.
3. **For `non-designed` projects:** Write the design spec to `<project>/.superpowers/attachments/DESIGN.MD` (or the user's preferred path) covering Intent/Why, Goals/Non-Goals/Anti-Goals, Constraints, Approaches Considered, Detailed Design, and What Is Left to the Builder. Run a fresh read-only subagent (`delegate_task`) with `builder-check-prompt.md` to audit gaps, then present `DESIGN.MD` for explicit approval.

## Step 4: Complete Brainstorming Card and Hand Off

<HARD-GATE>
Wait for explicit user approval of the direction/design before writing production code or publishing Kanban execution cards.
</HARD-GATE>

After approval:
1. Call `superpowers_brainstorm_card(action="complete", task_id=<brainstorm_card_id>, project_dir="<project root>", project_classification="<designed|non-designed>", summary=...)` (omit `plan_path`; pass `spec_path` only for `non-designed` projects):
   - **`designed`:** Marks `[brainstorming]` `done` and creates/reuses one protected `[ohmygame-design] [human] [local-only]` card (parent = brainstorming card) linked to `IDEA.MD` and `DESIGN_UI.MD`.
   - **`non-designed`:** Marks `[brainstorming]` `done` and creates/reuses one protected `[planning] [human] [local-only]` card linking `DESIGN.MD` and `PLAN.MD`.
2. Ask the user whether to continue in this session or move to a fresh session (`superpowers:refresh-session`):
   - `next_stage == "ohmygame-design"`: invoke `skill_view("superpowers:ohmygame-design")` (or create a handoff with `stage="ohmygame-design"`, `status="in_progress"`, `active_card_id=<ohmygame_task_id>`, `key_files=[IDEA.MD, DESIGN_UI.MD]`).
   - `next_stage == "planning"`: invoke `skill_view("superpowers:writing-plans")` (or create a handoff with `stage="planning"`, `status="in_progress"`, `active_card_id=<planning_task_id>`, `key_files=[IDEA.MD, DESIGN.MD, PLAN.MD]`).
3. Once the design and implementation plan are approved, advance to `superpowers:kanban-driven-development`.

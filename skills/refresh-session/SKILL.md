---
name: refresh-session
description: Distill project knowledge into Mnemosyne and a timestamped .superpowers/handoffs/HANDOFF-*.md file, lock the current chat session, and resume cleanly in a fresh window with stage-appropriate skills
---

# Refresh Session (Distilled Fresh-Session Handoff)

Use this skill when:
1. You want to **move from Brainstorming to Design & Planning in a fresh session** (for example, to clear brainstorming context and switch to a stronger model for planning), OR
2. You have been chatting for a long time (e.g., **polishing / post-processing** a project) and want to restart cleanly with distilled project state and **only the skills needed for the current stage** instead of relying on lossy auto-compaction, OR
3. The user explicitly invokes `superpowers:refresh-session resume` (or `/refresh-session resume`) to pick and load a previous timestamped handoff file.

## Mode A: Create a Fresh-Session Handoff (Default)

### Step 1: Identify Current Stage & Status
Determine:
- `stage`: one of `brainstorming`, `planning`, `polishing`, `finishing`, or `maintenance`.
- `status`: `in_progress` or `finished`.
- `board` and `active_card_id` (if a Kanban project board / milestone card is active).
- `key_files`: exact absolute or project-relative paths to `.superpowers/attachments/IDEA.MD`, `.superpowers/attachments/DESIGN.MD`, `.superpowers/attachments/PLAN.MD`, and any actively edited files.

### Step 2: Persist Durable Knowledge to Mnemosyne (If Installed)
Before writing the handoff file, if Mnemosyne memory tools are available:
- Store **durable, long-lived knowledge** only: approved architectural decisions, user preferences/constraints, hard-won debugging root causes, and project conventions.
- Do **NOT** store transient chat noise, temporary TODOs, or routine progress logs in Mnemosyne — those belong in the handoff file or Kanban card comments.

### Step 3: Distill Complete Working State into `HANDOFF-YYYY-MM-DD_HHMMSS.md`
Call `superpowers_session_handoff(action="create", ...)` with thorough, high-signal markdown in `content` (handoff files on disk have **no** 10 KB limit; the next session reads the file in full via `read_file`):
1. **Project & Goal Snapshot** — what the project does, current milestone, and active branch/HEAD commit.
2. **Verified Decisions & Constraints** — non-negotiable user decisions and architectural rules so the next session never re-asks settled questions.
3. **Completed Work** — what is already built, tested, and verified (with exact file paths and test commands).
4. **Active State & Open Items** — current issues, polish items, or next planning questions, in priority order.
5. **Key Attachments & Files** — `.superpowers/attachments/IDEA.MD`, `DESIGN.MD`, `PLAN.MD`, and relevant source/test files.
6. **Exact First Step for the Next Session** — the immediate concrete action to take after reading the handoff and loading stage skills.

The tool automatically:
- Saves `<project>/.superpowers/handoffs/HANDOFF-YYYY-MM-DD_HHMMSS.md` and links it (along with any extra stage files such as `AUDIT.md` in `.superpowers/attachments/` or `key_files`) directly onto the active Kanban milestone card,
- Selects only the active stage's `skills_to_load` (new sessions start clean with no prior skills loaded, so finished skills are never carried over while later-stage skills remain free to load when you advance),
- Marks the handoff pending for auto-load on turn 1 of the next fresh chat session in this project, and
- **Hard-locks the current `session_id`** (immediately or via the `post_tool_call` hook when `session_lock` is `locking_on_return`) so any accidental follow-up message in this window is blocked before inference with a reminder to open a new session.

### Step 4: Brief Closing Confirmation
Do **not** call any more tools after `superpowers_session_handoff(action="create", ...)`. Reply concisely with:
- The saved handoff filename (`HANDOFF-YYYY-MM-DD_HHMMSS.md`),
- Which active stage skill(s) (`skills_to_load`) the next session will load,
- A clear note: **This session is now closed — start a new chat session to continue** (and switch models first if desired). Do not warn that the session is unlocked when `session_lock` is `locked` or `locking_on_return`.

---

## Mode B: Explicit Resume (`superpowers:refresh-session resume`)

When the user runs `superpowers:refresh-session resume` or `/refresh-session resume`:
1. If they did not specify a filename, call `superpowers_session_handoff(action="list")` and display the available timestamped handoff files (newest first, with date/time, `stage`, `status`, and `summary`) and ask which one to load.
2. Once chosen (or if they passed a filename directly), call `superpowers_session_handoff(action="load", handoff=...)`.
3. Load the returned `skills_to_load` via `skill_view(...)`, recall relevant conventions from Mnemosyne if installed, and continue from the handoff's **Exact First Step**.
